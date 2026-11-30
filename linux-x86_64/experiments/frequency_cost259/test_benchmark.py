from decimal import Decimal
from itertools import product
import json
import unittest

from . import audit, benchmark as model
from .sources import Source


def example(cells, relations, handover=(0, 0, 0, 0), cosite=0, fixed=None):
    return Source('test', frozenset(range(4)), cosite, 1, handover, Decimal('0.001'), Decimal(1),
                  cells, relations, fixed or {})


def accepts(checker, candidate):
    try:
        checker(candidate)
    except ValueError:
        return False
    return True


class Cost259Tests(unittest.TestCase):
    def assert_equivalent(self, source, predicate):
        req = model.compile_case(source)
        oracle = model.SourceOracle(source)
        count = 0
        for values in product(range(4), repeat=len(req['domains'])):
            expected = predicate(*values)
            self.assertEqual(accepts(lambda v: model.check(req, v), values), expected)
            self.assertEqual(accepts(oracle.verify, values), expected)
            count += expected
        self.assertGreater(count, 0)
        return req

    def test_adjacent_only_cost_allows_cochannel(self):
        src = example({6: ('a', 1, set(), None), 9: ('b', 1, set(), None)},
                      {(9, 6): (None, False, (Decimal(0), Decimal('0.005')))})
        req = self.assert_equivalent(src, lambda a, b: abs(a - b) != 1)
        self.assertEqual(req['rules'], [[0, 1, 'ne', 1]])
        src.relations[6, 9] = (None, False, (Decimal('0.005'),))
        req = self.assert_equivalent(src, lambda a, b: abs(a - b) > 1)
        self.assertEqual(req['rules'], [[0, 1, 'gt', 1]])

    def test_directed_handover_role_order_and_fixed_domain(self):
        src = example({3: ('a', 2, set(), None), 5: ('b', 2, {3}, None)},
                      {(5, 3): (None, True, ())}, handover=(0, 2, 1, 0), fixed={(5, 0): 0})
        def valid(a0, a1, b0, b1):
            return (a0 != a1 and b0 == 0 and b1 in (1, 2) and abs(b0 - a1) >= 2 and abs(b1 - a0) >= 1)
        self.assert_equivalent(src, valid)

    def test_directed_override_and_incremental_payload_size(self):
        src = example({0: ('s', 1, set(), None), 1: ('s', 1, set(), None)},
                      {(0, 1): (0, True, ()), (1, 0): (0, True, ())}, handover=(2, 2, 2, 2), cosite=3)
        self.assert_equivalent(src, lambda a, b: True)
        del src.relations[1, 0]
        req = self.assert_equivalent(src, lambda a, b: abs(a - b) >= 3)
        preflight = audit.preflight(src, {'sample': [3, 0]})
        self.assertEqual(preflight['compact_payload_bytes'], len(json.dumps(req, separators=(',', ':'), sort_keys=True)))
        self.assertEqual(preflight['rule_counts'], {'gt': 1})


if __name__ == '__main__':
    unittest.main()
