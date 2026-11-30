import itertools
import json
import time
import unittest

from . import benchmark as b
from . import controls
from .sources import Source


def example():
    # The external sides include one known station and one unknown station.
    stations = [100, 200, 300, 400]
    domains = {s: {19, 20, 21, 22, 23} for s in stations}
    prior = {100: 19, 200: 21, 300: 21}
    rows = [
        (100, 21, 21, (200,)),       # Co-channel.
        (200, 19, 21, (100, 300)),   # Positive two-channel, with an external target.
        (300, 21, 20, (100,)),       # External origin, negative one-channel.
        (400, 22, 20, (200,)),       # Unknown external origin, negative two-channel.
        (100, 22, 23, (400,)),       # Unknown external target, positive one-channel.
    ]
    incident = {s: [i for i, (u, _, _, vs) in enumerate(rows) if s == u or s in vs] for s in stations}
    return Source(domains, prior, rows, incident, {})


def accepts(check, result):
    try:
        return check(result)
    except ValueError:
        return None


class VerifierTest(unittest.TestCase):
    def test_original_rows_and_encoded_pairs_agree_for_every_assignment(self):
        source = example()
        core = [100, 200]
        domains, pairs, prior = b._compile_region(source, core)
        self.assertEqual(domains, [{19, 21, 23}, {21, 22, 23}])
        for cap, event in [(1, {}), (2, {"move": [100, 21]}), (0, {"withdraw": 19})]:
            oracle = b.Oracle(b.RegionOracle.from_source(source, core), event, cap)
            allowed = [sorted(c for c in ds if b._spectrum(event, s, c)) for s, ds in zip(core, domains)]
            case = {"stations": core, "domains": allowed, "prior": prior, "max_retunes": cap,
                    "forbidden": [p for p in pairs if p[1] in allowed[p[0]] and p[3] in allowed[p[2]]]}
            for channels in itertools.product(range(18, 25), repeat=2):
                self.assertEqual(accepts(oracle.verify, channels),
                                 accepts(lambda x: b.check(case, x), channels), (cap, event, channels))

    def test_type_shape_and_identity(self):
        src = example()
        verifier = b.Oracle(b.RegionOracle.from_source(src, [100, 200]), {}, 2)
        for channels in ([19], [True, 21], [19, 21.0], [19, 21, 22]):
            self.assertRaises(ValueError, verifier.verify, channels)
        req = {"id": "confirmation-r10-e3", "stations": [1], "domains": [[20, 21]], "prior": [20],
               "forbidden": [], "max_retunes": 1}
        a = b.solver_input(req)
        self.assertEqual(a, b.solver_input({**req, "id": "development-r00-e0"}))
        self.assertNotEqual(req["id"], a["id"])

    def test_controls_on_planted_feasible_and_impossible_repair(self):
        case = {"id": "control", "stations": [100, 200], "domains": [[21], [21, 23]],
                "prior": [19, 21], "forbidden": [[0, 21, 1, 21]], "max_retunes": 2}
        for solve in (controls.greedy, controls.cp_sat, controls.sat_pb):
            output = []
            status = solve(case, time.monotonic_ns() + 5_000_000_000, output.append)
            self.assertEqual((status, output), ("FEASIBLE", [[21, 23]]))
            self.assertEqual(b.check(case, output[0]), 2)
            impossible = {**case, "max_retunes": 1}
            self.assertIn(solve(impossible, time.monotonic_ns() + 5_000_000_000, self.fail),
                          ["UNKNOWN"] if solve == controls.greedy else ["INFEASIBLE"])

    def test_exact_controls_agree_with_exhaustion_on_small_case(self):
        req = {"id": "test", "stations": [1, 2, 3], "domains": [[14, 15], [14, 15], [15, 16]],
               "prior": [16, 14, 15], "forbidden": [[0, 14, 1, 14], [0, 15, 2, 15], [1, 15, 2, 16]]}
        for cap in range(4):
            case = {**req, "max_retunes": cap}
            witnesses = [x for x in itertools.product(*case["domains"])
                         if accepts(lambda p: b.check(case, p), x) is not None]
            for solve in (controls.cp_sat, controls.sat_pb):
                plans = []
                status = solve(case, time.monotonic_ns() + 5_000_000_000, plans.append)
                self.assertEqual(status, "FEASIBLE" if witnesses else "INFEASIBLE")
                self.assertTrue(all(tuple(p) in witnesses for p in plans))

    def test_frozen_development_files_and_control_budgets(self):
        files = sorted((b.HERE / "development").glob("*.json"))
        self.assertEqual(len(files), 16)
        for case_file in files:
            case = json.loads(case_file.read_text())
            region, scenario = case["id"].split("-")[1:]
            if scenario == "e3":
                positive = json.loads((case_file.parent / f"development-{region}-e2.json").read_text())
                self.assertEqual(case["max_retunes"], positive["max_retunes"] - 1)
                self.assertEqual(case["domains"], positive["domains"])


if __name__ == "__main__":
    unittest.main()
