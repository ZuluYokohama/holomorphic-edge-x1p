"""Generated test records are synthetic, never pilot evidence."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from .evaluate import evaluate, pairs_digest, public_receipt, rows_digest


class PilotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.private = "unit-test-only-sensitive-tag"
        self.start = datetime(2025, 1, 2, tzinfo=timezone.utc)
        self.window = dict(window_start=self.ts(0), window_end=self.ts(86_400))
        self.source = self.save("private-source", {"fixture": self.private})
        self.manifest = {"schema": 1, "evidence_kind": "buyer_observed", "batches": []}
        self.protocol = self.record("protocol", frozen_at=self.ts(-2), deployment_scope=self.private, technical_criterion="candidate_meets_contract",
                                    original_checker=self.source, quality_contract=self.source, batch_deadline_ms=2000)
        self.job = {"job":"job", "input_sha256":self.source["sha256"]}
        self.roster = self.record("roster", freeze_log=self.source, protocol_sha256=self.protocol["sha256"],
                                  frozen_at=self.ts(-1), batches=[dict(batch_id="batch", order=["incumbent","candidate"],
                                                                        jobs=[self.job])], **self.window)
        self.manifest.update(protocol=self.protocol, roster=self.roster)
        self.set_receipts()
        self.volume = self.record("volume", observed_workload_sha256=rows_digest([["batch","job",self.job["input_sha256"]]]),
                                  observed_jobs=1, observed_batches=1, volume_log=self.source, **self.window)
        self.manifest["volume"] = self.volume
        self.set_cost()
        self.manifest["acceptance"] = None

    def ts(self, seconds):
        return (self.start + timedelta(seconds=seconds)).isoformat().replace("+00:00","Z")

    def save(self, key, obj):
        data = json.dumps(obj,sort_keys=True).encode()
        name = key + ".json"
        (self.folder/name).write_bytes(data)
        return {"path":name,"sha256":sha256(data).hexdigest()}

    def record(self, kind, tag="", **kw):
        return self.save(kind+tag, dict(kind=kind,evidence_kind="buyer_observed",**kw))

    def set_cost(self, released=200, fixed=500, recurring=100):
        self.manifest["cost"] = self.record("cost", currency="USD", deployment_cost_minor=fixed,
            incremental_operating_cost_minor=recurring, realized_savings_minor=released,
            deployment_log=self.source, operating_cost_log=self.source, realized_savings_log=self.source,
            protocol_sha256=self.protocol["sha256"],volume_sha256=self.volume["sha256"],**self.window)

    def set_receipts(self, candidate_status="accepted", late=False, bad_interval=False, incumbent_status="accepted"):
        pair = {"batch_id":"batch"}
        for i, arm in enumerate(("incumbent","candidate")):
            info = dict(batch_id="batch",arm=arm)
            shared = dict(checker_sha256=self.source["sha256"],quality_sha256=self.source["sha256"])
            check = self.record("checker_log",arm,**info,**shared,original_export=self.source,
                                outcomes=[dict(**self.job,status=candidate_status if i else incumbent_status,
                                               checked_plan_sha256=self.source["sha256"])])
            observation = self.record("analyst_observation",arm,**info,original_export=self.source,
                        blocked_intervals_ms=[[0,800] if not i else ([0,1500] if bad_interval else [80,180])])
            pair[arm] = self.record("batch_receipt",arm,**info,**shared,started_at=self.ts(i*10),
                                   makespan_ms=2100 if late and i else 1000,original_checker_log=check,
                                   analyst_observation_log=observation)
        self.manifest["batches"] = [pair]

    def run_eval(self):
        self.save("manifest",self.manifest)
        return evaluate(self.folder/"manifest.json")

    def test_measured_wait_payback_and_observed_net_recovery(self):
        r=self.run_eval()
        self.assertEqual((r["technical_status"],r["mean_equivalent_batch_wait_displaced_ms"],
                          r["payback_days_at_observed_rate"]),("passed",700,5))
        self.assertEqual(r["commercial_conclusion"],"not_demonstrated")
        self.set_cost(released=700)
        self.assertEqual(self.run_eval()["commercial_conclusion"],"measured_cost_recovery_in_observation_window")

    def test_buyer_acceptance_bound_to_receipts_and_redacted(self):
        self.set_cost(released=0)
        self.manifest["acceptance"]=self.record("acceptance", decision="accepted", decided_at=self.ts(86401),
            decision_log=self.source, protocol_sha256=self.protocol["sha256"],roster_sha256=self.roster["sha256"],
            cost_sha256=self.manifest["cost"]["sha256"],volume_sha256=self.volume["sha256"],
            paired_receipts_sha256=pairs_digest(self.manifest["batches"]))
        report=self.run_eval()
        self.assertEqual(report["commercial_conclusion"],"buyer_accepted_scoped_trial")
        self.assertIsNone(report["payback_days_at_observed_rate"])
        redacted=json.dumps(public_receipt(report))
        for private in (self.private,self.source["sha256"],"private-source","USD","cost_minor"):
            self.assertNotIn(private,redacted)
        self.set_receipts(candidate_status="timeout")
        self.assertEqual(self.run_eval()["commercial_conclusion"],"not_demonstrated")

    def test_unserved_or_late_work_never_earns_equal_quality_savings(self):
        for status,late in (("timeout",False),("rejected",False),("error",False),("accepted",True)):
            self.set_cost(released=5000)
            self.set_receipts(status,late)
            r=self.run_eval()
            self.assertEqual(r["technical_status"],"failed")
            self.assertEqual(r["commercial_conclusion"],"not_demonstrated")
            self.assertIsNone(r["mean_equivalent_batch_wait_displaced_ms"])
            self.assertIsNone(r["payback_days_at_observed_rate"])

    def test_template_missing_tampered_and_unmatched_stay_unproven(self):
        self.assertEqual(evaluate(Path(__file__).with_name("manifest.template.json"))["commercial_conclusion"],"not_demonstrated")
        self.set_cost(released=5000)
        self.set_receipts(bad_interval=True)
        self.assertEqual(self.run_eval()["technical_status"],"unverified")
        self.set_receipts()
        self.manifest["cost"] = None
        result = self.run_eval()
        self.assertEqual((result["technical_status"],result["commercial_conclusion"]),("passed","not_demonstrated"))
        self.set_cost(released=10000)
        self.manifest["volume"] = dict(self.volume,sha256="0"*64)
        self.assertEqual(self.run_eval()["commercial_conclusion"],"not_demonstrated")
        self.manifest["cost"] = {"path":"../outside","sha256":"0"*64}
        self.manifest["volume"] = self.volume
        result=self.run_eval()
        self.assertEqual(result["commercial_conclusion"],"not_demonstrated")
        self.assertFalse(public_receipt(result)["evidence_complete"])
        self.manifest["batches"]=[]
        self.assertEqual(self.run_eval()["technical_status"],"unverified")

    def test_coverage_gain_is_eligible_without_fabricated_wait_savings(self):
        self.set_receipts(incumbent_status="timeout")
        self.set_cost(released=0)
        self.manifest["acceptance"]=self.record("acceptance", decision="accepted", decided_at=self.ts(86401),
            decision_log=self.source, protocol_sha256=self.protocol["sha256"],roster_sha256=self.roster["sha256"],
            cost_sha256=self.manifest["cost"]["sha256"],volume_sha256=self.volume["sha256"],
            paired_receipts_sha256=pairs_digest(self.manifest["batches"]))
        r=self.run_eval()
        self.assertEqual(r["technical_status"],"passed")
        self.assertEqual(r["accepted_job_gain"],1)
        self.assertEqual(r["wait_comparison"],"incumbent_coverage_or_deadline_shortfall")
        self.assertIsNone(r["mean_equivalent_batch_wait_displaced_ms"])
        self.assertEqual(r["commercial_conclusion"],"buyer_accepted_scoped_trial")
        # Freeze a separate hypothetical protocol to test the stronger option.
        proto=json.loads((self.folder/self.protocol["path"]).read_bytes())
        proto["technical_criterion"]="both_arms_meet_contract"
        self.protocol=self.save("strict",proto)
        old_roster=json.loads((self.folder/self.roster["path"]).read_bytes())
        old_roster["protocol_sha256"]=self.protocol["sha256"]
        self.manifest.update(protocol=self.protocol,roster=self.save("strict-roster",old_roster),acceptance=None)
        self.set_cost(released=5000)
        self.assertEqual(self.run_eval()["technical_status"],"failed")
        self.assertEqual(self.run_eval()["commercial_conclusion"],"not_demonstrated")

    def test_volume_requires_matching_observed_workload(self):
        self.set_cost(released=10000)
        self.manifest["volume"]=self.record("volume", observed_workload_sha256="0"*64, observed_jobs=1,
                                observed_batches=1,volume_log=self.source,**self.window)
        self.assertEqual(self.run_eval()["commercial_conclusion"],"not_demonstrated")
