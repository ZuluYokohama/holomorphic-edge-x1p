import hashlib
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from experiments.frequency_search import study

from experiments.frequency_search.study import ARMS, schedule, summary, verdict


def example_rows():
    rows = []
    for arm, elapsed, cost in zip(ARMS, [60,100,120,110], [2,2,1,3]):
        for i in range(4):
            positive = i != 3
            rows.append({"case_id": f"development-r00-e{i}", "arm": arm,
                         "budget_ns": 2000, "plan": [16,17] if positive else None,
                         "retunes": cost if positive else None, "error": None,
                         "invalid": None, "verified_ns": elapsed-1 if positive else None,
                         "returned_ns": elapsed})
    return rows


class FrozenGateTests(unittest.TestCase):
    def test_version_checks_use_self_contained_hashed_requirements(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(study, "ROOT", Path(tmp)):
            path = Path(tmp) / "experiments/frequency_repack/requirements.lock"
            path.parent.mkdir(parents=True)
            path.write_text("# package lock\n\nsample==1.2 --hash=sha256:" + "c" * 64 + "\n")
            with patch.object(study, "version", return_value="1.2"):
                self.assertEqual(study.dependencies(), {"sample": "1.2"})
                path.write_text("sample==1.2 --hash=sha256:oops\n")
                with self.assertRaisesRegex(ValueError, "wheel hash"):
                    study.dependencies()

    def test_development_archive_matches_original_measured_byte_streams(self):
        archive = study.HERE / "snapshots/development-v1.tar.gz"
        expected_digest = "19d58d8298209eb67489537784532bdacb7597b79e7fb5f540a078db387e2e4f"
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), expected_digest)
        expected = json.loads((study.HERE / "runs/development-v1/setup.json").read_bytes())["sources"]
        with tarfile.open(archive) as tar:
            self.assertEqual(tar.getnames(), sorted(expected))
            for entry in tar:
                self.assertTrue(entry.isfile())
                self.assertEqual(hashlib.sha256(tar.extractfile(entry).read()).hexdigest(), expected[entry.name])

    def test_recorded_worker_request_is_the_historical_blinded_payload(self):
        _, _, historical, candidate = study.configuration(Path("protocol-historical-v1.json"))
        self.assertEqual(candidate, "experiments.frequency_search.propagation")
        service = object.__new__(study.Service)
        service.name = "repair"
        service.workload = historical
        class Capture:
            def send_bytes(self, data):
                self.packet = json.loads(data)
            def poll(self, _):
                return True
            def recv_bytes(self):
                return b'{"kind":"done","status":"UNKNOWN"}'
        service.pipe = Capture()
        case = {"id": "development-r01-e3", "stations": [56579, 72612], "prior": [40, 43],
                "domains": [[14], [15]], "forbidden": [], "max_retunes": 1}
        began = study.time.monotonic_ns()
        record, done = service.trial(case, None, 2_000_000_000, began)
        transmitted = service.pipe.packet["case"]
        self.assertTrue(done)
        self.assertEqual(transmitted["stations"], [0,1])
        self.assertEqual(transmitted, historical.solver_input(case))
        self.assertNotEqual(transmitted["id"], case["id"])
        self.assertEqual(record["payload_sha256"], study.digest(study.canonical(transmitted)))

    def test_false_infeasibility_on_a_certified_positive_blocks_historical_gate(self):
        rows = example_rows()
        row = next(r for r in rows if r["arm"] == "cp_sat")
        row.update(plan=None, retunes=None, verified_ns=None, service_status="INFEASIBLE")
        report = summary(rows, certified_positive=True)
        self.assertEqual(report["cp_sat"]["false_infeasibility_reports"], 1)
        self.assertFalse(report["candidate_meets_run_gate"])
        row["service_status"] = "UNKNOWN"
        self.assertTrue(summary(rows, certified_positive=True)["candidate_meets_run_gate"])

    def test_only_fastest_control_sets_cost_limit(self):
        rows = example_rows()
        passed = summary(rows)
        self.assertEqual(passed["fastest_controls"], ["greedy"])
        self.assertTrue(passed["candidate_meets_run_gate"])
        rows[0]["retunes"] += 1
        self.assertFalse(summary(rows)["candidate_meets_run_gate"])

    def test_coverage_and_actual_return_time(self):
        rows = example_rows()
        rows[0]["returned_ns"] = 2001
        values = summary(rows)
        self.assertEqual(values["repair"]["p95_ns"], 2000)
        self.assertFalse(values["candidate_preserves_coverage"])
        self.assertFalse(values["candidate_meets_run_gate"])

    def test_negative_result_or_broken_control_blocks_gate(self):
        rows = example_rows()
        rows[3]["invalid"] = {"reason": "impossible cap", "plan": [17, 16]}
        self.assertEqual(summary(rows)["repair"]["negative_control_false_positives"], 1)
        self.assertFalse(summary(rows)["candidate_meets_run_gate"])
        rows = example_rows()
        rows[7]["error"] = "worker failure"
        self.assertFalse(summary(rows)["candidate_meets_run_gate"])

    def test_two_runs_and_split_are_distinct(self):
        self.assertFalse(verdict("development", [True,True])["qualified_on_confirmation"])
        self.assertFalse(verdict("confirmation", [True,False])["qualified_on_confirmation"])
        self.assertTrue(verdict("confirmation", [True,True])["qualified_on_confirmation"])

    def test_schedules_are_balanced(self):
        cases = [None] * 16
        for reverse in (True, False):
            tasks = schedule(cases, 17, reverse)
            self.assertEqual(len(set(tasks)), 16 * len(ARMS))
            self.assertEqual([arm for _,arm in tasks[::4]].count("repair"), 4)


if __name__ == "__main__":
    unittest.main()
