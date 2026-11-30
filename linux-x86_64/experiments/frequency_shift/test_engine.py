import itertools
import random
import time
import unittest

from experiments.frequency_native import engine as baseline
from experiments.frequency_native.test_engine import request, valid as valid_original
from . import engine


def valid(case, values):
    return valid_original(case, values) and all(
        abs(values[a] - values[b]) != threshold for a, b, op, threshold in case["rules"] if op == "ne"
    )


class ShiftSolverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine.prepare()
        baseline.prepare()

    def check_case(self, case, compare_baseline=True):
        expected = any(valid(case, candidate) for candidate in itertools.product(*case["domains"]))
        def solve(module):
            solutions = []
            status = module.solve(case, time.monotonic_ns() + 1_000_000_000, solutions.append)
            self.assertEqual(status, "FEASIBLE" if expected else "INFEASIBLE", case)
            self.assertEqual(len(solutions), int(expected))
            if solutions:
                self.assertTrue(valid(case, solutions[0]), case)
            return solutions
        choices = solve(engine)
        counters = engine.last_metrics()
        self.assertLessEqual(counters["arena_used_bytes"] + counters["ffi_buffer_bytes"],
                             counters["workspace_limit_bytes"])
        if compare_baseline:
            self.assertEqual(choices, solve(baseline), case)

    def test_seeded_signed_label_systems(self):
        rng = random.Random(410072)
        distances = (-1, 0, 1, 2, 63, 64, 65, 127, 128, 129, 193)
        labels = (-150, -149, -87, -86, -85, -23, -22, -21, 43)
        for _ in range(600):
            size = rng.randrange(1, 6)
            domains = [rng.sample(labels, rng.randrange(1, 5)) for _ in range(size)]
            rules = [[rng.randrange(size), rng.randrange(size), rng.choice(("eq", "gt")), rng.choice(distances)]
                     for _ in range(rng.randrange(10))]
            self.check_case(request(domains, rules))

    def test_cross_word_support_for_each_value(self):
        # A fixed, otherwise unrelated variable anchors the same global frequency base.
        origin = -110
        positions = (0, 1, 5, 62, 63, 64, 65, 66, 100, 127, 128, 129, 190, 192, 193, 255)
        for op, dist, x in itertools.product(("eq", "gt"), (-1, 0, 1, 62, 63, 64, 65, 126, 127, 128, 129, 260), positions):
            domain = [origin + p for p in (1, 63, 100, 128, 193)]
            self.check_case(request([[origin], [origin+x], domain], [[1, 2, op, dist]]))

    def test_trail_self_duplicates_wide_domains_and_extreme_offsets(self):
        for base in (-2**31, 2**31-195):
            self.check_case(request([[base, base+64], [base+1, base+129], [base+193, base+65]],
                                    [[0,1,"eq",65],[1,2,"gt",62],[2,0,"gt",0]]))
        for rules in ([[0,0,"eq",0]], [[0,0,"eq",1]], [[0,0,"gt",-1]],
                      [[0,1,"gt",0],[0,1,"gt",0],[1,2,"gt",0],[2,0,"gt",0]],
                      [[0,1,"eq",64],[0,1,"gt",64]]):
            self.check_case(request([[130,66]]*3, rules))
        self.check_case(request([], []))
        self.check_case(request([[], [130]], []))
        self.check_case(request([list(range(-10,120)), [119]], [[0,1,"eq",0]]), compare_baseline=False)

    def test_exact_distance_exclusions(self):
        positions = (-193, -130, -129, -128, -66, -65, -64, -63, -1, 0, 1, 63, 64, 65, 127, 128)
        neighbor_domains = ([], [-1], [-1,1], [-1,0,1], [-65,63], [-65,-1,63])
        for value, distance, neighbors in itertools.product(positions, (-1,0,1,63,64,65,128), neighbor_domains):
            self.check_case(request([[-193], [value], neighbors], [[1,2,"ne",distance]]), compare_baseline=False)
        for d in (-1,0,1,64):
            self.check_case(request([[-64,0,64]], [[0,0,"ne",d]]), compare_baseline=False)
        for restrictions in ([[0,1,"ne",1]], [[0,1,"ne",1],[0,1,"eq",0]],
                             [[0,1,"eq",1],[0,1,"ne",1]], [[0,1,"gt",0],[0,1,"ne",1]]):
            self.check_case(request([list(range(762,837)), [763]], restrictions), compare_baseline=False)
        # A forbidden adjacent separation still permits two radios on the same label.
        self.check_case(request([[762], [762]], [[0,1,"ne",1]]), compare_baseline=False)
        self.check_case(request([[762], [763]], [[0,1,"ne",1]]), compare_baseline=False)

    def test_resource_and_deadline_limits(self):
        expire = time.monotonic_ns()
        self.assertEqual(engine.solve(request([[5]], []), expire, lambda _: self.fail()), "UNKNOWN")
        limit_cases = ((request([[-2**31], [2**31-1]], []), 64 << 20),
                       (request([[5,6],[4]], [[1,0,'gt',0]]), 72))
        for case, limit in limit_cases:
            self.assertEqual(engine.solve(case,time.monotonic_ns()+10**9,lambda _: self.fail(),
                                          arena_limit_bytes=limit), "RESOURCE_LIMIT")
            metrics = engine.last_metrics()
            self.assertLessEqual(metrics['arena_used_bytes'] + metrics['ffi_buffer_bytes'], limit)
        case = request([list(range(8)) for _ in range(9)],
                       [[u,v,'gt',0] for u in range(9) for v in range(u)])
        self.assertEqual(engine.solve(case,time.monotonic_ns()+3_000_000,lambda _: self.fail()), "UNKNOWN")
        for case in (request([[1,1]], []), {**request([[1]], []),"max_retunes":0}, request([[1]], [[0,2,"eq",0]])):
            self.assertEqual(engine.solve(case,time.monotonic_ns()+10**9,lambda _: self.fail()), "INVALID")


if __name__ == "__main__":
    unittest.main()
