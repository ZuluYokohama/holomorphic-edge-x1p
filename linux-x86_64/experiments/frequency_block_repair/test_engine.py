"""Public ABI safety, a single-move ablation and the independent C differential audit."""
from itertools import product
from pathlib import Path
from random import Random
import subprocess
import tempfile
from time import monotonic_ns
import unittest

from . import engine
from experiments.frequency_repair.test_engine import score


def run(case, duration=80_000_000, **options):
    answers = []
    status = engine.solve(case,monotonic_ns()+duration,answers.append,**options)
    return status, answers, engine.last_metrics()


class BlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine.prepare()

    def test_joint_oracle_and_sanitizers(self):
        source = Path(__file__).with_name("test_joint.c")
        with tempfile.TemporaryDirectory() as directory:
            program = str(Path(directory)/"check-joints")
            subprocess.run(["cc","-std=c11","-O1","-g","-Wall","-Wextra","-Werror",
                            "-fsanitize=address,undefined","-fno-sanitize-recover=all",
                            "-fno-omit-frame-pointer","-no-pie",str(source),"-o",program],check=True)
            result = subprocess.run([program],capture_output=True,text=True,check=True)
            self.assertIn("43776 joint proposals",result.stdout)
            self.assertIn("4494 individually blocked",result.stdout)

    def test_individually_locked_exchange_and_joint_shift(self):
        huge = engine.MAX_COST
        cases = [
            (dict(domains=[[-65,-63],[-65,-63],[-65],[-63]],rules=[[0,1,"gt",0],[1,0,"ne",0]],
                  costs=[[0,2,17,0],[1,3,11,0],[0,1,5,4]],budget=0), [-63,-65,-65,-63]),
            (dict(domains=[[0,2],[0,2],[0]],rules=[[0,1,"eq",0]],costs=[[0,2,huge,0]]*5,budget=0), [2,2,0])
        ]
        for case, target in cases:
            with self.subTest(target=target):
                status, plans, old = run(case,enable_blocks=False)
                self.assertEqual((status,plans,old["block_checks"]),("UNKNOWN",[],0))
                baseline = engine.last_plan()
                self.assertGreater(score(case,baseline),case["budget"])
                status, plans, new = run(case)
                self.assertEqual((status,plans),("FEASIBLE",[target]))
                self.assertEqual(score(case,target),0)
                self.assertEqual(new["initial_cost_hi"]<<64 | new["initial_cost_lo"],score(case,baseline))
                self.assertEqual((new["block_moves"],new["moves"]),(1,1))
                self.assertLessEqual(new["arena_used_bytes"]+new["ffi_buffer_bytes"],new["workspace_limit_bytes"])

    def test_no_unsound_infeasibility_or_publications(self):
        rng=Random(913820)
        for _ in range(90):
            n=rng.randint(2,5)
            base=rng.choice((-(1<<31),-65,0,(1<<31)-5))
            domains=[rng.sample(range(base,base+5),rng.randint(1,4)) for _ in range(n)]
            rules=[[rng.randrange(n),rng.randrange(n),rng.choice(("eq","gt","ne")),rng.randint(-1,2)]
                   for _ in range(rng.randint(0,n))]
            costs=[[rng.randrange(n),rng.randrange(n),rng.choice((0,5,engine.MAX_COST)),rng.choice((0,3,7))]
                   for _ in range(2*n)]
            case=dict(domains=domains,rules=rules,costs=costs+costs[:1],budget=0)
            values=[v for p in product(*domains) if (v:=score(case,p)) is not None]
            case["budget"]=min(engine.MAX_COST,max(0,min(values,default=0)+rng.choice((-1,0,1))))
            status,plans,stats=run(case,duration=3_000_000)
            self.assertIn(status,("UNKNOWN","FEASIBLE","INFEASIBLE"))
            self.assertEqual(len(plans),int(status=="FEASIBLE"))
            if status=="INFEASIBLE":
                self.assertFalse(values and min(values)<=case["budget"])
            for plan in plans:
                self.assertIsNotNone(score(case,plan))
                self.assertLessEqual(score(case,plan),case["budget"])
            if (private:=engine.last_plan()) is not None:
                self.assertEqual(score(case,private),stats["best_cost_hi"]<<64 | stats["best_cost_lo"])

    def test_deadline_resource_and_schema(self):
        case=dict(domains=[[1,2],[1,2]],rules=[],costs=[[0,1,1,1]],budget=0)
        self.assertEqual(run(case,duration=-1)[:2],("UNKNOWN",[]))
        self.assertEqual(run(case,arena_limit_bytes=64)[:2],("RESOURCE_LIMIT",[]))
        self.assertEqual(run(case,enable_blocks=1)[:2],("INVALID",[]))
        status,plans,_=run(case,duration=3_000_000)
        self.assertEqual((status,plans),("UNKNOWN",[]))
        self.assertEqual(score(case,engine.last_plan()),1)
        bad={**case,"rules":[[0,1,"eq",0],[0,1,"ne",0]]}
        self.assertEqual(run(bad)[:2],("INFEASIBLE",[]))
        self.assertIsNone(engine.last_plan())


if __name__=="__main__":
    unittest.main()
