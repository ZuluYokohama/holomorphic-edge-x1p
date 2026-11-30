import itertools
import random
import time
import unittest

from experiments.frequency_search.reduced_sat import presolve, solve


def valid(case, plan):
    return (len(plan) == len(case["prior"])
            and all(c in d for c, d in zip(plan, case["domains"]))
            and sum(x != y for x, y in zip(plan, case["prior"])) <= case["max_retunes"]
            and not any(plan[u] == a and plan[v] == b for u, a, v, b in case["forbidden"]))


class ReducedSatTests(unittest.TestCase):
    def test_exhaustive_solution_sets_and_sat_witness(self):
        rng = random.Random(168220)
        colors = (0, 1, 2)
        for _ in range(220):
            n = rng.randint(1, 6)
            case = {"domains": [rng.sample(colors, rng.randint(1,3)) for _ in range(n)],
                    "prior": [rng.choice(colors) for _ in range(n)],
                    "forbidden": [[rng.randrange(n), rng.choice(colors), rng.randrange(n), rng.choice(colors)]
                                  for _ in range(rng.randrange(16))]}
            for cap in range(n+1):
                case["max_retunes"] = cap
                expected = {p for p in itertools.product(*case["domains"]) if valid(case, p)}
                deadline = time.monotonic_ns() + 2_000_000_000
                status, reduced, active, fixed = presolve(case, deadline)
                observed = set()
                if status == "READY":
                    for p in itertools.product(*reduced["domains"]):
                        if valid(reduced, p):
                            full = fixed.copy()
                            for i,c in zip(active,p):
                                full[i]=c
                            observed.add(tuple(full))
                self.assertEqual(expected, observed)
                plans = []
                status = solve(case, deadline, plans.append)
                self.assertEqual(status, "FEASIBLE" if expected else "INFEASIBLE")
                self.assertEqual(len(plans), int(bool(expected)))
                self.assertTrue(all(tuple(p) in expected for p in plans))

    def test_self_pairs_pins_and_residual_cap(self):
        case = {"prior":[1,0,2,9], "domains":[[0,1],[1],[1,2],[8,9]], "max_retunes":2,
                "forbidden":[[0,1,0,1],[0,1,0,0],[1,1,2,1],[2,2,3,8]]}
        plans = []
        self.assertEqual(solve(case,time.monotonic_ns()+1_000_000_000,plans.append),"FEASIBLE")
        self.assertEqual(plans,[[0,1,2,9]])
        case["max_retunes"]=1
        self.assertEqual(solve(case,time.monotonic_ns()+1_000_000_000,self.fail),"INFEASIBLE")
        self.assertEqual(solve(case,0,self.fail),"UNKNOWN")


if __name__ == "__main__":
    unittest.main()
