from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from . import study


class WeightedStudyTests(unittest.TestCase):
    def test_warm_fixture_requires_positive_filtered_cost_and_separate_raw_score(self):
        case,oracle=study.synthetic()
        answers=[]
        for plan in product(*case["domains"]):
            try:
                answers.append(study.compare_plan(case,oracle,plan))
            except ValueError:
                pass
        self.assertEqual(answers,[(43,4),(43,4)])
        self.assertEqual(set(study.model.solver_input(case)),{"domains","costs","rules","budget"})

    def test_per_network_gate_can_fail_despite_pooled_speed(self):
        keys=("network-a","network-b")
        cat={k:{"group":k} for k in keys}
        rows=[]
        for k in keys:
            for arm in study.ARMS:
                times={"weighted":(40,1),"cp_sat":(42,100),"choco":(65,110)}
                rows.append({"case_id":k,"arm":arm,"witness_sha256":"x","budget_ns":200,
                             "returned_ns":times[arm][keys.index(k)],"status":"PROPOSED","error_type":None,"invalid_sha256":None})
        ready={a:[{"warmup_score":4,"warmup_raw_score":43,"warmup_ns":1}] for a in study.ARMS}
        spec={"require_each_confirmation_network":True}
        results=study.summary(rows,ready,cat,"confirmation",spec)
        self.assertTrue(study.comparison(rows)["gate"])
        self.assertFalse(results["gate"])
        self.assertFalse(results["networks"][keys[0]]["gate"])
        self.assertTrue(results["networks"][keys[1]]["gate"])
        for r in rows:
            if r["arm"]!="weighted":
                r.update(witness_sha256=None,status="UNKNOWN",returned_ns=200)
        censored=study.summary(rows,ready,cat,"confirmation",spec)
        self.assertEqual(censored["comparison"],"censored_lower_bound")
        self.assertTrue(study.verdict("confirmation",[censored,censored])["qualified_on_confirmation"])
        self.assertFalse(study.verdict("development",[censored,censored])["qualified_on_confirmation"])
        rows[-1]["status"]="INFEASIBLE"
        self.assertFalse(study.summary(rows,ready,cat,"confirmation",spec)["gate"])

    def test_clocks_and_strict_private_public_boundary(self):
        class Delayed:
            packets=0
            def send(self,body,deadline):
                self.request=study.json.loads(body)
            def receive(self,end):
                self.packets+=1
                if self.packets==1:
                    return {"kind":"candidate","plan":[0,1]}
                time.sleep(.025)
                return {"kind":"done","status":"PROPOSED","metrics":None,"healthy":True}
        service=object.__new__(study.Service)
        service.wire=Delayed()
        service.arm="choco"
        case,oracle=study.synthetic()
        began=study.clock()
        reply=service.trial(case,oracle,2_000_000_000,began)
        reply.row["returned_ns"]=study.clock()-began
        self.assertEqual(1,service.wire.packets)
        self.assertEqual(set(service.wire.request["case"]),study.FIELDS)
        self.assertEqual((reply.row["raw_score"],reply.row["score"]),(43,4))
        with TemporaryDirectory() as d:
            private=study.base.PrivateWitnesses(Path(d)/"private")
            service.settle(reply,private)
            self.assertGreaterEqual(reply.row["cleanup_ns"],20_000_000)
            study.validate_row(reply.row,case,oracle,private,2_000_000_000)
            with self.assertRaises(ValueError):
                study.public_row({**reply.row,"plan":[0,1]})
            with self.assertRaises(ValueError):
                study.validate_row({**reply.row,"score":3},case,oracle,private,2_000_000_000)

    def test_all_three_real_workers_and_isolated_private_replay_on_synthetic_only(self):
        case,oracle=study.synthetic()
        cat={f"synthetic-{i}":{"group":"synthetic-family","scale":100,"raw_scale":1000,"best_verified_units":4} for i in (1,2)}
        spec=study.read(study.PROTOCOL)
        orders=[study.order(cat,s,i==1) for i,s in enumerate(spec["seeds"])]
        def fake_load(key,cache):
            self.assertIn(key,cat)
            return {**case,"id":key},oracle
        with TemporaryDirectory() as d:
            root=Path(d)
            private=study.base.PrivateWitnesses(root/"private")
            out=root/"public"
            with patch.object(study,"setup_for",return_value=(spec,cat,orders)),patch.object(study.model,"load_case",fake_load):
                study.run(out,"development",root/"data",private)
                study.replay(out,root/"data",private,(out/"manifest.sha256").read_text().strip())
            for i in (1,2):
                result=study.read(out/f"run-{i}.json")
                self.assertEqual(len(result["rows"]),6)
                for row in result["rows"]:
                    self.assertTrue(study.base.timely(row))
                    self.assertEqual((row["raw_score"],row["score"]),(43,4))
                    self.assertNotIn("plan",row)
                    self.assertTrue((private.path/row["witness_sha256"]).is_file())


if __name__=="__main__":
    unittest.main()
