from hashlib import sha256
import json
import unittest

from experiments.frequency_repack import benchmark as first
from . import benchmark as b


class HistoricalTest(unittest.TestCase):
    def test_selection_keeps_largest_and_maximizes_regions(self):
        pools = {"A": set(range(10)), "B": {1}, "C": {2}, "D": {3, 4}, "E": {5}, "F": {6}}
        links = {"A": {"F"}, "B": {"D"}, "C": {"D"}, "D": {"B", "C"}, "E": set(), "F": {"A"}}
        self.assertEqual(set(b._select_states(pools, links)), {"A", "B", "C", "E"})

    def test_freeze_and_development_reconstruction(self):
        census = json.loads((b.HERE / "census.json").read_text())
        self.assertEqual(sha256((b.HERE / "protocol.json").read_bytes()).hexdigest(), census["protocol_sha256"])
        self.assertEqual(len(census["selected"]), 15)
        cases = b.build_cases(split="development")
        self.assertEqual(len(cases), 10)
        for case, oracle in cases:
            oracle.check_source_label()
            req = b.solver_input(case)
            self.assertEqual(req, json.loads((b.HERE / "development" / (case["id"] + ".json")).read_text()))
            self.assertEqual(req["stations"], list(range(len(case["prior"]))))
            self.assertEqual(set(req), {"id", "stations", "prior", "domains", "forbidden", "max_retunes"})
            self.assertTrue(any(c > 36 for c in req["prior"]))
            if oracle.positive:
                self.assertEqual(first.check(req, oracle._certificate), oracle.original.cap)
            else:
                self.assertRaises(ValueError, oracle.verify, oracle._certificate)


if __name__ == "__main__":
    unittest.main()
