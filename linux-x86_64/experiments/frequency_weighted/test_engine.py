from decimal import Decimal
from itertools import product
import random
from time import monotonic_ns
import unittest

from experiments.frequency_cost259.benchmark import SourceOracle
from experiments.frequency_cost259.sources import Source
from . import engine


def integer_cost(case, assignment):
    if len(case["domains"])!=len(assignment) or any(x not in row for x,row in zip(assignment,case["domains"])):
        raise ValueError("Invalid domain assignment")
    for u,v,op,b in case["rules"]:
        gap = abs(assignment[u]-assignment[v])
        if not {"gt":gap>b,"eq":gap==b,"ne":gap!=b}[op]:
            raise ValueError("Violated hard rule")
    total = 0
    for u,v,co,adj in case["costs"]:
        gap = abs(assignment[u]-assignment[v])
        total += co if gap==0 else adj if gap==1 else 0
    return total


def actual(case,limit=2_000_000_000,**options):
    answers = []
    status = engine.solve(case,monotonic_ns()+limit,answers.append,**options)
    return status,answers


def differential():
    rng = random.Random(744219)
    budget_trials = assignments = proofs = witnessed = 0
    for _ in range(450):
        n = rng.randint(1,6)
        palette = rng.choice(([-2,-1,0,1,2],[-71,-70,-7,0,1,64,65,66],[0,1,2,63,64,65,127,128,129]))
        domains = [rng.sample(palette,rng.randint(1,min(4,len(palette)))) for _ in range(n)]
        pairs = [rng.choices(range(n),k=2) for _ in range(rng.randint(0,2*n))]
        rules = [[a,b,rng.choice(("eq","gt","ne")),rng.choice((-1,0,1,2,7,63,64,65))] for a,b in pairs]
        terms = [[*rng.choices(range(n),k=2),rng.randrange(16),rng.randrange(16)] for _ in range(rng.randrange(3*n+1))]
        case = {"domains":domains,"rules":rules,"costs":terms,"budget":0}
        costs = []
        for plan in product(*domains):
            assignments += 1
            try:
                costs.append(integer_cost(case,plan))
            except ValueError:
                pass
        minimum = min(costs,default=0)
        thresholds = {0,1,minimum,minimum+1,max(0,minimum-1),sum(max(r[2:]) for r in terms)}
        if costs:
            thresholds.add(rng.choice(costs))
        for threshold in sorted(thresholds):
            budget_trials += 1
            case["budget"] = threshold
            status,answers = actual(case)
            truth = bool(costs) and minimum<=threshold
            assert status==("FEASIBLE" if truth else "INFEASIBLE"), (case,minimum,status)
            assert len(answers)==int(truth)
            if answers:
                witnessed += 1
                assert integer_cost(case,answers[0])<=threshold
            else:
                proofs += 1
    return dict(cases=450,assignments=assignments,budgets=budget_trials,infeasible=proofs,feasible=witnessed)


class WeightedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine.prepare()

    def test_differential(self):
        counts = differential()
        self.assertGreater(counts["budgets"],1400)
        self.assertGreater(counts["assignments"],16000)

    def test_source_decimal_direction_and_threshold_equality(self):
        src = Source("synthetic",frozenset(range(4)),0,1,(0,0,0,0),Decimal(0),Decimal(10),
                     {1:("A",1,set(),None),2:("B",1,set(),None)},
                     {(1,2):(None,False,(Decimal("0.25"),Decimal("0.03"))),
                      (2,1):(None,False,(Decimal("0.10"),Decimal("0.01")))},{})
        oracle = SourceOracle(src)
        for x,y in product(range(4),repeat=2):
            case = dict(domains=[[x],[y]],rules=[],costs=[[0,1,35,4]],budget=0)
            exact = int(100*oracle.assess([x,y]))
            self.assertEqual(exact,integer_cost(case,[x,y]))
            for budget in sorted({0,exact,max(0,exact-1)}):
                case["budget"]=budget
                status,answers=actual(case)
                self.assertEqual(status,"FEASIBLE" if exact<=budget else "INFEASIBLE")
                for assignment in answers:
                    self.assertLessEqual(oracle.assess(assignment),Decimal(budget)/100)

    def test_duplicate_self_and_overflow(self):
        m = engine.MAX_COST
        case=dict(domains=[[0],[1]],rules=[],costs=[[0,1,0,m-9],[1,0,0,4],[0,0,5,133]],budget=m)
        self.assertEqual(actual(case),("FEASIBLE",[[0,1]]))
        case["costs"].append([0,1,0,1])
        self.assertEqual(actual(case),("INFEASIBLE",[]))
        case["costs"]=[[0,0,m,m],[1,1,m,m],[0,1,0,2]]
        self.assertEqual(actual(case),("INFEASIBLE",[]))

    def test_deadline_limits_and_schema(self):
        case=dict(domains=[list(range(70)),list(range(70))],rules=[[0,1,"gt",0]],costs=[[0,1,0,1]],budget=0)
        self.assertEqual(actual(case,limit=-1),("UNKNOWN",[]))
        self.assertEqual(actual(case,arena_limit_bytes=63),("RESOURCE_LIMIT",[]))
        self.assertEqual(actual({**case,"id":"unexpected"}),("INVALID",[]))
        self.assertEqual(actual({**case,"budget":engine.MAX_COST+1}),("INVALID",[]))
        self.assertEqual(actual({**case,"costs":[[0,1,-1,0]]}),("INVALID",[]))
        status,ans=actual(case)
        self.assertEqual(status,"FEASIBLE")
        self.assertEqual(integer_cost(case,ans[0]),0)
        stats=engine.last_metrics()
        self.assertLessEqual(stats["arena_used_bytes"]+stats["ffi_buffer_bytes"],stats["workspace_limit_bytes"])


if __name__=="__main__":
    unittest.main()
