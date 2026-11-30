"""Deterministic paper fills. This module contains no live order transport."""
from __future__ import annotations
import argparse
from datetime import datetime, time as daytime, timezone
from decimal import Decimal as D
import hashlib
import json
import os
import heapq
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


def execution_clock(intent):
    received = intent['receive_ns']
    latency = intent.get('latency_ns', 0)
    if type(received) is not int or type(latency) is not int or received < 0 or latency < 0:
        raise ValueError('nonnegative integer nanosecond clocks required')
    if 'timestamp' in intent:
        t = datetime.fromisoformat(intent['timestamp'].replace('Z', '+00:00'))
        if t.tzinfo is None or abs(int(t.timestamp()*1e9)-received) > 1_000_000:
            raise ValueError('intent timestamp disagrees with receive clock')
    return received + latency


def session_at_ns(ns):
    return regular_session(datetime.fromtimestamp(ns//1_000_000_000, timezone.utc).isoformat())


def paper_fill(intent, quotes, fee_bps="1", slippage_bps="2", max_quote_age_ns=1_000_000_000):
    execution_ns = execution_clock(intent)
    if intent["symbol"] in {"ZCSH", "ZECX"} and not session_at_ns(execution_ns):
        return {"status": "rejected", "reason": "exchange_closed"}
    side = intent["side"]
    if side not in {"buy", "sell"}:
        raise ValueError("invalid side")
    qty = decimal(intent["quantity"])
    if qty <= 0 or qty > D('1e12'):
        raise ValueError("quantity must be positive")
    eligible = [q for q in quotes if q["symbol"] == intent["symbol"] and int(q["receive_ns"]) <= execution_ns]
    if not eligible:
        return {"status": "rejected", "reason": "quote_missing"}
    q = max(eligible, key=lambda x: int(x["receive_ns"]))
    if execution_ns - int(q["receive_ns"]) > max_quote_age_ns:
        return {"status": "rejected", "reason": "quote_stale"}
    if 'exchange_ns' in q:
        exchange=q['exchange_ns']
        if type(exchange) is not int or exchange<0 or exchange>execution_ns or execution_ns-exchange>max_quote_age_ns:
            return {'status':'rejected','reason':'exchange_quote_stale_or_future'}
    bid, ask = decimal(q["bid"]), decimal(q["ask"])
    expected_feed = 'sip' if intent['symbol'] in {'ZCSH','ZECX'} else 'coinbase' if intent['symbol']=='ZEC-USD' else None
    if bid <= 0 or ask < bid or ask > D('1e12') or not expected_feed or q.get("feed") != expected_feed:
        return {"status": "rejected", "reason": "invalid_or_non_nbbo_quote"}
    if side == "sell" and not intent.get("owned_inventory", False) and not intent.get("borrow_confirmed", False):
        return {"status": "rejected", "reason": "borrow_unavailable"}
    size = decimal(q.get("ask_size" if side == "buy" else "bid_size", 0))
    if qty > size:
        return {"status": "rejected", "reason": "insufficient_displayed_size"}
    slip, fee = decimal(slippage_bps), decimal(fee_bps)
    if slip < 0 or fee < 0 or slip >= 10000 or fee >= 10000:
        raise ValueError("negative costs")
    price = (ask if side == "buy" else bid) * (1 + (1 if side == "buy" else -1)*slip/10000)
    if price <= 0:
        raise ValueError("invalid execution price")
    gross = price*qty
    return {"status": "paper_filled", "symbol": intent["symbol"], "side": side,
            "quantity": str(qty), "price": str(price), "fee": str(gross*fee/10000),
            "cash_delta": str((-gross if side == "buy" else gross)-gross*fee/10000),
            "execution_ns": execution_ns, "quote_ns": q["receive_ns"], "realized_pnl": None}


def audit(events, initial_cash='25000', initial_positions=None, borrow_limits=None,
          require_risk=True, assumed_short_collateral_ratio='1.5', initial_unit_costs=None,
          annual_borrow_bps=None):
    if os.getenv("LIVE_TRADING_ENABLED", "false").lower() != "false":
        raise RuntimeError("live execution is not implemented; operator sign-off requires a separate reviewed release")
    cash=decimal(initial_cash)
    if cash<=0:raise ValueError('positive hypothetical starting cash required')
    risk_floor=-cash/100
    positions={k:decimal(v) for k,v in (initial_positions or {}).items()}
    basis={k:decimal(initial_unit_costs[k]) if k in (initial_unit_costs or {}) else None for k in positions}
    limits={k:decimal(v) for k,v in (borrow_limits or {}).items()}
    borrow_rates={k:decimal(v) for k,v in (annual_borrow_bps or {}).items()}
    if any(v<0 for v in [*limits.values(),*borrow_rates.values(),*positions.values()]):
        raise ValueError('initial positions and borrow limits must be nonnegative')
    if any(v is not None and v<=0 for v in basis.values()):raise ValueError('initial unit costs must be positive')
    collateral=decimal(assumed_short_collateral_ratio)
    if collateral<1:raise ValueError('collateral assumption must be at least one')
    quotes, records, head = {}, [], "0"*64
    consumed, quote_terms, quote_identity, seen_intents = {}, {}, {}, set()
    pending=[];sequence=0;previous_time=-1
    fees=D(0);realized=D(0);borrow_paid=D(0);ledger_clock=None;unknown_basis=False

    def advance(now):
        nonlocal ledger_clock,cash,borrow_paid
        if ledger_clock is not None:
            if now<ledger_clock:raise ValueError('execution clock reversed')
            for symbol,holding in positions.items():
                if holding<0:
                    charge=-holding*decimal(quotes[symbol]['ask'])*borrow_rates[symbol]/10000*D(now-ledger_clock)/D(365*86400*1_000_000_000)
                    cash-=charge;borrow_paid+=charge
        ledger_clock=now

    def append(intent,result):
        nonlocal head
        if len(records)>=100000:raise ValueError('paper-record window limit exceeded')
        body={'previous':head,'intent':intent,'result':result}
        head=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        records.append({**body,'sha256':head})

    def execute(intent):
        nonlocal cash,fees,realized,unknown_basis
        symbol=intent['symbol'];qty=decimal(intent['quantity']);side=intent['side']
        current=positions.get(symbol,D(0))
        proposed=current+(qty if side=='buy' else -qty)
        if proposed < -limits.get(symbol,D(0)):
            return {'status':'rejected','reason':'inventory_or_borrow_limit'}
        if proposed<0 and symbol not in borrow_rates:
            return {'status':'rejected','reason':'borrow_cost_unavailable'}
        q=quotes.get(symbol)
        if q is None:return {'status':'rejected','reason':'quote_missing'}
        identity=quote_identity[symbol]
        which='ask_size' if side=='buy' else 'bid_size'
        available=decimal(q.get(which,0))-consumed.get((identity,which),D(0))
        quote={**q,which:str(max(D(0),available))}
        checked={**intent,'owned_inventory':current>=qty,'borrow_confirmed':limits.get(symbol,D(0))>0}
        result=paper_fill(checked,[quote])
        if result['status']!='paper_filled':return result
        risk=intent.get('risk_certificate')
        if require_risk:
            if not isinstance(risk,dict):return {'status':'rejected','reason':'risk_certificate_missing'}
            values=risk.get('scenario_pnl_cents')
            if not isinstance(values,list) or len(values)!=16 or any(type(x) is not int for x in values):
                return {'status':'rejected','reason':'invalid_scenario_table'}
            minimum=min(values)
            if risk.get('minimum_pnl_cents')!=minimum or risk.get('quote_id')!=identity:
                return {'status':'rejected','reason':'risk_certificate_mismatch'}
            if D(minimum)/100<risk_floor:return {'status':'rejected','reason':'modeled_one_percent_floor'}
            result['modeled_minimum_pnl']=str(D(minimum)/100)
            result['risk_certificate_sha256']=hashlib.sha256(json.dumps(risk,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        next_cash=cash+decimal(result['cash_delta'])
        future_positions={**positions,symbol:proposed}
        reserve=D(0)
        for asset,holding in future_positions.items():
            if holding<0:
                if asset not in quotes:return {'status':'rejected','reason':'collateral_mark_missing'}
                reserve+=-holding*decimal(quotes[asset]['ask'])*collateral
        if next_cash<reserve:return {'status':'rejected','reason':'hypothetical_cash_or_collateral'}
        price=decimal(result['price'])
        old_basis=basis.get(symbol,D(0))
        if current and (current>0)!=(side=='buy'):
            closed=min(abs(current),qty)
            if old_basis is None:pnl=None;unknown_basis=True
            else:
                pnl=closed*(price-old_basis)*(1 if current>0 else -1)
                realized+=pnl
        else:pnl=D(0)
        if not current or (current>0)==(side=='buy'):
            new_basis=(abs(current)*old_basis+qty*price)/(abs(current)+qty) if old_basis is not None else None
        elif proposed==0:new_basis=D(0)
        elif (proposed>0)!=(current>0):new_basis=price
        else:new_basis=old_basis
        positions[symbol]=proposed;basis[symbol]=new_basis;cash=next_cash
        fees+=decimal(result['fee'])
        consumed[(identity,which)]=consumed.get((identity,which),D(0))+qty
        result.update(quote_id=identity,paper_realized_gross_pnl=str(pnl) if pnl is not None else None,cash_after=str(cash),position_after=str(proposed),
                      certificate_required=require_risk)
        return result

    def drain(before,inclusive):
        while pending and (pending[0][0]<before or (inclusive and pending[0][0]==before)):
            due,_,intent=heapq.heappop(pending)
            advance(due)
            append(intent,execute(intent))

    for event in events:
        now=event['receive_ns']
        if type(now) is not int or now<previous_time:raise ValueError('out-of-order replay')
        drain(now,False)
        advance(now)
        previous_time=now
        kind=event['kind']
        if kind=='quote':
            symbol=event['symbol']
            if symbol not in quotes and len(quotes)>=1024:raise ValueError('symbol limit exceeded')
            identity=event.get('quote_id') or hashlib.sha256(json.dumps({k:v for k,v in event.items() if k!='receive_ns'},sort_keys=True).encode()).hexdigest()
            if not isinstance(identity,str) or not identity or len(identity)>256:raise ValueError('invalid quote identity')
            terms={k:event.get(k) for k in ('symbol','bid','ask','bid_size','ask_size','feed','exchange_ns')}
            if identity in quote_terms and quote_terms[identity]!=terms:raise ValueError('quote ID reused with different terms')
            if identity not in quote_terms and len(quote_terms)>=100000:
                raise ValueError('quote-identity window limit exceeded')
            quote_terms[identity]=terms
            quote_identity[symbol]=identity;quotes[symbol]=event
        elif kind in {'gap','connection_reset'}:
            for symbol in event.get('symbols',list(quotes)):
                if positions.get(symbol,D(0))<0:raise ValueError('borrow mark lost during feed gap')
                quotes.pop(symbol,None);quote_identity.pop(symbol,None)
        elif kind=='paper_intent':
            identifier=event.get('intent_id') or hashlib.sha256(json.dumps(event,sort_keys=True).encode()).hexdigest()
            if identifier in seen_intents:append(event,{'status':'rejected','reason':'duplicate_intent'})
            else:
                if len(seen_intents)>=100000:raise ValueError('intent window limit exceeded')
                seen_intents.add(identifier)
                due=execution_clock(event)
                if len(pending)>=10000:raise ValueError('pending order limit')
                heapq.heappush(pending,(due,sequence,event));sequence+=1
        elif kind!='watermark':raise ValueError('unknown paper replay event')
        drain(now,True)
    while pending:
        _,_,intent=heapq.heappop(pending)
        append(intent,{'status':'rejected','reason':'latency_window_unobserved'})
    return {'schema':'hx1p.paper.v2','live_trading_enabled':False,'records':records,'head':head,
            'hypothetical_cash':str(cash),'positions':{k:str(v) for k,v in positions.items()},
            'paper_realized_gross_pnl':str(realized) if not unknown_basis else None,'paper_execution_fees':str(fees),
            'paper_borrow_fees':str(borrow_paid),'borrow_fee_model':'causal last-ask notional; configured annual bps / 365-day year',
            'realized_income':None,'scenario_minimum_is_global_guarantee':False,
            'assumed_short_collateral_ratio':str(collateral),'risk_certificate_required':require_risk}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    with args.input.open() as source:
        result = audit(json.loads(x) for x in source if x.strip())
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from mission_lab_bridge.runtime import atomic_json
    atomic_json(args.output,result)
