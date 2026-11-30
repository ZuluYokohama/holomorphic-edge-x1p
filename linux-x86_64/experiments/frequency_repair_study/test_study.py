"""Validate frozen four-arm schedules using synthetic positive-cost requests only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import study


def synthetic_inputs():
    case, oracle = study.synthetic()
    catalog = {name: {"group": name, "scale": 100, "raw_scale": 1000, "best_verified_units": 4}
               for name in ("synthetic-A", "synthetic-B")}
    spec = study.read(study.PROTOCOL)
    orders = [study.order(catalog, seed, i == 1) for i, seed in enumerate(spec["seeds"])]

    def load(key, cache):
        if key not in catalog:
            raise AssertionError("Only the synthetic development fixture may be admitted")
        return {**case, "id": key}, oracle
    return (spec, catalog, orders), load


class FourArmTests(unittest.TestCase):
    def test_gate_requires_repair_to_beat_every_control_and_each_network(self):
        spec, cat, _ = synthetic_inputs()[0]
        by_network = ({"repair": 40, "weighted": 42, "cp_sat": 90, "choco": 65},
                      {"repair": 1, "weighted": 100, "cp_sat": 109, "choco": 110})
        rows = [{"arm": a, "case_id": k, "status": "PROPOSED", "budget_ns": 200,
                 "witness_sha256": "x", "error_type": None, "invalid_sha256": None,
                 "returned_ns": obs[a]} for k, obs in zip(cat, by_network) for a in study.ARMS]
        warm = {a: [{"warmup_score": 4, "warmup_raw_score": 43, "warmup_ns": 1}] for a in study.ARMS}
        self.assertTrue(study.comparison(rows)["gate"])
        self.assertFalse(study.summary(rows, warm, cat, "confirmation", spec)["gate"])
        for row in rows:
            if row["arm"] != "repair":
                row.update(witness_sha256=None, status="UNKNOWN", returned_ns=200)
        result = study.summary(rows, warm, cat, "confirmation", spec)
        self.assertTrue(result["gate"])
        self.assertEqual(result["comparison"], "censored_lower_bound")
        for arm in study.ARMS:
            warm[arm][0]["warmup_score"] = -1
            self.assertFalse(study.summary(rows, warm, cat, "confirmation", spec)["gate"])
            warm[arm][0]["warmup_score"] = 4
        rows[-1]["status"] = "INFEASIBLE"
        self.assertFalse(study.summary(rows, warm, cat, "confirmation", spec)["gate"])

    def test_registered_schedule_has_sixteen_caller_requests(self):
        spec, catalog, orders = study.setup_for("confirmation")
        self.assertEqual(set(catalog), {"K", "SWISSCOM"})
        self.assertEqual(len(set(v["group"] for v in catalog.values())), 2)
        self.assertEqual(len(orders), 2)
        for schedule in orders:
            self.assertEqual(len(schedule), 8)
            self.assertEqual({tuple(item) for item in schedule}, {(k, a) for k in catalog for a in study.ARMS})
        self.assertEqual(spec["deadline_ns"], 10_000_000_000)

    def test_four_real_backends_and_independent_source_archive_replay(self):
        setup, load = synthetic_inputs()
        with TemporaryDirectory() as temp:
            root = Path(temp)
            private = study.base.PrivateWitnesses(root / "private")
            out = root / "public"
            with patch.object(study, "setup_for", return_value=setup), patch.object(study.model, "load_case", load):
                study.run(out, "development", root / "data", private)
            metric_names = set()
            for i in (1, 2):
                record = study.read(out / f"run-{i}.json")
                self.assertEqual(len(record["rows"]), 8)
                for row in record["rows"]:
                    self.assertTrue(study.base.timely(row))
                    self.assertEqual((row["raw_score"], row["score"]), (43, 4))
                    self.assertTrue((private.path / row["witness_sha256"]).is_file())
                    self.assertNotIn("plan", row)
                    if row["arm"] == "repair":
                        observed = row["native_metrics"]
                        self.assertTrue(study.REPAIR_COUNTERS.issubset(observed))
                        self.assertEqual(observed["seed_complete"], 1)
                        metric_names.update(observed)
                        for extra in ("plan", "budget_prunes"):
                            with self.assertRaises(ValueError):
                                study.public_row({**row, "native_metrics": {**observed, extra: 27}})
                        with self.assertRaises(ValueError):
                            study.validate_row({**row, "native_metrics": {**observed, "arena_used_bytes": 2**32}},
                                               *load(row["case_id"], None), private, 10_000_000_000)
                    elif row["arm"] == "weighted":
                        self.assertIn("budget_prunes", row["native_metrics"])
            self.assertEqual(len(metric_names), 15)
            stage = root / "extracted"
            with tarfile.open(out / "sources.tar.gz") as archive:
                archive.extractall(stage, filter="data")
            # Import every planner wrapper in the isolated tree before replaying the
            # private synthetic witnesses. A dependency falling back to the worktree fails.
            script = """
import sys
from pathlib import Path
from unittest.mock import patch
from experiments.frequency_repair_study.test_study import study, synthetic_inputs
from experiments.frequency_repair import engine as repair
from experiments.frequency_weighted import engine as weighted
from experiments.frequency_weighted_study import choco, controls
stage, out, private = map(Path, sys.argv[1:])
assert study.digest(study.canonical(study.sources())) == study.digest(study.canonical(study.read(out/'setup.json')['sources']))
assert all(Path(m.__file__).is_relative_to(stage) for name,m in sys.modules.items()
           if name.startswith('experiments.') and getattr(m,'__file__',None))
setup, load = synthetic_inputs()
with patch.object(study, 'setup_for', return_value=setup), patch.object(study.model, 'load_case', load):
    study.replay(out, stage/'data', study.base.PrivateWitnesses(private), (out/'manifest.sha256').read_text().strip())
"""
            subprocess.run([sys.executable, "-B", "-c", script, str(stage), str(out), str(private.path)],
                           cwd=stage, env={**os.environ, "PYTHONPATH": str(stage)}, check=True)


if __name__ == "__main__":
    unittest.main()
