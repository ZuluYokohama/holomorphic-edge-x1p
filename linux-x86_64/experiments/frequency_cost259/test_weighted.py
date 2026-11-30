import decimal
from decimal import Decimal
from itertools import product
import unittest

from .sources import Source
from . import weighted


def source(cells, relations, *, floor=0, handover=(0, 0, 0, 0), significant='0', maximum='1', fixed=None):
    return Source('example', frozenset(range(4)), floor, 1, handover, Decimal(significant), Decimal(maximum), cells, relations, fixed or {})


def outcome(verify, channels):
    try:
        return verify(channels)
    except ValueError:
        return None


class PositiveInterferenceTests(unittest.TestCase):
    def test_exact_decimal_significance_directions_and_budget_boundaries(self):
        src = source({3: ('a', 1, set(), None), 6: ('b', 1, set(), None)},
                     {(3, 6): (None, False, (Decimal('.0012'), Decimal('.00099'))),
                      (6, 3): (None, False, (Decimal('.0028'), Decimal('.001')))}, significant='.001')
        with decimal.localcontext() as ctx:
            ctx.prec = 1
            ctx.traps[decimal.Inexact] = True
            ctx.traps[decimal.Rounded] = True
            for budget in (0, 9, 10, 39, 40):
                model = weighted.compile_case(src, budget)
                oracle = weighted.SourceOracle(src, budget)
                self.assertEqual((oracle.raw_scale, oracle.scale), (100000, 10000))
                self.assertEqual(model['costs'], [[0, 1, 40, 10]])
                for a, b in product(range(4), repeat=2):
                    d = abs(a-b)
                    raw, exact = ((400, 40) if d == 0 else (199, 10) if d == 1 else (0, 0))
                    self.assertEqual(oracle.source_costs([a,b]), (raw, exact))
                    expected = exact if exact <= budget else None
                    self.assertEqual(outcome(oracle.verify, [a,b]), expected)
                    self.assertEqual(outcome(lambda v: weighted.check(model, v), [a,b]), expected)
        self.assertEqual(weighted.decimal_text(199, 100000), '0.00199')

    def test_upper_threshold_and_spectral_blocks_even_if_max_less_than_significance(self):
        src = source({1: ('a', 1, set(), None), 2: ('b', 1, {2}, None)},
                     {(1, 2): (0, False, (Decimal('0'), Decimal('.2')))}, significant='.3', maximum='.1', fixed={(1, 0): 0})
        model, oracle = weighted.compile_case(src, 0), weighted.SourceOracle(src, 0)
        self.assertEqual(model['costs'], [])
        self.assertEqual(model['rules'], [[0, 1, 'gt', 1]])
        for a, b in product(range(4), repeat=2):
            expected = 0 if (a,b) == (0,3) else None
            self.assertEqual(outcome(oracle.verify, [a,b]), expected)
            self.assertEqual(outcome(lambda v: weighted.check(model, v), [a,b]), expected)

    def test_directed_bcch_roles_and_carrier_pair_expansion(self):
        src = source({1: ('a', 2, set(), None), 9: ('b', 2, set(), None)},
                     {(9, 1): (None, True, (Decimal('.1'), Decimal('.2')))}, handover=(0, 2, 1, 0))
        model, oracle = weighted.compile_case(src, 5), weighted.SourceOracle(src, 5)
        self.assertEqual(len(model['costs']), 4)
        for a0, a1, b0, b1 in product(range(4), repeat=4):
            values = (a0,a1,b0,b1)
            valid = a0 != a1 and b0 != b1 and abs(b0-a1) >= 2 and abs(b1-a0) >= 1
            distance = [abs(x-y) for x in values[:2] for y in values[2:]]
            tally = distance.count(0) + 2 * distance.count(1)
            expected = tally if valid and tally <= 5 else None
            self.assertEqual(outcome(oracle.verify, values), expected)
            self.assertEqual(outcome(lambda v: weighted.check(model, v), values), expected)

    def test_wire_and_overflow_failways(self):
        case = {'id':'private', 'domains':[[3], [3]], 'rules':[], 'costs': [[0,0,2,7],[1,0,3,7],[0,1,4,7]], 'budget':9}
        self.assertEqual(set(weighted.solver_input(case)), {'domains','rules','costs','budget'})
        self.assertEqual(weighted.check(case, [3,3]), 9)
        over = source({1:('a',1,set(),None),2:('b',1,set(),None)},
                      {(1,2):(None,False,(Decimal('.99999999999999999999'),Decimal('.00000000000000000001')))})
        with self.assertRaises(OverflowError):
            weighted.compile_case(over, 7)
        with self.assertRaises(OverflowError):
            weighted.compile_case(over, 2**63)
        with self.assertRaises(ValueError):
            weighted.units(Decimal('.001'), 10)


if __name__ == '__main__':
    unittest.main()
