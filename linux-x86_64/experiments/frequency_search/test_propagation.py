import itertools
import random
import time
import unittest

from experiments.frequency_search.propagation import solve


def valid(case, plan):
    return (all(c in d for c, d in zip(plan, case["domains"]))
            and sum(x != y for x, y in zip(plan, case["prior"])) <= case["max_retunes"]
            and not any(plan[u] == a and plan[v] == b for u, a, v, b in case["forbidden"]))


class PropagationTests(unittest.TestCase):
    def test_all_caps_against_exhaustion(self):
        rng = random.Random(20261130)
        colors = (0, 1, 2, 3)
        for _ in range(220):
            n = rng.randint(1, 6)
            case = {"domains": [rng.sample(colors, rng.randint(1,4)) for _ in range(n)],
                    "prior": [rng.choice(colors) for _ in range(n)],
                    "forbidden": [[rng.randrange(n), rng.choice(colors), rng.randrange(n), rng.choice(colors)]
                                  for _ in range(rng.randrange(20))]}
            for cap in range(n+1):
                case["max_retunes"] = cap
                expected = any(valid(case, p) for p in itertools.product(*case["domains"]))
                plans = []
                status = solve(case, time.monotonic_ns() + 1_000_000_000, plans.append)
                self.assertEqual(status, "FEASIBLE" if expected else "INFEASIBLE", case)
                self.assertEqual(len(plans), int(expected))
                self.assertTrue(all(valid(case, p) for p in plans))

    def test_budget_forces_old_channels_after_propagation(self):
        case = {"domains":[[2],[2,3],[3,4],[5,6]], "prior":[1,2,3,5], "max_retunes":3,
                "forbidden":[[0,2,1,2],[1,3,2,3]]}
        plans = []
        self.assertEqual(solve(case,time.monotonic_ns()+1_000_000_000,plans.append),"FEASIBLE")
        self.assertEqual(plans,[[2,3,4,5]])
        case["max_retunes"]=2
        self.assertEqual(solve(case,time.monotonic_ns()+1_000_000_000,self.fail),"INFEASIBLE")
        self.assertEqual(solve(case,0,self.fail),"UNKNOWN")


if __name__ == "__main__":
    unittest.main()
