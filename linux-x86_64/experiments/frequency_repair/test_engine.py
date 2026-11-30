from itertools import product
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns
import unittest

from . import engine


def score(case, plan):
    if len(plan) != len(case["domains"]) or any(x not in d for x, d in zip(plan, case["domains"])):
        return None
    for u, v, relation, gap in case["rules"]:
        d = abs(plan[u] - plan[v])
        if not {"eq": d == gap, "ne": d != gap, "gt": d > gap}[relation]:
            return None
    return sum(w0 if plan[u] == plan[v] else w1 if abs(plan[u]-plan[v]) == 1 else 0
               for u,v,w0,w1 in case["costs"])


def solve(case, ns=1_000_000_000, **options):
    plans = []
    status = engine.solve(case, monotonic_ns()+ns, plans.append, **options)
    return status, plans


class RepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine.prepare()

    def test_exhaustive_unary_costs_and_hard_counters_under_sanitizers(self):
        with TemporaryDirectory() as tmp:
            exe = Path(tmp)/"deltas"
            src = Path(__file__).with_name("test_deltas.c")
            subprocess.run(["cc","-O1","-std=c11","-Wall","-Wextra","-Werror","-g","-fno-omit-frame-pointer",
                            "-fsanitize=address,undefined","-fno-sanitize-recover=all","-no-pie",str(src),"-o",str(exe)],check=True)
            result = subprocess.run([str(exe)],check=True,capture_output=True,text=True)
            self.assertIn("independently checked transitions",result.stdout)

    def test_tabu_walk_crosses_an_uphill_step_to_verified_target(self):
        edges=[(1,0,4),(2,0,6),(2,1,4),(3,0,6),(3,1,1),(3,2,7),
               (4,1,4),(4,3,2),(5,0,8),(5,1,7),(5,2,4)]
        case=dict(domains=[[0,2]]*6,rules=[],costs=[[u,v,w,0] for u,v,w in edges],budget=14)
        status,plans=solve(case)
        self.assertEqual(status,"FEASIBLE")
        self.assertEqual(score(case,plans[0]),14)
        stats=engine.last_metrics()
        self.assertEqual((stats["initial_cost_lo"],stats["best_cost_lo"]),(53,14))
        self.assertGreater(stats["uphill_moves"],0)
        self.assertLessEqual(stats["arena_used_bytes"]+stats["ffi_buffer_bytes"],stats["workspace_limit_bytes"])

    def test_only_proved_contradictions_can_be_infeasible(self):
        case=dict(domains=[[0,2],[0,2],[0]],rules=[[0,1,"eq",0]],costs=[[0,2,7,0]],budget=0)
        # Equality locks both radios against all single moves despite a valid joint change.
        self.assertEqual(score(case,[2,2,0]),0)
        self.assertEqual(solve(case),("UNKNOWN",[]))
        self.assertEqual(score(case,engine.last_plan()),7)
        case["rules"].append([0,1,"gt",0])
        self.assertEqual(solve(case),("INFEASIBLE",[]))
        self.assertIsNone(engine.last_plan())
        case=dict(domains=[[1,2]],rules=[],costs=[[0,0,engine.MAX_COST,0],[0,0,1,0]],budget=engine.MAX_COST)
        self.assertEqual(solve(case),("INFEASIBLE",[]))

    def test_differential_soundness_exact_costs_and_wide_signed_labels(self):
        rng=Random(19465)
        for _ in range(150):
            n=rng.randint(1,5)
            base=rng.choice([-(1<<31),-65,0,(1<<31)-5])
            domains=[rng.sample(range(base,base+5),rng.randrange(1,4)) for _ in range(n)]
            rules=[[rng.randrange(n),rng.randrange(n),rng.choice(["eq","gt","ne"]),rng.randrange(-1,3)]
                   for _ in range(rng.randrange(4))]
            weights=[0,1,9,engine.MAX_COST-1,engine.MAX_COST]
            costs=[[rng.randrange(n),rng.randrange(n),rng.choice(weights),rng.choice(weights)] for _ in range(2*n)]
            c=dict(domains=domains,rules=rules,costs=costs,budget=rng.choice(weights))
            exact=[v for p in product(*domains) if (v:=score(c,p)) is not None]
            st,plans=solve(c,5_000_000)
            self.assertIn(st,("FEASIBLE","INFEASIBLE","UNKNOWN"))
            if st=="INFEASIBLE":
                self.assertFalse(any(v<=c["budget"] for v in exact))
            if st=="FEASIBLE":
                self.assertEqual(len(plans),1)
                self.assertIsNotNone(score(c,plans[0]))
                self.assertLessEqual(score(c,plans[0]),c["budget"])
            else:
                self.assertEqual(plans,[])

    def test_ffi_limits_deadline_validation_and_empty_case(self):
        c=dict(domains=[[0,1]]*8,rules=[],costs=[[0,1,1,3]]*20,budget=0)
        self.assertEqual(solve(c,arena_limit_bytes=40),("RESOURCE_LIMIT",[]))
        self.assertEqual(solve(c,arena_limit_bytes=850),("RESOURCE_LIMIT",[]))
        self.assertEqual(solve(c,-10),("UNKNOWN",[]))
        self.assertEqual(solve({**c,"costs":[[0,1,-1,0]]}),("INVALID",[]))
        self.assertEqual(solve(dict(domains=[],rules=[],costs=[],budget=0)),("FEASIBLE",[[]]))
        self.assertEqual(solve(dict(domains=[[]],rules=[],costs=[],budget=0)),("INFEASIBLE",[]))
