import itertools
import random
import unittest
from time import monotonic_ns

from repair import solve


def acceptable(case, answer):
    return (
        all(c in d for c, d in zip(answer, case["domains"], strict=True))
        and sum(a != b for a, b in zip(answer, case["prior"], strict=True))
        <= case["max_retunes"]
        and not any(answer[u] == a and answer[v] == b
                    for u, a, v, b in case["forbidden"])
    )


class RepairTests(unittest.TestCase):
    def test_tiny_against_exhaustion(self):
        rng = random.Random(18241)
        for _ in range(160):
            n = rng.randint(1, 6)
            choices = list(range(3))
            case = {
                "domains": [rng.sample(choices, rng.randint(1, 3)) for _ in range(n)],
                "prior": rng.choices(choices, k=n),
                "forbidden": [[u, a, v, b] for u, v in itertools.combinations(range(n), 2)
                              for a, b in itertools.product(choices, repeat=2)
                              if rng.random() < 0.25],
            }
            for cap in range(n + 1):
                case["max_retunes"] = cap
                expected = any(acceptable(case, plan)
                               for plan in itertools.product(*case["domains"]))
                for lazy in (False, True):
                    answers = []
                    solve(case, monotonic_ns() + 1_000_000_000, answers.append, lazy=lazy)
                    self.assertEqual(len(answers), int(expected), (case, lazy))
                    self.assertTrue(all(acceptable(case, plan) for plan in answers), (case, lazy))

    def test_displacement_with_locked_station_and_new_pair(self):
        case = {"domains": [[2], [2, 3], [3, 4], [5, 6], [5]],
                "prior": [1, 2, 3, 5, 5], "max_retunes": 4,
                "forbidden": [[0, 2, 1, 2], [1, 3, 2, 3], [3, 5, 4, 5]]}
        results = []
        solve(case, monotonic_ns() + 1_000_000_000, results.append)
        self.assertEqual(results, [[2, 3, 4, 6, 5]])

    def test_empty_domain_and_expired_request(self):
        case = {"domains": [[]], "prior": [3], "max_retunes": 1, "forbidden": []}
        solve(case, monotonic_ns() + 1_000_000, self.fail)
        case["domains"] = [[3]]
        solve(case, monotonic_ns() - 1, self.fail)


if __name__ == "__main__":
    unittest.main()
