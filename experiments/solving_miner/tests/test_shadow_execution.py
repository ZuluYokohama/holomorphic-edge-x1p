from datetime import datetime
from decimal import Decimal
import unittest

from ledger.shadow_paper_audit import audit, paper_fill

SECOND=1_000_000_000
T=int(datetime.fromisoformat('2026-11-30T10:00:00-05:00').timestamp()*SECOND)


def quote(t=T,identifier='q1',ask='20',**kwargs):
    return {'kind':'quote','receive_ns':t,'quote_id':identifier,'symbol':'ZCSH','bid':'19',
            'ask':ask,'bid_size':'5','ask_size':'5','feed':'sip',**kwargs}


def intent(t=T,identifier='i1',side='buy',quantity='1',latency_ns=0,**kwargs):
    return {'kind':'paper_intent','receive_ns':t,'intent_id':identifier,'symbol':'ZCSH',
            'side':side,'quantity':quantity,'latency_ns':latency_ns,**kwargs}


def watermark(t):return {'kind':'watermark','receive_ns':t}


class ShadowExecutionTests(unittest.TestCase):
    def test_latency_uses_arrival_book(self):
        events=[quote(),intent(T+SECOND//10,latency_ns=SECOND//2),
                quote(T+SECOND//3,'q2',ask='22'),watermark(T+SECOND)]
        result=audit(events,require_risk=False)
        fill=result['records'][0]['result']
        self.assertEqual(fill['price'],'22.0044')
        self.assertEqual(fill['quote_id'],'q2')
        self.assertEqual(fill['execution_ns'],T+3*SECOND//5)
        self.assertEqual(result,audit(events,require_risk=False))

    def test_pending_at_end_has_no_fabricated_fill(self):
        r=audit([quote(),intent(latency_ns=SECOND)],require_risk=False)
        self.assertEqual(r['records'][0]['result']['reason'],'latency_window_unobserved')

    def test_latency_crosses_early_close(self):
        for day in ('2026-11-27','2026-12-24'):
            t=int(datetime.fromisoformat(day+'T12:59:59-05:00').timestamp()*SECOND)
            r=audit([quote(t),intent(t,latency_ns=2*SECOND),watermark(t+2*SECOND)],require_risk=False)
            self.assertEqual(r['records'][0]['result']['reason'],'exchange_closed')

    def test_liquidity_not_reused_by_duplicate_snapshot(self):
        r=audit([quote(),intent(quantity='4'),quote(T+1),intent(T+2,'i2',quantity='4')],require_risk=False)
        self.assertEqual(r['records'][0]['result']['status'],'paper_filled')
        self.assertEqual(r['records'][1]['result']['reason'],'insufficient_displayed_size')
        self.assertEqual(r['positions']['ZCSH'],'4')

    def test_duplicate_order_and_false_inventory_rejected(self):
        a=intent()
        r=audit([quote(),a,a,intent(T+1,'i2',side='sell',quantity='2',owned_inventory=True)],require_risk=False)
        self.assertEqual(r['records'][1]['result']['reason'],'duplicate_intent')
        self.assertEqual(r['records'][2]['result']['reason'],'inventory_or_borrow_limit')

    def test_cash_and_initial_basis(self):
        r=audit([quote(),intent(quantity='2')],initial_cash='10',require_risk=False)
        self.assertEqual(r['records'][0]['result']['reason'],'hypothetical_cash_or_collateral')
        r=audit([quote(),intent(side='sell')],initial_positions={'ZCSH':'1'},require_risk=False)
        self.assertIsNone(r['paper_realized_gross_pnl'])
        r=audit([quote(),intent(side='sell')],initial_positions={'ZCSH':'1'},initial_unit_costs={'ZCSH':'18'},require_risk=False)
        self.assertEqual(r['paper_realized_gross_pnl'],'0.9962')

    def test_borrow_cost_required_and_accrued(self):
        events=[quote(ask='21'),intent(side='sell'),watermark(T+86400*SECOND)]
        r=audit(events,borrow_limits={'ZCSH':'1'},require_risk=False)
        self.assertEqual(r['records'][0]['result']['reason'],'borrow_cost_unavailable')
        r=audit(events,borrow_limits={'ZCSH':'1'},annual_borrow_bps={'ZCSH':'36500'},require_risk=False)
        self.assertEqual(Decimal(r['paper_borrow_fees']),Decimal('.21'))

    def test_risk_table_floor_and_binding(self):
        cert={'scenario_pnl_cents':[0]*16,'minimum_pnl_cents':0,'quote_id':'q1'}
        self.assertEqual(audit([quote(),intent()])['records'][0]['result']['reason'],'risk_certificate_missing')
        r=audit([quote(),intent(risk_certificate=cert)])
        self.assertEqual(r['records'][0]['result']['status'],'paper_filled')
        bad={**cert,'scenario_pnl_cents':[-30000]+[0]*15,'minimum_pnl_cents':-30000}
        self.assertEqual(audit([quote(),intent(risk_certificate=bad)])['records'][0]['result']['reason'],'modeled_one_percent_floor')
        self.assertEqual(audit([quote(),intent(risk_certificate={**cert,'quote_id':'old'})])['records'][0]['result']['reason'],'risk_certificate_mismatch')

    def test_quote_identity_cannot_change_terms(self):
        with self.assertRaises(ValueError):audit([quote(),quote(T+1,ask='21')])

    def test_clock_and_exchange_staleness(self):
        with self.assertRaises(ValueError):paper_fill(intent(timestamp='2026-11-30T11:00:00-05:00'),[quote()])
        self.assertEqual(paper_fill(intent(),[quote(exchange_ns=T-2*SECOND)])['reason'],'exchange_quote_stale_or_future')


if __name__=='__main__':unittest.main()
