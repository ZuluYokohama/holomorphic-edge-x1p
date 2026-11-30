import os
from pathlib import Path
import signal
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import study


class CostStudyTests(unittest.TestCase):
    def test_verified_answer_returns_before_delayed_worker_acknowledgement(self):
        class DelayedAck:
            packets = 0
            def send(self,body,deadline):
                pass
            def receive(self,deadline):
                self.packets += 1
                if self.packets==1:
                    return {"kind":"candidate","plan":[0,2]}
                time.sleep(.035)
                return {"kind":"done","metrics":None,"healthy":True,"status":"PROPOSED"}
        service = object.__new__(study.Service)
        service.arm = "cp_sat"
        service.wire = DelayedAck()
        case,oracle = study.synthetic()
        began = study.clock()
        reply = service.trial(case,oracle,2_000_000_000,began)
        reply.row["returned_ns"] = actual = study.clock()-began
        self.assertEqual(service.wire.packets,1)
        self.assertTrue(study.timely(reply.row))
        with TemporaryDirectory() as d:
            service.settle(reply,study.PrivateWitnesses(Path(d)/"private"))
        self.assertEqual(reply.row["returned_ns"],actual)
        self.assertGreaterEqual(reply.row["cleanup_ns"],30_000_000)
        self.assertEqual(service.wire.packets,2)

    def test_synthetic_end_to_end_exports_only_hashes_and_replays(self):
        case,oracle = study.synthetic()
        size = len(study.canonical(study.model.solver_input(case)))
        cat = {f"synthetic-{i}":{"group":"Bradford","label":"witnessed","source_sha256":"0"*64,
                                 "carriers":2,"rules":1,"domain_entries":8,"payload_bytes":size} for i in range(8)}
        def load(key,cache):
            return {**case,"id":key},oracle
        with TemporaryDirectory() as directory:
            base = Path(directory)
            private = study.PrivateWitnesses(base/"private")
            out = base/"public"
            with patch.object(study,"catalog",return_value=cat),patch.object(study,"load_case",load):
                study.run(out,base/"inputs",private)
            for i in (1,2):
                result = study.read(out/f"run-{i}.json")
                self.assertEqual(len(result["rows"]),32)
                for row in result["rows"]:
                    self.assertTrue(study.timely(row))
                    self.assertNotIn("plan",row)
                    self.assertNotIn("domains",row)
                    self.assertEqual(oracle.verify(private.load(row["witness_sha256"])),0)
            with self.assertRaises(ValueError):
                study.public_row({**row,"plan":[0,2]})
            with self.assertRaises(ValueError):
                study.public_row({**row,"late":[{"plan":[0,2]}]})
            for path in private.path.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777,0o600)

    def test_control_warmups_and_censored_primary_latency(self):
        budget = 2_000_000_000
        rows = []
        starts = {a:[{"warmup_score":0,"warmup_ns":1_000_000}] for a in study.ARMS}
        for arm in study.ARMS:
            for i in range(8):
                wins = arm=="shift"
                rows.append({"case_id":i,"arm":arm,"budget_ns":budget,"witness_sha256":"1"*64 if wins else None,
                             "returned_ns":1_500_000_000 if wins else budget,"error_type":None,
                             "invalid_sha256":None,"status":"PROPOSED" if wins else "UNKNOWN"})
        bounded = study.summarize(rows,starts)
        self.assertTrue(bounded["gate"])
        self.assertEqual(bounded["comparison"],"censored_lower_bound")
        self.assertFalse(bounded["any_baseline_primary_verified"])
        for r in rows:
            if r["arm"]=="sat_order":
                r.update(witness_sha256="1"*64,returned_ns=1_900_000_000,status="PROPOSED")
            if r["arm"]=="shift":
                r["returned_ns"]=1_300_000_000
        observed = study.summarize(rows,starts)
        self.assertEqual(observed["comparison"],"observed_comparative")
        self.assertEqual(study.verdict([observed,bounded])["comparison"],"censored_lower_bound")
        rows[0].update(witness_sha256=None,status="UNKNOWN")
        self.assertFalse(study.summarize(rows,starts)["gate"])
        rows[0].update(witness_sha256="0"*64,status="PROPOSED")
        rows[-1]["status"]="INFEASIBLE"
        self.assertFalse(study.summarize(rows,starts)["gate"])
        rows[-1]["status"]="UNKNOWN"
        starts["choco"]=[]
        self.assertFalse(study.summarize(rows,starts)["gate"])

    def test_stalled_request_delivery_cannot_hold_caller(self):
        with TemporaryDirectory() as directory:
            private = study.PrivateWitnesses(Path(directory)/"private")
            service = study.Service("shift")
            try:
                os.kill(service.process.pid,signal.SIGSTOP)
                case,oracle = study.synthetic()
                case["domains"] = [list(range(500)) for _ in range(500)]
                case["prior"] = [0]*500
                case["max_retunes"] = 500
                began = study.clock()
                reply = service.trial(case,oracle,80_000_000,began)
                row = reply.row
                row["returned_ns"] = study.clock()-began
                service.settle(reply,private)
                self.assertGreater(row["payload_bytes"],500_000)
                self.assertEqual(row["status"],"DELIVERY_TIMEOUT")
                self.assertTrue(row["worker_restarted"])
                self.assertLess(row["returned_ns"],500_000_000)
                case,oracle = study.synthetic()
                began = study.clock()
                reply = service.trial(case,oracle,2_000_000_000,began)
                reply.row["returned_ns"] = study.clock()-began
                self.assertTrue(study.timely(reply.row))
                service.settle(reply,private)
            finally:
                service.close()

    def test_public_and_private_paths_disjoint(self):
        with TemporaryDirectory() as directory:
            a = Path(directory)
            study.paths_disjoint(a/"runs",a/"source",a/"private")
            for raw,private in ((a/"runs",a/"private"),(a/"source",a/"runs"/"private"),(a,a/"private")):
                with self.assertRaises(ValueError):
                    study.paths_disjoint(a/"runs",raw,private)
            with self.assertRaises(ValueError):
                study.PrivateWitnesses(study.ROOT/"public-witnesses")


if __name__=="__main__":
    unittest.main()
