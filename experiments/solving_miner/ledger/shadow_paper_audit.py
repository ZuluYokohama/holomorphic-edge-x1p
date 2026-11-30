"""Deterministic paper fills. This module contains no live order transport."""
from __future__ import annotations
import argparse
from datetime import datetime, time as daytime
from decimal import Decimal as D
import hashlib
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
HOLIDAYS_2026 = {"2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25"}
EARLY_2026 = {"2026-11-27", "2026-12-24"}
LIVE_TRADING_ENABLED = False


def regular_session(timestamp):
    t = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("timezone required")
    t = t.astimezone(NY)
    if t.year != 2026:
        return False  # Fail closed until the next exchange calendar is pinned.
    day = t.date().isoformat()
    close = daytime(13) if day in EARLY_2026 else daytime(16)
    return t.weekday() < 5 and day not in HOLIDAYS_2026 and daytime(9, 30) <= t.time().replace(tzinfo=None) < close


def decimal(value):
    x = D(str(value))
    if not x.is_finite():
        raise ValueError("nonfinite decimal")
    return x


def paper_fill(intent, quotes, fee_bps="1", slippage_bps="2", max_quote_age_ns=1_000_000_000):
    if intent["symbol"] in {"ZCSH", "ZECX"} and not regular_session(intent["timestamp"]):
        return {"status": "rejected", "reason": "exchange_closed"}
    side = intent["side"]
    if side not in {"buy", "sell"}:
        raise ValueError("invalid side")
    qty = decimal(intent["quantity"])
    if qty <= 0:
        raise ValueError("quantity must be positive")
    execution_ns = int(intent["receive_ns"]) + int(intent.get("latency_ns", 0))
    if execution_ns < int(intent["receive_ns"]):
        raise ValueError("negative latency")
    eligible = [q for q in quotes if q["symbol"] == intent["symbol"] and int(q["receive_ns"]) <= execution_ns]
    if not eligible:
        return {"status": "rejected", "reason": "quote_missing"}
    q = max(eligible, key=lambda x: int(x["receive_ns"]))
    if execution_ns - int(q["receive_ns"]) > max_quote_age_ns:
        return {"status": "rejected", "reason": "quote_stale"}
    bid, ask = decimal(q["bid"]), decimal(q["ask"])
    if bid <= 0 or ask < bid or q.get("feed") != "sip":
        return {"status": "rejected", "reason": "invalid_or_non_nbbo_quote"}
    if side == "sell" and not intent.get("owned_inventory", False) and not intent.get("borrow_confirmed", False):
        return {"status": "rejected", "reason": "borrow_unavailable"}
    size = decimal(q.get("ask_size" if side == "buy" else "bid_size", 0))
    if qty > size:
        return {"status": "rejected", "reason": "insufficient_displayed_size"}
    slip, fee = decimal(slippage_bps), decimal(fee_bps)
    if slip < 0 or fee < 0:
        raise ValueError("negative costs")
    price = (ask if side == "buy" else bid) * (1 + (1 if side == "buy" else -1)*slip/10000)
    if price <= 0:
        raise ValueError("invalid execution price")
    gross = price*qty
    return {"status": "paper_filled", "symbol": intent["symbol"], "side": side,
            "quantity": str(qty), "price": str(price), "fee": str(gross*fee/10000),
            "cash_delta": str((-gross if side == "buy" else gross)-gross*fee/10000),
            "execution_ns": execution_ns, "quote_ns": q["receive_ns"], "realized_pnl": None}


def audit(events):
    if os.getenv("LIVE_TRADING_ENABLED", "false").lower() != "false":
        raise RuntimeError("live execution is not implemented; operator sign-off requires a separate reviewed release")
    quotes, records, head = {}, [], "0"*64
    previous_time = -1
    for event in events:
        now = int(event["receive_ns"])
        if now < previous_time:
            raise ValueError("out-of-order replay")
        previous_time = now
        if event["kind"] == "quote":
            if event['symbol'] not in quotes and len(quotes)>=1024:raise ValueError('symbol limit exceeded')
            quotes[event['symbol']]=event
            continue
        if event["kind"] != "paper_intent":
            continue
        # A fill is evaluated only with observations already present in the replay prefix.
        fill = paper_fill(event, list(quotes.values()))
        body = {"previous": head, "intent": event, "result": fill}
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        head = hashlib.sha256(encoded).hexdigest()
        records.append({**body, "sha256": head})
    return {"schema": "hx1p.paper.v1", "live_trading_enabled": False, "records": records, "head": head,
            "realized_income": None, "scenario_minimum_is_global_guarantee": False}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    with args.input.open() as source:
        result = audit(json.loads(x) for x in source if x.strip())
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False)+"\n")
