import itertools
import random
import time
import unittest

from . import engine


def request(domains, rules):
    return {"domains": domains, "prior": [domain[0] if domain else 0 for domain in domains],
            "rules": rules, "max_retunes": len(domains)}


def valid(case, values):
    if len(values) != len(case["domains"]) or any(v not in d for v, d in zip(values, case["domains"])):
        return False
    for a, b, relation, threshold in case["rules"]:
        distance = abs(values[a] - values[b])
        if relation == "eq" and distance != threshold or relation == "gt" and distance <= threshold:
            return False
    return True


class NativeSolverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine.prepare()

    def assert_matches_enumeration(self, case):
        possible = any(valid(case, values) for values in itertools.product(*case["domains"]))
        answers = []
        status = engine.solve(case, time.monotonic_ns() + 2_000_000_000, answers.append)
        self.assertEqual(status, "FEASIBLE" if possible else "INFEASIBLE", case)
        self.assertEqual(len(answers), int(possible), case)
        if answers:
            self.assertTrue(valid(case, answers[0]), case)
        counters = engine.last_metrics()
        self.assertLessEqual(counters["arena_used_bytes"], counters["arena_limit_bytes"])
        self.assertLessEqual(counters["arena_limit_bytes"] + counters["ffi_buffer_bytes"], counters["workspace_limit_bytes"])

    def test_small_systems_against_enumeration(self):
        rng = random.Random(764)
        for _ in range(300):
            size = rng.randrange(1, 6)
            domains = [rng.sample((16, 18, 31, 54, 65, 792), rng.randrange(1, 5)) for _ in range(size)]
            rules = [[rng.randrange(size), rng.randrange(size), rng.choice(("eq", "gt")), rng.choice((0, 2, 15, 19, 32, 776))]
                     for _ in range(rng.randrange(9))]
            self.assert_matches_enumeration(request(domains, rules))

    def test_duplicates_self_empty_and_disconnected(self):
        for case in (
            request([], []), request([[], [19]], []),
            request([[16, 792]], [[0, 0, "eq", 0], [0, 0, "gt", -1]]),
            request([[16, 792]], [[0, 0, "gt", 0]]),
            request([[16, 792], [792, 16], [90]], [[0, 1, "eq", 776]] * 3),
            request([[16, 792], [792, 16]], [[0, 1, "eq", 776], [1, 0, "eq", 0]]),
            request([[16, 792]] * 3, [[0, 1, "gt", 0], [1, 2, "gt", 0], [2, 0, "gt", 0]]),
            request([[2**31 - 1], [-2**31]], [[1, 0, "gt", 2**31 - 1]]),
            request([list(range(64)), [63]], [[0, 1, "eq", 0]]),
        ):
            self.assert_matches_enumeration(case)

    def test_validation_and_resource_limit(self):
        base = request([[16, 792], [16, 792]], [[0, 1, "gt", 0]])
        def no_plan(_):
            self.fail("Unexpected plan was published")
        for change in ({"max_retunes": 1}, {"rules": [[0, -1, "gt", 0]]},
                       {"prior": [0]}, {"rules": [[0, 1, "lt", 1]]},
                       {"domains": [[True], [1]]}, {"rules": [[0, 1, "eq", 2**31]]},
                       {"domains": [[1, 1], [2]]}):
            self.assertEqual(engine.solve({**base, **change}, time.monotonic_ns() + 10**9, no_plan), "INVALID")
        self.assertEqual(engine.solve(request([list(range(65))], []), time.monotonic_ns() + 10**9, no_plan), "RESOURCE_LIMIT")
        for limit in (0, 1, 48, 96):
            self.assertEqual(engine.solve(base, time.monotonic_ns() + 10**9, no_plan, arena_limit_bytes=limit), "RESOURCE_LIMIT")
            m = engine.last_metrics()
            self.assertLessEqual(m["arena_used_bytes"] + m["ffi_buffer_bytes"], limit)
        self.assertEqual(engine.solve(base, time.monotonic_ns() + 10**9, no_plan,
                                      arena_limit_bytes=engine.DEFAULT_ARENA_BYTES + 1), "INVALID")

    def test_expiry_and_callback_metrics(self):
        case = request([[16, 792], [16, 792]], [[1, 0, "gt", 0]])
        self.assertEqual(engine.solve(case, time.monotonic_ns(), lambda _: self.fail()), "UNKNOWN")
        metrics = []
        def callback(_):
            metrics.append(engine.last_metrics())
            raise LookupError("caller accepted")
        with self.assertRaisesRegex(LookupError, "caller accepted"):
            engine.solve(case, time.monotonic_ns() + 10**9, callback)
        self.assertGreater(metrics[0]["decisions"], 0)
        self.assertGreater(metrics[0]["arc_revisions"], 0)

    def test_expiry_can_interrupt_native_search(self):
        # Pairwise inequalities on nine variables and eight labels have no complete assignment.
        case = request([list(range(8)) for _ in range(9)],
                       [[u, v, "gt", 0] for u in range(9) for v in range(u)])
        status = engine.solve(case, time.monotonic_ns() + 3_000_000, lambda _: self.fail())
        self.assertEqual(status, "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
