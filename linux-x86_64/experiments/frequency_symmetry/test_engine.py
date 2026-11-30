from collections import defaultdict
from itertools import product
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns
import unittest

from experiments.frequency_repair.test_engine import score
from . import engine


def run(case, ns=15_000_000, **kwargs):
    publications = []
    status = engine.solve(case, monotonic_ns()+ns, publications.append, **kwargs)
    return status, publications, engine.last_order_links()


def classes(links):
    result, rep = defaultdict(list), {}
    for u,v in links:
        root = rep.get(u,u)
        rep[v] = root
        if not result[root]:
            result[root].append(u)
        result[root].append(v)
    return list(result.values())


def verify_orbits(test,case,links):
    groups=classes(links)
    representatives=set()
    all_costs=set()
    canonical_costs=set()
    checked=0
    for plan in product(*case['domains']):
        raw=score(case,plan)
        ordered=list(plan)
        for group in groups:
            for i,x in zip(group, sorted(plan[u] for u in group)):
                ordered[i]=x
        test.assertEqual(score(case,ordered),raw)
        if raw is not None:
            all_costs.add(raw)
            representatives.add(tuple(ordered))
            if all(plan[u]<=plan[v] for u,v in links):
                canonical_costs.add(raw)
        checked+=1
    test.assertEqual(canonical_costs,all_costs)
    return checked,len(representatives)


class SymmetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine.prepare()

    def test_exact_full_classes_duplicates_self_and_distinct_roles(self):
        cap=engine.MAX_COST
        ds=[[-65,-1,3],[3,-65,-1],[-1,3,-65],[10],[2]]
        # The same external pair cost is partitioned in three different ways, above uint64.
        costs=[[u,3,cap,3] for u in range(3) for _ in range(2)]
        costs += [[0,3,8,9],[3,1,5,9],[3,1,3,0],[2,3,8,9],[2,2,51,14]]
        rules=[[u,4,"gt",0] for u in range(3)] + [[4,1,"gt",0]]
        c=dict(domains=ds,rules=rules,costs=costs,budget=cap)
        status,plans,links=run(c)
        self.assertEqual(status,"FEASIBLE")
        self.assertEqual(links,[(0,1),(1,2)])
        self.assertEqual(engine.last_metrics()['interchangeable_pairs'],3)
        verify_orbits(self,c,links)
        other={**c,'costs':costs+[[0,3,1,0]]}
        self.assertEqual(run(other)[2],[(1,2)])
        other={**c,'domains':[[-65,-1],*ds[1:]]}
        self.assertEqual(run(other)[2],[(1,2)])
        other={**c,'rules':rules+[[0,4,"ne",1]]}
        self.assertEqual(run(other)[2],[(1,2)])
        self.assertTrue(all(0<=score(c,p)<=cap for p in plans))

    def test_equality_and_strict_distance_on_a_mutual_edge(self):
        for op,gap in [('eq',0),('ne',0),('gt',0),('ne',1),('eq',1)]:
            c=dict(domains=[[1,0,-1],[-1,1,0]],rules=[[1,0,op,gap]],costs=[[0,1,8,3]],budget=10)
            st,plans,links=run(c)
            self.assertEqual((st,links),('FEASIBLE',[(0,1)]))
            self.assertLessEqual(*plans[0])
            if op=='eq' and gap==0:
                self.assertEqual(*plans[0])
            verify_orbits(self,c,links)
        # A self rule with a false constant truth value invalidates every assignment.
        c['rules'] += [[1,1,'gt',0]]
        self.assertEqual(run(c)[:2],('INFEASIBLE',[]))

    def test_every_orbit_cost_and_threshold_on_random_planted_symmetries(self):
        rng=Random(690410)
        checked=representatives=discovered=0
        for _ in range(220):
            groups=[0,0,1]+[rng.randrange(2) for _ in range(rng.randrange(3))]
            labels=[rng.sample([-70,-3,-2,0,1,3,69],rng.randint(1,3)) for _ in range(2)]
            ds=[rng.sample(labels[g],len(labels[g])) for g in groups]
            templates={(a,b):(rng.choice([None,None,('eq',0),('ne',0),('gt',0),('ne',1)]),
                               rng.randrange(9),rng.randrange(9)) for a in range(2) for b in range(a,2)}
            rules=[]; costs=[]
            for v in range(len(ds)):
                if rng.randrange(3)==0: costs.append([v,v,rng.randrange(4),rng.randrange(3)])
                for u in range(v):
                    op,w0,w1=templates[tuple(sorted([groups[u],groups[v]]))]
                    if op:
                        rules.extend([[v,u,*op]]*rng.randint(1,2))
                    costs.extend([[v,u,w0//2,w1],[u,v,w0-w0//2,0]])
            c=dict(domains=ds,rules=rules,costs=costs,budget=rng.randrange(20))
            st,plans,links=run(c,2_500_000)
            self.assertTrue(links)
            a,b=verify_orbits(self,c,links)
            checked+=a; representatives+=b; discovered+=len(links)
            best=min((x for p in product(*ds) if (x:=score(c,p)) is not None),default=float('inf'))
            if st=='FEASIBLE':
                self.assertEqual(len(plans),1)
                self.assertLessEqual(score(c,plans[0]),c['budget'])
                self.assertTrue(all(plans[0][u]<=plans[0][v] for u,v in links))
            if st=='INFEASIBLE': self.assertGreater(best,c['budget'])
        print(f"{checked} assignments, {representatives} canonical feasible representatives, {discovered} chain links")

    def test_bounded_staging_memory_and_private_relation_validation(self):
        c=dict(domains=[[1,2]]*8,rules=[],costs=[[0,1,8,7]]*150,budget=50)
        self.assertEqual(run(c,arena_limit_bytes=5000)[:2],('RESOURCE_LIMIT',[]))
        self.assertLessEqual(engine.last_metrics()['arena_used_bytes']+engine.last_metrics()['ffi_buffer_bytes'],5000)
        self.assertEqual(run({**c,'rules':[[0,1,'le',0]]})[:2],('INVALID',[]))
        self.assertEqual(run(c,-1)[:2],('UNKNOWN',[]))

    def test_engineering_caller_and_post_return_incumbent_audit(self):
        from tempfile import TemporaryDirectory
        from . import diagnostic as d
        case,oracle=d.study.synthetic()
        wire=d.study.canonical(d.study.model.solver_input(case))
        ref={'payload_sha256':d.study.digest(wire),'payload_bytes':len(wire)}
        with TemporaryDirectory() as tmp:
            private=d.study.base.PrivateWitnesses(Path(tmp)/'private')
            for arm in d.ARMS:
                service=d.Service(arm)
                try:
                    result=d.record(case,oracle,service,private,ref)
                    trial=result['trial']; stats=trial['native_metrics']
                    self.assertEqual(trial['score'],4)
                    self.assertEqual(stats['order_arcs'],int(arm=='order_on'))
                    self.assertEqual(result['after_return']['incumbent']['filtered_units'],4)
                    self.assertTrue(d.study.base.timely(trial))
                finally:
                    service.close()

    def test_asan_ubsan_signed_order_propagation_delta_and_moves(self):
        with TemporaryDirectory() as d:
            exe=Path(d)/'test'
            subprocess.run(['cc','-std=c11','-O1','-g','-Wall','-Wextra','-Werror','-no-pie',
                            '-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer',
                            str(Path(__file__).with_name('test_native.c')),'-o',str(exe)],check=True)
            result=subprocess.run([str(exe)],capture_output=True,text=True,check=True)
            print(result.stdout.strip())


if __name__=='__main__': unittest.main()
