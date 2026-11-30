import hashlib
import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys
import time
import unittest
from unittest.mock import patch

from feeds.l2g_collector import Ring, SegmentWriter, require_lake, canonical
from ledger.shadow_paper_audit import regular_session, audit, paper_fill
from mission_lab_bridge.runtime import Budget, decode
from mission_lab_bridge.runtime import solve_verified, bounded_process
from feeds.snapshot import SnapshotAssembler


class PipelineTests(unittest.TestCase):
    def test_numeric_trace_is_atomic_and_pickle_free(self):
        import numpy as np
        from mission_lab_bridge.runtime import atomic_npz
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'trace.npz'
            atomic_npz(path,model=np.array([-1,1],dtype=np.int8))
            with np.load(path,allow_pickle=False) as trace:self.assertEqual(trace['model'].tolist(),[-1,1])
            before=path.read_bytes()
            with self.assertRaises(ValueError):atomic_npz(path,model=np.array([{'unsafe':True}],dtype=object))
            self.assertEqual(path.read_bytes(),before)
            self.assertFalse(list(Path(temp).glob('.pending-*')))

    def test_child_affinity_is_observed_and_recorded(self):
        metadata={}
        bounded_process([sys.executable,'-c','import time;time.sleep(.02)'],2,process_metadata=metadata)
        self.assertTrue(metadata['affinity_observed'])
        self.assertEqual(metadata['cpu_affinity_mask'],sorted(os.sched_getaffinity(0)))

    def test_failed_command_retains_safe_diagnostics(self):
        from mission_lab_bridge.runtime import ProcessFailure
        with self.assertRaises(ProcessFailure) as context:
            bounded_process([sys.executable,'-c','import sys;print("diagnostic");print("failure",file=sys.stderr);sys.exit(7)'],2)
        error=context.exception
        self.assertEqual(error.returncode,7)
        self.assertEqual(error.stdout,b'diagnostic\n');self.assertEqual(error.stderr,b'failure\n')
        self.assertNotIn('diagnostic',str(error))

    def test_backend_statuses(self):
        for backend,a,b in [('archive-r4',10,30),('workspace',30,10)]:
            self.assertEqual(decode(backend,a),'optimum_reported')
            self.assertEqual(decode(backend,b),'feasible')
            self.assertEqual(decode(backend,0),'unknown')
            self.assertEqual(decode(backend,20),'unsat_reported')
            for bad in (-9,2,42,999):
                with self.assertRaises(ValueError):decode(backend,bad)

    def test_truncated_adapter_output_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'case.wcnf';p.write_text('p wcnf 1 1\nh 1 0\n')
            with patch('mission_lab_bridge.runtime.bounded_process',return_value=(b'{"raw_status":',b'')):
                with self.assertRaises(json.JSONDecodeError):solve_verified(p)

    def test_tmpfs_quota_and_weight_overflow(self):
        from mission_lab_bridge.runtime import ram_scratch
        from types import SimpleNamespace
        with patch('mission_lab_bridge.runtime.os.statvfs',return_value=SimpleNamespace(f_bavail=0,f_frsize=4096)):
            with self.assertRaises(RuntimeError):ram_scratch(4096)
        with self.assertRaises(ValueError):ram_scratch(16*1024*1024+1)
        with tempfile.TemporaryDirectory(dir='/dev/shm') as temp:
            p=Path(temp)/'overflow.wcnf';p.write_text('p wcnf 1 1\n18446744073709551616 1 0\n')
            with self.assertRaises(RuntimeError):solve_verified(p)

    def test_exact_budget_ceiling_and_single_owner(self):
        from mission_lab_bridge.runtime import atomic_json
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'budget.json';b=Budget(p)
            with self.assertRaises(BlockingIOError):Budget(p)
            b.data['spent_ns']=7_199_000_000_000;atomic_json(p,b.data)
            b.reserve(1);b.close()  # Crash recovery charges the full final second.
            b=Budget(p);self.assertEqual(b.remaining_ns,0)
            with self.assertRaises(RuntimeError):b.reserve(.000001)
            b.close()

    def test_jovin_corruption_rejected(self):
        from tools.seal_evidence import LedgerChain
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'evidence.jsonl'
            chain=LedgerChain(path,b'fixture_key_only_not_a_secret_000')
            chain.append({'case':1},'fixture')
            self.assertTrue(chain.verify_all()[0])
            path.write_text(path.read_text().replace('"case":1','"case":2'))
            self.assertFalse(chain.verify_all()[0])

    def test_ring_saturation_and_wrap(self):
        r=Ring(2,128)
        self.assertTrue(r.push(b'one'));self.assertTrue(r.push(b'two'))
        self.assertFalse(r.push(b'three'));self.assertEqual(r.pop(),b'one')
        self.assertTrue(r.push(b'three'));self.assertEqual(r.pop(),b'two');self.assertEqual(r.pop(),b'three')
        self.assertIsNone(r.pop());self.assertFalse(r.push(b'x'*129))

    def test_segment_roundtrip_and_hashes(self):
        import zstandard
        with tempfile.TemporaryDirectory() as temp:
            w=SegmentWriter(temp)
            w.append(canonical({'source':'fixture','sequence':0}))
            r=w.close()
            with open(r['segment'],'rb') as f:
                with zstandard.ZstdDecompressor().stream_reader(f) as stream:
                    records=[json.loads(x) for x in stream.read().splitlines()]
            row=records[0];sha=row.pop('sha256')
            self.assertEqual(sha,hashlib.sha256(canonical(row)).hexdigest())

    def test_join_requires_real_history_and_fresh_quotes(self):
        refs={'session_date':'2026-11-30','zec_prev_4pm':750,'zcsh_prev_close':20,
              'zcsh_nav_prev':20,'zecx_prev_close':25,'zec_per_zcsh':.026}
        a=SnapshotAssembler(refs)
        from datetime import datetime
        t=int(datetime.fromisoformat('2026-11-30T15:00:00+00:00').timestamp()*1e9)
        a.accept('zebra','chain_and_mempool',{'chain':{'valuePools':[{'id':'sapling','chainValue':400000}]}},t)
        self.assertIsNone(a.accept('coinbase','wire',{'type':'snapshot','bids':[['750','2']],'asks':[['752','2']]},t))
        a.accept('alpaca','wire',[{'T':'q','S':'ZCSH','bp':19.9,'ap':20.1},{'T':'q','S':'ZECX','bp':24.9,'ap':25.1}],t)
        t+=3_600_000_000_000
        a.accept('coinbase','wire',{'type':'l2update','changes':[['buy','750','2']]},t)
        a.accept('alpaca','wire',[{'T':'q','S':'ZCSH','bp':19.9,'ap':20.1},{'T':'q','S':'ZECX','bp':24.9,'ap':25.1}],t)
        joined=a.accept('zebra','chain_and_mempool',{'chain':{'valuePools':[{'id':'sapling','chainValue':399900}]}},t)
        self.assertEqual(joined['values'][-1],-100)
        self.assertIn('NOT_SELL_FLOW',joined['pool_delta_kind'])
        self.assertIsNone(a.accept('coinbase','connection_reset',{},t))

    def test_no_silent_root_disk_fallback(self):
        with self.assertRaises(RuntimeError):require_lake('/tmp/not-a-lake')

    def test_exchange_calendar(self):
        for date in ('2026-11-26','2026-12-25'):
            self.assertFalse(regular_session(date+'T15:00:00-05:00'))
        for date in ('2026-11-27','2026-12-24'):
            self.assertTrue(regular_session(date+'T12:59:59-05:00'))
            self.assertFalse(regular_session(date+'T13:00:00-05:00'))
        self.assertFalse(regular_session('2027-01-04T10:00:00-05:00'))

    def test_paper_latency_borrow_and_lookahead(self):
        from datetime import datetime
        now=int(datetime.fromisoformat('2026-11-30T10:00:00-05:00').timestamp()*1e9)
        intent={'symbol':'ZCSH','side':'buy','quantity':'1','receive_ns':now,'timestamp':'2026-11-30T10:00:00-05:00'}
        quote={'symbol':'ZCSH','bid':'19','ask':'20','ask_size':'5','bid_size':'5','feed':'sip','receive_ns':now-10}
        r=paper_fill(intent,[quote]);self.assertEqual(r['status'],'paper_filled');self.assertLess(float(r['cash_delta']),-20)
        self.assertEqual(paper_fill(intent,[{**quote,'receive_ns':now+1}])['reason'],'quote_missing')
        self.assertEqual(paper_fill({**intent,'side':'sell'},[quote])['reason'],'borrow_unavailable')
        self.assertEqual(paper_fill(intent,[{**quote,'feed':'iex'}])['reason'],'invalid_or_non_nbbo_quote')
        events=[{**quote,'kind':'quote'},{**intent,'kind':'paper_intent'}]
        self.assertEqual(audit(events),audit(events))
        with patch.dict(os.environ,{'LIVE_TRADING_ENABLED':'true'}):
            with self.assertRaises(RuntimeError):audit(events)

    def test_budget_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'budget.json';b=Budget(p);b.reserve(1);b.close()
            b=Budget(p);self.assertEqual(b.data['spent_ns'],1_000_000_000)
            with self.assertRaises(RuntimeError):b.reserve(7200)
            b.close()

    def test_timeout_reaps_own_subprocess(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'pid'
            program="import os,sys,time;open(sys.argv[1],'w').write(str(os.getpid()));time.sleep(30)"
            with self.assertRaises(subprocess.TimeoutExpired):
                bounded_process([sys.executable,'-c',program,str(path)],.2)
            pid=int(path.read_text())
            with self.assertRaises(ProcessLookupError):os.kill(pid,0)

    def test_scanner_rejects_zero_and_truncated(self):
        root=Path(__file__).resolve().parents[1]
        for data in ('0 '*12,'1 2'):
            r=subprocess.run([str(root/'build/portable/zec_l2g_scanner'),'--stdin-one'],input=data,text=True,capture_output=True)
            self.assertNotEqual(r.returncode,0)

    def test_fuel_repeat_and_corrupted_witness(self):
        from tools.qualify import write_wcnf, planted
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(dir='/dev/shm') as temp:
            p=Path(temp)/'case.wcnf'
            n,rows=planted(42)
            write_wcnf(p,n,rows)
            a=solve_verified(p,propagation_fuel=10,wall_ns=2_000_000_000)
            b=solve_verified(p,propagation_fuel=10,wall_ns=2_000_000_000)
            self.assertTrue(a['fuel_exhausted'])
            for k in ('raw_status','cost','model','propagations','conflicts'):
                self.assertEqual(a[k],b[k])
            self.assertLessEqual(a['propagations'],10)
            write_wcnf(p,2,[(0,[1]),(7,[-2])])
            witness=Path(temp)/'witness.log';witness.write_text('o 0\ns SATISFIABLE\nv 00\n')
            r=subprocess.run([str(root/'build/portable/hhx_wcnf_verify'),str(p),str(witness)],capture_output=True)
            self.assertNotEqual(r.returncode,0)


class FeedSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_async_websocket_capture(self):
        import aiohttp
        from aiohttp import web
        from feeds.l2g_collector import Collector
        received=asyncio.Event()
        async def socket(request):
            ws=web.WebSocketResponse();await ws.prepare(request)
            subscription=await ws.receive_json()
            self.assertEqual(subscription,{'type':'subscribe'})
            await ws.send_json({'type':'snapshot','bids':[['1','1']],'asks':[['2','1']]})
            received.set()
            await asyncio.sleep(.05)
            await ws.close();return ws
        app=web.Application();app.router.add_get('/ws',socket)
        runner=web.AppRunner(app);await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
        port=site._server.sockets[0].getsockname()[1]
        c=Collector(Ring(8,4096))
        try:
            async with aiohttp.ClientSession() as session:
                task=asyncio.create_task(c.websocket(session,'fixture',f'http://127.0.0.1:{port}/ws',[{'type':'subscribe'}]))
                await asyncio.wait_for(received.wait(),2)
                await asyncio.sleep(.01)
                task.cancel();await asyncio.gather(task,return_exceptions=True)
                rows=[]
                while (data:=c.ring.pop()) is not None:rows.append(json.loads(data))
                self.assertTrue(any(r['kind']=='wire' for r in rows))
        finally:await runner.cleanup()


if __name__=='__main__':unittest.main()
