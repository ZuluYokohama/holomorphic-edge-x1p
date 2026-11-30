"""Exhaustive projected-model checks for independent weighted controls."""
from itertools import product
import random
import time
import unittest

from . import choco, controls


def valid(case, plan):
    for u, v, op, gap in case['rules']:
        d = abs(plan[u] - plan[v])
        if not {'eq': d == gap, 'gt': d > gap, 'ne': d != gap}[op]:
            return False
    cost = sum(w0 if plan[u] == plan[v] else w1 if abs(plan[u]-plan[v]) == 1 else 0
               for u, v, w0, w1 in case['costs'])
    return cost <= case['budget']


class WeightedControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        choco.prepare()
        choco.start()

    @classmethod
    def tearDownClass(cls):
        choco.close()

    def check_case(self, case, solvers=None):
        feasible = any(valid(case, plan) for plan in product(*case['domains']))
        for solver in solvers or (controls.cp_sat, choco.solve):
            plans = []
            status = solver(case, time.monotonic_ns()+2_000_000_000, plans.append)
            self.assertEqual(status, 'FEASIBLE' if feasible else 'INFEASIBLE', (case, solver.__name__, status))
            self.assertEqual(len(plans), int(feasible))
            if plans:
                self.assertTrue(valid(case, plans[0]))

    def test_weighted_distance_predicates_against_exhaustive_enumeration(self):
        rng = random.Random(271828)
        for _ in range(70):
            domains = [sorted(rng.sample(range(-2, 3), rng.randint(1, 3))) for _ in range(3)]
            rules = [[rng.randrange(3), rng.randrange(3), rng.choice(('eq','gt','ne')), rng.randrange(3)]
                     for _ in range(rng.randrange(4))]
            costs = [[rng.randrange(3), rng.randrange(3), rng.randrange(6), rng.randrange(6)]
                     for _ in range(rng.randrange(1, 6))]
            for budget in (0, 2, 7):
                self.check_case(dict(domains=domains, rules=rules, costs=costs, budget=budget))

    def test_choco_radix_budget_is_exact_at_int32_and_int63_boundaries(self):
        for weight in (2**31+1, 2**40+1023, 2**62+1, 2**63-1):
            for budget in (weight-1, weight):
                case = {'domains':[[0],[0]], 'rules':[], 'costs':[[0,1,weight,0]], 'budget':budget}
                self.check_case(case, (choco.solve,))
        for budget in (2**63-2, 2**63-1):
            self.check_case({'domains':[[0,1],[0,1]], 'rules':[],
                             'costs':[[0,1,2**62,2**62],[0,1,2**62-1,2**62]], 'budget':budget}, (choco.solve,))
        case = {'domains':[[0],[0]], 'rules':[], 'costs':[[0,1,2**62,0]]*3, 'budget':2**63-1}
        self.check_case(case, (choco.solve,))
        self.assertEqual(controls.cp_sat(case, time.monotonic_ns()+1_000_000_000, lambda p:None), 'RESOURCE_LIMIT')

    def test_empty_domain_and_expired_request_do_not_publish(self):
        case = {'domains':[[]], 'rules':[], 'costs':[], 'budget':0}
        self.check_case(case)
        case['domains'] = [[0]]
        for solver in (controls.cp_sat, choco.solve):
            plans = []
            self.assertEqual(solver(case, time.monotonic_ns()-1, plans.append), 'UNKNOWN')
            self.assertEqual(plans, [])
        # An expired payload must leave the persistent transport reusable.
        self.check_case(case)


if __name__ == '__main__':
    unittest.main()
