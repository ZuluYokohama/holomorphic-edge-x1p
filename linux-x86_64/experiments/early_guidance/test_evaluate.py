"""Regression controls for early guidance pairing and its preregistered sign test."""
import json
import sys
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
from evaluate import MODES, SEED_XOR, compare, decision, exact_sign_p, hard_fixed, schedule, seeded_sign, vote


class PairedEvaluationTests(unittest.TestCase):
    def test_cost_ordering_is_exact_and_handles_censoring(self):
        self.assertEqual(vote((1 << 100) - 1, 1 << 100), 1)
        self.assertEqual(vote(None, None), 0)
        self.assertEqual(vote(7, None), 1)
        self.assertEqual(vote(None, 7), -1)

    def test_two_seeds_make_one_case_vote_and_one_feasibility_loss_vetoes(self):
        pairs = {}
        for case in range(7):
            for seed in range(2):
                left = 1
                if case == 0 and seed == 0:
                    left = None
                for mode, cost in (("baseline", 2), ("rational", left)):
                    pairs[case, seed, mode] = {"slot": f"{case}-{seed}-{mode}", "final_cost": cost}
        result = compare(pairs, "rational", "baseline")
        self.assertEqual(result["paired_cases"], {"wins": 6, "losses": 0, "ties": 1})
        self.assertEqual(result["one_sided_p_exact"], "1/64")
        self.assertEqual(result["feasibility_lost_slots"], ["0-0-rational"])
        self.assertFalse(result["passes_nominal_criterion"])
        self.assertEqual(exact_sign_p(0, 0), Fraction(1))
        self.assertEqual(exact_sign_p(3, 1), Fraction(5, 16))

    def test_confirmation_gate_and_prespecified_diagonal_comparison(self):
        def outcome(rational, more_than_diagonal, diagonal):
            return decision({k: {"passes_nominal_criterion": v} for k,v in (
                ("rational_vs_baseline", rational), ("rational_vs_diagonal", more_than_diagonal),
                ("diagonal_vs_baseline", diagonal))})
        no_gate = outcome(False, True, False)
        self.assertEqual(no_gate["selected_mode"], "baseline")
        self.assertIsNone(no_gate["rational_vs_diagonal_passed"])
        self.assertEqual(outcome(True, True, True)["selected_mode"], "rational")
        self.assertEqual(outcome(True, False, False)["selected_mode"], "baseline")
        self.assertEqual(outcome(False, True, True)["selected_mode"], "diagonal")

    def test_grid_and_seed_pairing(self):
        cases = json.loads((HERE.parents[1] / "fixtures/gate3/manifest.json").read_text())["cases"]
        output = {}
        for cohort, count in (("instrumentation", 96), ("confirmation", 576)):
            jobs = schedule(cases, cohort)
            self.assertEqual(len(jobs), count)
            self.assertEqual(len({j["slot"] for j in jobs}), count)
            output[cohort] = {j["case_id"] for j in jobs}
            for name in output[cohort]:
                group = [j for j in jobs if j["case_id"] == name]
                self.assertEqual(len(group), 8)
                self.assertEqual([j["mode"] for j in group[:4]], [j["mode"] for j in group[4:]][::-1])
                self.assertEqual(set(j["mode"] for j in group), set(MODES))
                self.assertEqual(int(group[0]["seed"]) ^ int(group[4]["seed"]), SEED_XOR)
        self.assertTrue(output["instrumentation"].isdisjoint(output["confirmation"]))

    def test_hard_unit_propagation_and_seeded_sign(self):
        formula = b"h -2 3 0\nh 1 1 0\n1 -3 0\nh -1 2 0\nh -4 4 0\n"
        self.assertEqual(hard_fixed(formula), {1,2,3})
        with self.assertRaises(ValueError):
            hard_fixed(b"h 1 0\nh -1 0\n")
        self.assertEqual([seeded_sign(0, i) for i in range(1, 5)], [1, -1, -1, 1])


if __name__ == "__main__":
    unittest.main()
