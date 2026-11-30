import ctypes as ct
from itertools import product
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns
import unittest
from unittest.mock import patch

from . import engine


def call(case,mode,**options):
    plans=[]
    status=engine.solve(case,monotonic_ns()+500_000_000,plans.append,mode=mode,**options)
    return status,plans,engine.last_metrics()


def cost(case,plan):
    if any(v not in ds for v,ds in zip(plan,case['domains'])):
        return None
    if any(plan[u]==x and plan[v]==y for u,x,v,y in case['forbidden']):
        return None
    return sum(a!=b for a,b in zip(case['prior'],plan))


class SparseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine.prepare()

    def test_modes_against_exhaustive_full_cost_and_all_caps(self):
        rng=Random(152390)
        queries=assignments=0
        for _ in range(360):
            n=rng.randrange(1,6)
            ds=[rng.sample([-20,-3,0,2,19],rng.randrange(4)) for i in range(n)]
            rows=[[rng.randrange(n),rng.choice([-20,-3,0,2,19]),rng.randrange(n),rng.choice([-20,-3,0,2,19])]
                  for j in range(rng.randrange(20))]
            if rows:
                u,x,v,y=rows[-1]; rows.extend([rows[-1],[v,y,u,x]])
            case=dict(stations=list(range(n)),domains=ds,forbidden=rows,
                      prior=[rng.choice([-3,11,2]) for i in ds],max_retunes=n)
            exact=[]
            for p in product(*ds):
                assignments+=1
                c=cost(case,p)
                if c is not None: exact.append(c)
            for cap in range(-1,n+2):
                case['max_retunes']=cap
                obs=[]
                for mode in engine.MODES:
                    st,plans,metrics=call(case,mode)
                    sat=bool(exact) and min(exact)<=cap
                    self.assertEqual(st,'FEASIBLE' if sat else 'INFEASIBLE')
                    if sat: self.assertLessEqual(cost(case,plans[0]),cap)
                    obs.append((st,plans,metrics['decisions'],metrics['arc_revisions']))
                    queries+=1
                self.assertEqual(*obs)
        print(f"{queries} Python ABI budget queries; {assignments} assignments")

    def test_equal_distances_different_compatibility_and_retune_floor(self):
        c=dict(stations=[0,1,2],domains=[[1,2],[3,4],[-2,10]],prior=[1,3,99],
               forbidden=[[0,1,1,3],[1,3,0,1],[1,3,1,4]],max_retunes=1)
        # (1,3) and (2,4) both have gap 2, with different truth values.
        for mode in engine.MODES:
            st,p,m=call(c,mode)
            self.assertEqual(st,'INFEASIBLE')
            self.assertGreaterEqual(m['forced_keeps'],2)
            st,p,m=call({**c,'max_retunes':2},mode)
            self.assertEqual(st,'FEASIBLE')
            self.assertLessEqual(cost(c,p[0]),2)
        # The prior is removed by a genuine diagonal self tuple.
        c['forbidden']=[[0,1,0,1]]
        self.assertEqual(call(c,'intersection')[0],'INFEASIBLE')
        self.assertGreater(engine.last_metrics()['floor_failures'],0)

    def test_high_row_width_holes_and_64th_label(self):
        labels=list(range(-180,-116))
        forbid=[[0,-180,1,x] for x in labels[:-1]]
        c=dict(stations=[0,1],domains=[labels,labels[::-1]],prior=[-180,-117],forbidden=forbid,max_retunes=0)
        for mode in engine.MODES:
            st,p,m=call(c,mode)
            self.assertEqual((st,p),('FEASIBLE',[[-180,-117]]))
            self.assertEqual(m['max_row_forbidden'],63)
        allbad=forbid+[[0,-180,1,-117]]
        self.assertEqual(call({**c,'forbidden':allbad},'intersection')[0],'INFEASIBLE')
        self.assertEqual(engine.last_metrics()['max_row_forbidden'],64)

    def test_deadlines_resource_empty_redaction_validation(self):
        q=dict(id='private-network',stations=[57213],domains=[[0,1]],prior=[0],max_retunes=0,forbidden=[])
        c=engine.solver_input(q)
        self.assertEqual(set(c),engine.FIELDS)
        self.assertEqual(c['stations'],[0])
        self.assertEqual(call(q,'intersection')[0],'INVALID')
        for invalid in ({'stations':[True]},{'domains':[[0,0]]},{'domains':[[2**31]]},
                        {'forbidden':[[5,1,0,0]]},{'max_retunes':False},{'prior':[None]}):
            self.assertEqual(call({**c,**invalid},'support')[0],'INVALID')
        self.assertEqual(call({**c,'domains':[[]]},'intersection')[0],'INFEASIBLE')
        empty=dict(stations=[],domains=[],prior=[],forbidden=[],max_retunes=0)
        self.assertEqual(call(empty,'support')[:2],('FEASIBLE',[[]]))
        self.assertEqual(call({**empty,'max_retunes':-1},'intersection')[0],'INFEASIBLE')
        self.assertEqual(call({**c,'domains':[list(range(65))]},'support')[0],'RESOURCE_LIMIT')
        for limit in (4,32,128):
            self.assertEqual(call(c,'intersection',arena_limit_bytes=limit)[0],'RESOURCE_LIMIT')
            m=engine.last_metrics()
            self.assertLessEqual(m['arena_used_bytes']+m['ffi_buffer_bytes'],limit)
        self.assertEqual(engine.solve(c,0,self.fail),'UNKNOWN')

    def test_cpu_dispatch_and_identical_packed_buffers_on_every_available_variant(self):
        with patch.object(engine,"popcnt_available",return_value=False):
            self.assertEqual(engine.build_flags("auto"),engine.FLAGS)
            with self.assertRaises(ValueError):
                engine.prepare("popcnt")
        cpus=("generic","auto")
        paths={cpu:engine.prepare(cpu) for cpu in cpus}
        if engine.popcnt_available():
            self.assertNotEqual(paths["auto"],paths["generic"])
            self.assertIn("-mpopcnt",engine.build_flags("auto"))
        captured=[]
        class Capture:
            def __init__(self,real): self.real=real
            def sparse_frequency_solve(self,*args):
                captured.append(ct.string_at(args[5],args[6]*ct.sizeof(engine.Forbidden)))
                return self.real.sparse_frequency_solve(*args)
        rng=Random(918037)
        labels=[-(2**31),-3,0,5,2**31-1]
        for _ in range(60):
            n=4; domains=[rng.sample(labels,3) for i in range(n)]
            c=dict(stations=list(range(n)),domains=domains,prior=[rng.choice(labels) for i in domains],
                   forbidden=[[rng.randrange(n),rng.choice(labels),rng.randrange(n),rng.choice(labels)] for _ in range(20)],
                   max_retunes=rng.randrange(-1,5))
            expected=None
            captured.clear()
            for cpu in cpus:
                flags=engine.build_flags(cpu)
                with patch.dict(engine._libraries,{flags:Capture(engine._libraries[flags])}):
                    for binding in ("legacy","bulk"):
                        obs=call(c,"intersection",cpu=cpu,binding=binding)
                        if expected is None: expected=obs
                        self.assertEqual(obs,expected)
            self.assertEqual(len(captured),4)
            self.assertTrue(all(x==captured[0] for x in captured))
        invalid=[True,-(2**31)-1,2**31,1.5]
        for value in invalid:
            for cpu in cpus:
                for binding in ("legacy","bulk"):
                    result=call({**c,"forbidden":[[0,value,1,0]]},"support",cpu=cpu,binding=binding)
                    self.assertEqual(result[0],"INVALID")

    def test_asan_ubsan_all_3_by_3_tables_and_full_c_abi(self):
        with TemporaryDirectory() as temp:
            out=Path(temp)/'audit'
            subprocess.run(['cc','-std=c11','-O1','-g','-Wall','-Wextra','-Werror','-no-pie',
                            '-fno-omit-frame-pointer','-fsanitize=address,undefined','-fno-sanitize-recover=all',
                            str(Path(__file__).with_name('test_native.c')),'-o',str(out)],check=True)
            result=subprocess.run([str(out)],capture_output=True,text=True,check=True)
            print(result.stdout.strip())


if __name__=='__main__': unittest.main()
