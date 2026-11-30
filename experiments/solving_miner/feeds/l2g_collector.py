"""Read-only feed capture. No trading client or transaction-submission methods."""
from __future__ import annotations

import argparse
import asyncio
import ctypes as C
import hashlib
import json
import mmap
import os
from pathlib import Path
import signal
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MAX_FRAME = 1024 * 1024
BUFFER_BYTES = 4 * 1024 * 1024


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class Ring:
    def __init__(self, slots=32, frame_bytes=MAX_FRAME):
        self.lib = C.CDLL(str(ROOT / "build/libl2g_ring.so"))
        self.lib.l2g_ring_bytes.argtypes = [C.c_uint32, C.c_uint32]
        self.lib.l2g_ring_bytes.restype = C.c_size_t
        self.lib.l2g_ring_init.argtypes = [C.c_void_p, C.c_size_t, C.c_uint32, C.c_uint32]
        self.lib.l2g_ring_push.argtypes = [C.c_void_p, C.c_void_p, C.c_uint32]
        self.lib.l2g_ring_pop.argtypes = [C.c_void_p, C.c_void_p, C.c_uint32]
        size = self.lib.l2g_ring_bytes(slots, frame_bytes)
        if not size or size > 64 * 1024 * 1024:
            raise ValueError("ring allocation exceeds 64 MiB or has invalid dimensions")
        self.memory = mmap.mmap(-1, size)
        self.address = C.addressof(C.c_char.from_buffer(self.memory))
        self.capacity = frame_bytes
        self.output = C.create_string_buffer(frame_bytes)
        if self.lib.l2g_ring_init(self.address, size, slots, frame_bytes):
            raise RuntimeError("ring requires lock-free aligned atomics")

    def push(self, data):
        if not data:
            raise ValueError("empty frame")
        return self.lib.l2g_ring_push(self.address, data, len(data)) == 1

    def pop(self):
        n = self.lib.l2g_ring_pop(self.address, self.output, self.capacity)
        if n < 0:
            raise RuntimeError("ring frame corruption")
        return self.output.raw[:n] if n else None


def require_lake(path, test_path=False):
    path = Path(path).resolve()
    if test_path:
        path.mkdir(parents=True, exist_ok=True)
        return path
    mount = Path("/mnt/hdd")
    if not mount.is_mount() or not path.is_relative_to(mount) or not path.is_dir():
        raise RuntimeError("tick lake unavailable: mount /mnt/hdd externally; no root-disk fallback")
    return path


class SegmentWriter:
    def __init__(self, lake):
        import zstandard
        self.partial = Path(lake) / (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex + ".jsonl.zst.partial")
        self.file = self.partial.open("xb", buffering=BUFFER_BYTES)
        self.stream = zstandard.ZstdCompressor(level=3).stream_writer(self.file, closefd=False)
        self.buffer = bytearray()
        self.head = "0" * 64
        self.count = 0

    def append(self, data):
        event = json.loads(data)
        record = {"previous": self.head, "event": event}
        self.head = hashlib.sha256(canonical(record)).hexdigest()
        self.buffer.extend(canonical({**record, "sha256": self.head}) + b"\n")
        self.count += 1
        if len(self.buffer) >= BUFFER_BYTES:
            self.stream.write(self.buffer)
            self.buffer.clear()

    def close(self):
        self.stream.write(self.buffer)
        self.buffer.clear()
        self.stream.close()
        self.file.flush()
        os.fsync(self.file.fileno())
        self.file.close()
        final = self.partial.with_suffix("")
        self.partial.rename(final)
        digest=hashlib.sha256()
        with final.open('rb') as source:
            for block in iter(lambda:source.read(BUFFER_BYTES),b''):digest.update(block)
        return {"segment": str(final), "events": self.count, "head": self.head,
                "sha256": digest.hexdigest()}


class Collector:
    def __init__(self, ring=None, assembler=None, evidence='UNCLASSIFIED'):
        self.ring = ring or Ring()
        self.seq = 0
        self.dropped = 0
        self.stop = asyncio.Event()
        self.assembler = assembler
        self.evidence = evidence
        self.snapshots = asyncio.Queue(maxsize=1)

    def emit(self, source, kind, payload, connection=0):
        event = {"schema": "hx1p.feed.v1", "source": source, "kind": kind,
                 "sequence": self.seq, "connection": connection,
                 "receive_unix_ns": time.time_ns(), "receive_monotonic_ns": time.monotonic_ns(),
                 "dropped_total": self.dropped, "evidence": self.evidence, "payload": payload}
        self.seq += 1
        if not self.ring.push(canonical(event)):
            self.dropped += 1
            if self.assembler:
                self.assembler.invalidate()
            while not self.snapshots.empty():
                self.snapshots.get_nowait();self.snapshots.task_done()
            raise BufferError("feed continuity lost: reconnect and acquire fresh snapshot")
        if self.assembler and source != 'scanner':
            joined = self.assembler.accept(source, kind, payload, event['receive_unix_ns'])
            if joined:
                if self.snapshots.full():
                    self.snapshots.get_nowait();self.snapshots.task_done()
                self.snapshots.put_nowait(joined)

    async def scanner(self):
        from mission_lab_bridge.scanner import ScannerSession
        from mission_lab_bridge.admission import active_engine, require_checks
        if self.evidence == 'LIVE_OBSERVATION':require_checks()
        async with ScannerSession(active_engine()) as session:
            while True:
                snapshot = await self.snapshots.get()
                continuity = self.dropped
                try:
                    result = await session.evaluate(snapshot['values'])
                    if continuity != self.dropped:continue
                    self.emit('scanner','scenario_only',{'result':result,'observation':snapshot,
                              'live_order_submission':False})
                except (ValueError, RuntimeError, TimeoutError) as exc:
                    self.emit('scanner','rejected',{'reason':type(exc).__name__})
                    if session.process is None or session.process.returncode is not None:raise
                finally:self.snapshots.task_done()

    async def websocket(self, session, source, url, subscriptions, auth=None, text_ping=False, headers=None):
        generation = 0
        while not self.stop.is_set():
            generation += 1
            try:
                async with session.ws_connect(url, heartbeat=15, max_msg_size=MAX_FRAME, headers=headers) as ws:
                    self.emit(source, "connection_reset", {}, generation)
                    if auth:
                        await ws.send_json(auth)
                    for sub in subscriptions:
                        await ws.send_json(sub)
                    async def ping():
                        while True:
                            await asyncio.sleep(10)
                            await ws.send_str("PING")
                    task = asyncio.create_task(ping()) if text_ping else None
                    try:
                        async for msg in ws:
                            if msg.type.name == "TEXT" and msg.data != "PONG":
                                data = json.loads(msg.data)
                                if source == "alpaca" and isinstance(data, list) and any(x.get("T") == "error" for x in data):
                                    raise RuntimeError("Alpaca authentication/subscription rejected")
                                self.emit(source, "wire", data, generation)
                            elif msg.type.name in {"ERROR", "CLOSED", "CLOSE"}:
                                raise ConnectionError("websocket closed")
                    finally:
                        if task:
                            task.cancel()
                            await asyncio.gather(task, return_exceptions=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Never log request headers, credential values or exception URLs.
                try:
                    self.emit(source, "unavailable", {"error_type": type(exc).__name__}, generation)
                except BufferError:
                    pass
                await asyncio.sleep(2)

    async def zebra(self, session, cookie_path=None):
        import aiohttp
        prior_ids = None
        prior_tip = None
        while not self.stop.is_set():
            try:
                auth = None
                if cookie_path:
                    user, password = Path(cookie_path).read_text().strip().split(":", 1)
                    auth = aiohttp.BasicAuth(user, password)
                async def rpc(method):
                    async with session.post("http://127.0.0.1:8232", auth=auth,
                                            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": []}) as response:
                        response.raise_for_status()
                        value = await response.json()
                        if value.get("error") or "result" not in value:
                            raise ValueError("invalid RPC result")
                        return value["result"]
                chain, mempool = await asyncio.gather(rpc("getblockchaininfo"), rpc("getrawmempool"))
                if not isinstance(mempool, list) or not all(isinstance(x, str) for x in mempool):
                    raise ValueError("invalid mempool IDs")
                ids = set(mempool)
                tip = chain["bestblockhash"]
                self.emit("zebra", "chain_and_mempool", {
                    "chain": chain, "mempool_ids": sorted(ids),
                    "added": sorted(ids - prior_ids) if prior_ids is not None else [],
                    "removed": sorted(prior_ids - ids) if prior_ids is not None else [],
                    "tip_changed": tip != prior_tip, "baseline_only": prior_ids is None,
                    "outflow_inferred": False})
                prior_ids, prior_tip = ids, tip
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                prior_ids = prior_tip = None
                try:
                    self.emit("zebra", "unavailable", {"error_type": type(exc).__name__})
                except BufferError:
                    pass
            await asyncio.sleep(5)

    async def drain(self, writer):
        while not self.stop.is_set() or (data := self.ring.pop()) is not None:
            if not self.stop.is_set():
                data = self.ring.pop()
            if data:
                await asyncio.to_thread(writer.append, data)
            else:
                await asyncio.sleep(0.005)


async def run(args):
    import aiohttp
    lake = require_lake(args.lake, args.test_path)
    assembler = None
    if args.references:
        from feeds.snapshot import SnapshotAssembler
        assembler = SnapshotAssembler(json.loads(Path(args.references).read_text()))
    collector = Collector(assembler=assembler, evidence='SYNTHETIC_FIXTURE' if args.fixture else 'LIVE_OBSERVATION')
    writer = SegmentWriter(lake)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, collector.stop.set)
    consumer = asyncio.create_task(collector.drain(writer))
    consumer.add_done_callback(lambda task: collector.stop.set() if not task.cancelled() and task.exception() else None)
    tasks = []
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async def controls():
                from mission_lab_bridge.runtime import control_state
                while not collector.stop.is_set():
                    if control_state()!='resume':collector.stop.set()
                    await asyncio.sleep(.1)
            tasks.append(asyncio.create_task(controls()))
            if args.coinbase:
                tasks.append(asyncio.create_task(collector.websocket(session, "coinbase", "wss://ws-feed.exchange.coinbase.com",
                    [{"type": "subscribe", "product_ids": ["ZEC-USD"], "channels": ["level2_batch"]}])))
            if args.alpaca:
                key, secret = os.getenv("APCA_API_KEY_ID"), os.getenv("APCA_API_SECRET_KEY")
                if not key or not secret:
                    collector.emit("alpaca", "disabled", {"reason": "credentials_missing"})
                else:
                    tasks.append(asyncio.create_task(collector.websocket(session, "alpaca", "wss://stream.data.alpaca.markets/v2/sip",
                        [{"action": "subscribe", "quotes": ["ZCSH", "ZECX"]}], {"action": "auth", "key": key, "secret": secret})))
            if args.polymarket_asset:
                tasks.append(asyncio.create_task(collector.websocket(session, "polymarket", "wss://ws-subscriptions-clob.polymarket.com/ws/market",
                    [{"type": "market", "assets_ids": args.polymarket_asset}], text_ping=True)))
            if args.kalshi_market:
                # Public read-only books avoid private-key handling entirely.
                async def kalshi():
                    from urllib.parse import quote
                    while not collector.stop.is_set():
                        for ticker in args.kalshi_market:
                            try:
                                url = "https://external-api.kalshi.com/trade-api/v2/markets/" + quote(ticker, safe="") + "/orderbook"
                                async with session.get(url) as response:
                                    response.raise_for_status()
                                    collector.emit("kalshi", "book_snapshot", {"ticker": ticker, "book": await response.json()})
                            except Exception as exc:
                                collector.emit("kalshi", "unavailable", {"error_type": type(exc).__name__})
                        await asyncio.sleep(2)
                tasks.append(asyncio.create_task(kalshi()))
            if args.zebra:
                tasks.append(asyncio.create_task(collector.zebra(session, args.zebra_cookie)))
            if assembler:
                scanner_task=asyncio.create_task(collector.scanner())
                scanner_task.add_done_callback(lambda task: collector.stop.set() if not task.cancelled() and task.exception() else None)
                tasks.append(scanner_task)
            if args.fixture:
                for line in Path(args.fixture).read_text().splitlines():
                    event = json.loads(line)
                    collector.emit(event["source"], event["kind"], event["payload"])
                    await asyncio.sleep(0)
                if assembler:
                    await asyncio.wait_for(collector.snapshots.join(),3)
                collector.stop.set()
            else:
                try:
                    await asyncio.wait_for(collector.stop.wait(), args.seconds)
                except asyncio.TimeoutError:
                    collector.stop.set()
    finally:
        collector.stop.set()
        for task in tasks:
            task.cancel()
        terminal = await asyncio.gather(*tasks, return_exceptions=True)
        await consumer
        receipt = await asyncio.to_thread(writer.close)
        receipt["dropped"] = collector.dropped
        print(json.dumps(receipt, sort_keys=True))
        failures=[x for x in terminal if isinstance(x,Exception)]
        if failures:raise RuntimeError('collector subtask failed; see local receipt') from failures[0]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lake", default="/mnt/hdd/l2g_tick_lake")
    p.add_argument("--test-path", action="store_true", help="explicit offline test directory; never a production fallback")
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--fixture")
    p.add_argument("--coinbase", action="store_true")
    p.add_argument("--alpaca", action="store_true")
    p.add_argument("--polymarket-asset", action="append", default=[])
    p.add_argument("--kalshi-market", action="append", default=[])
    p.add_argument("--zebra", action="store_true")
    p.add_argument("--zebra-cookie")
    p.add_argument("--references", help="dated close/NAV/share references; enables fresh joined scenario evaluation")
    args = p.parse_args()
    if args.seconds <= 0 or args.seconds > 7200 or (args.test_path and not args.fixture):
        p.error("duration must be in (0,7200]; test paths require fixture mode")
    if args.fixture and any((args.coinbase, args.alpaca, args.polymarket_asset, args.kalshi_market, args.zebra)):
        p.error("fixture and network modes are mutually exclusive")
    from mission_lab_bridge.runtime import Budget
    budget=Budget()
    budget.reserve(args.seconds+5)
    try:
        asyncio.run(run(args))
    finally:
        budget.settle()
        budget.close()


if __name__ == "__main__":
    main()
