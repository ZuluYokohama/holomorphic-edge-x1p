"""Join fresh observations; never substitute missing prices or pool observations."""
from collections import deque
from datetime import datetime, timezone
import math
from ledger.shadow_paper_audit import regular_session


class SnapshotAssembler:
    def __init__(self, references):
        self.refs = references
        self.books = {"buy": {}, "sell": {}}
        self.spot_ready = False
        self.fresh = {}
        self.history = deque(maxlen=10000)
        self.last_emitted = 0

    def invalidate(self):
        """A dropped event invalidates every dependency until fresh observations arrive."""
        self.books = {"buy": {}, "sell": {}}
        self.spot_ready = False
        self.fresh.clear()
        self.history.clear()
        self.last_emitted = 0

    def accept(self, source, kind, data, received_ns):
        if kind in {"connection_reset", "unavailable"}:
            if source == "coinbase":
                self.books = {"buy": {}, "sell": {}}
                self.spot_ready = False
            self.fresh.pop(source, None)
            if source == "alpaca":
                self.fresh.pop("ZCSH", None); self.fresh.pop("ZECX", None)
            return None
        if source == "coinbase" and kind == "wire":
            if data.get("type") == "snapshot":
                self.books = {"buy": {float(p):float(q) for p,q in data["bids"]},
                              "sell": {float(p):float(q) for p,q in data["asks"]}}
                self.spot_ready = True
            elif data.get("type") == "l2update":
                if not self.spot_ready:raise ValueError('spot snapshot required before deltas')
                for side,p,q in data["changes"]:
                    p,q=float(p),float(q)
                    if q == 0: self.books[side].pop(p,None)
                    else: self.books[side][p]=q
            else: return None
            if len(self.books['buy'])+len(self.books['sell'])>100000:
                raise ValueError("book exceeds bounded depth; resnapshot required")
            if not self.books['buy'] or not self.books['sell']: return None
            bid,ask=max(self.books['buy']),min(self.books['sell'])
            if bid<=0 or ask<bid: raise ValueError("invalid spot book")
            self.fresh['coinbase']=(received_ns,(bid+ask)/2)
        elif source == "alpaca" and kind == "wire":
            for row in data:
                if row.get('T')=='q' and row.get('S') in {'ZCSH','ZECX'}:
                    self.fresh[row['S']]=(received_ns,(float(row['bp']),float(row['ap'])))
        elif source == "zebra" and kind == "chain_and_mempool":
            chain=data['chain']
            pool=next((p for p in chain['valuePools'] if p['id']=='sapling'),None)
            if pool is None: return None
            pool=float(pool['chainValue'])
            if not math.isfinite(pool) or pool<0: raise ValueError('invalid pool')
            self.history.append((received_ns,pool))
            self.fresh['zebra']=(received_ns,pool)
        if not all(k in self.fresh for k in ('coinbase','ZCSH','ZECX','zebra')): return None
        if any(received_ns-self.fresh[k][0]>1_000_000_000 for k in ('coinbase','ZCSH','ZECX')): return None
        if received_ns-self.fresh['zebra'][0]>15_000_000_000:return None
        timestamp=datetime.fromtimestamp(received_ns/1e9,timezone.utc).isoformat()
        if not regular_session(timestamp):return None
        if self.refs.get('session_date') != datetime.fromtimestamp(received_ns/1e9,timezone.utc).date().isoformat():return None
        old=[(t,p) for t,p in self.history if received_ns-t>=3_600_000_000_000]
        if not old:return None
        ref_ns,ref_pool=old[-1]
        if received_ns-ref_ns>3_615_000_000_000:return None
        if received_ns-self.last_emitted<100_000_000:return None
        self.last_emitted=received_ns
        bid,ask=self.fresh['ZCSH'][1];xbid,xask=self.fresh['ZECX'][1]
        values=[self.refs['zec_prev_4pm'],self.fresh['coinbase'][1],self.refs['zcsh_prev_close'],
                self.refs['zcsh_nav_prev'],bid,ask,self.refs['zecx_prev_close'],xbid,xask,
                self.refs['zec_per_zcsh'],self.fresh['zebra'][1],self.fresh['zebra'][1]-ref_pool]
        if not all(math.isfinite(float(x)) for x in values):raise ValueError('nonfinite joined snapshot')
        return {'values':values,'timestamp':timestamp,'pool_delta_kind':'CONFIRMED_NET_POOL_CHANGE_NOT_SELL_FLOW'}
