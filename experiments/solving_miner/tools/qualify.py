"""Independent enumeration, forced-r4 checks, and matched development/holdout trials."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mission_lab_bridge.runtime import Budget, atomic_json, atomic_npz, solve_verified


def numeric_record(record,path):
    """Keep assignments in typed NPZ; JSON receipts retain their hashes."""
    import numpy as np
    value=dict(record);model=value.pop('model','')
    if not isinstance(model,str) or set(model)-{'0','1'}:raise ValueError('invalid witness trace')
    cost=int(value.get('cost','0'))
    if not 0<=cost<1<<128:raise ValueError('invalid trace cost')
    atomic_npz(path,model=np.array([1 if bit=='1' else -1 for bit in model],dtype=np.int8),
               cost_u64=np.array([cost&((1<<64)-1),cost>>64],dtype=np.uint64),
               timing_ns=np.array([value.get('elapsed_ns',0),value.get('pcg_ns',0)],dtype=np.uint64))
    value['trace_npz_sha256']=hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return value


def load_numeric_record(path):
    import numpy as np
    value=json.loads(Path(path).read_text());trace=Path(path).with_suffix('.npz')
    if hashlib.sha256(trace.read_bytes()).hexdigest()!=value['trace_npz_sha256']:raise ValueError('cached numeric trace corrupted')
    with np.load(trace,allow_pickle=False) as arrays:
        model=arrays['model'];cost=arrays['cost_u64'];timing=arrays['timing_ns']
        if model.dtype!=np.int8 or model.ndim!=1 or not np.all((model==1)|(model==-1)):
            raise ValueError('invalid cached model encoding')
        if cost.dtype!=np.uint64 or cost.shape!=(2,) or int(cost[0])+(int(cost[1])<<64)!=int(value['cost']):
            raise ValueError('cached cost parity failed')
        if timing.dtype!=np.uint64 or timing.tolist()!=[value['elapsed_ns'],value['pcg_ns']]:
            raise ValueError('cached timing parity failed')
    return value

FEATURES = {"blocker":2,"core":4,"minimize":8,"one_flip":16,"strata":32,"two_flip":64,"probe":128,"guidance":256}


def write_wcnf(path, n, rows):
    lines = [f"p wcnf {n} {len(rows)}"]
    lines += [("h" if w == 0 else str(w)) + " " + " ".join(map(str, lits)) + " 0" for w,lits in rows]
    Path(path).write_text("\n".join(lines)+"\n")


def exact_oracle(n, rows):
    masks = [(w, sum(1 << (v-1) for v in set(ls) if v>0),
              sum(1 << (-v-1) for v in set(ls) if v<0)) for w,ls in rows]
    best = None
    for assignment in range(1 << n):
        cost=0
        for w,pos,neg in masks:
            if not ((assignment & pos) | (~assignment & neg)):
                if w == 0:
                    break
                cost += w
        else:
            if best is None or cost < best:
                best=cost
    return best


def oracle_suite(out):
    configs={"default":0,"custom_baseline":1,"r4_full":511}
    configs.update({"only_"+k:1|v for k,v in FEATURES.items()})
    configs.update({"without_"+k:511 & ~v for k,v in FEATURES.items()})
    rows_by_name=[]
    for seed in range(58):
        rng=random.Random(seed); n=1+seed%10 if seed<48 else seed-37
        rows=[]
        for c in range(4*n+2):
            vs=rng.sample(range(1,n+1),min(n,1+c%3))
            rows.append((0 if c%4==0 else rng.randrange(1,10000), [v if rng.getrandbits(1) else -v for v in vs]))
        rows_by_name.append((f"random_{seed}",n,rows))
    rows_by_name += [("wide_cost",2,[(2**64-1,[1]),(2**64-1,[-1]),(17,[2]),(18,[-2])]),
                     ("unsat",2,[(0,[1]),(0,[-1])]),
                     ("duplicates_tautology",3,[(0,[1,1,-2]),(0,[2,-2]),(8,[-1]),(4,[3,3])]),
                     ("twenty_variables",20,[(0,[1]),(0,[-2])]+[(v,[v]) for v in range(3,21)])]
    totals={k:{"passed":0,"failed":0} for k in configs}
    failures=[]
    scratch=Path('/dev/shm/hx1p_arena');scratch.mkdir(mode=0o700,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as temp:
        path=Path(temp)/'oracle.wcnf'
        for name,n,rows in rows_by_name:
            expected=exact_oracle(n,rows)
            write_wcnf(path,n,rows)
            for config,flags in configs.items():
                try:
                    r=solve_verified(path,flags=flags,wall_ns=2_000_000_000,propagation_fuel=5_000_000,conflict_fuel=500000,
                                     guide=bool(flags&256))
                    good=(r['status']=='unsat_reported') if expected is None else (r['status']=='optimum_reported' and int(r['cost'])==expected and r['independent_witness'])
                    if not good: failures.append({'case':name,'config':config,'expected':expected,
                        'actual':numeric_record(r,out/f'failed-{name}-{config}.npz')})
                except Exception as e:
                    good=False;failures.append({'case':name,'config':config,'error':str(e)})
                totals[config]['passed' if good else 'failed']+=1
    report={'schema':'hx1p.oracle.v1','formulas':len(rows_by_name),'max_variables':20,'configurations':totals,'failures':failures}
    atomic_json(out/'oracle.json',report)
    return report


def planted(seed,n=80):
    rng=random.Random(seed);assignment={v:bool(rng.getrandbits(1)) for v in range(1,n+1)}
    rows=[]
    for _ in range(4*n):
        vs=rng.sample(range(1,n+1),3)
        ls=[v if rng.getrandbits(1) else -v for v in vs]
        if not any((l>0)==assignment[abs(l)] for l in ls): ls[0]=-ls[0]
        rows.append((0,ls))
    for v in range(1,n+1):
        rows.extend([(rng.randrange(1,1000),[v]),(rng.randrange(1,1000),[-v])])
    return n,rows


def ablations(out):
    configs={'r4_full':(511,False),'r4_guided':(511,True)}
    configs.update({'without_'+k:(511&~v,False) for k,v in FEATURES.items() if k!='guidance'})
    records=[];scratch=Path('/dev/shm/hx1p_arena')
    trials=out/'trials';trials.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as temp:
        for stage,seeds in [('development',[101,103,107]),('holdout',[1009,1013,1019])]:
            for i,seed in enumerate(seeds):
                path=Path(temp)/'trial.wcnf';n,rows=planted(seed);write_wcnf(path,n,rows)
                for name,(flags,guided) in configs.items():
                    order=[('baseline',511,False),('candidate',flags,guided)]
                    if (i+(stage=='holdout'))%2:order.reverse()
                    for arm,f,g in order:
                        receipt=trials/f'{stage}-{seed}-{name}-{arm}.json'
                        if receipt.exists():
                            record=load_numeric_record(receipt)
                        else:
                            result=solve_verified(path,flags=f,seed=seed,propagation_fuel=20000,conflict_fuel=2000,
                                                  wall_ns=500_000_000,guide=g)
                            record=numeric_record({'stage':stage,'seed':seed,'configuration':name,'arm':arm,
                                    'instance_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),**result}
                                    ,receipt.with_suffix('.npz'))
                            atomic_json(receipt,record)
                        records.append(record)
                        atomic_json(out/'ablations.json',{'schema':'hx1p.ablations.v1','evidence':'SYNTHETIC_LOCAL_ONLY','records':records})
    summary=[]
    for stage in ('development','holdout'):
        for name in configs:
            bs=[r for r in records if r['stage']==stage and r['configuration']==name and r['arm']=='baseline']
            cs=[r for r in records if r['stage']==stage and r['configuration']==name and r['arm']=='candidate']
            row={'stage':stage,'configuration':name,'pairs':len(cs),
                 'baseline_cost_sum':sum(int(r['cost']) for r in bs if r['verified']),
                 'candidate_cost_sum':sum(int(r['cost']) for r in cs if r['verified']),
                 'baseline_optima_reported':sum(r['status']=='optimum_reported' for r in bs),
                 'candidate_optima_reported':sum(r['status']=='optimum_reported' for r in cs),
                 'baseline_ns':sum(r['elapsed_ns'] for r in bs),'candidate_ns':sum(r['elapsed_ns'] for r in cs),
                 'candidate_pcg_ns':sum(r['pcg_ns'] for r in cs)}
            row['pair_nonregression']=all(c['independent_witness'] and b['independent_witness'] and int(c['cost'])<=int(b['cost']) and
                not (b['status']=='optimum_reported' and c['status']!='optimum_reported') for b,c in zip(bs,cs))
            row['pareto_superior']=name!='r4_full' and row['pair_nonregression'] and row['candidate_cost_sum']<=row['baseline_cost_sum'] and row['candidate_optima_reported']>=row['baseline_optima_reported'] and row['candidate_ns']<row['baseline_ns']
            summary.append(row)
    atomic_json(out/'ablation_summary.json',{'rows':summary,'venue_income_evidence':False})
    return summary


def isa_audit(out):
    report=[]
    import re
    for binary in sorted((ROOT/'build/portable').iterdir()):
        if binary.suffix or not binary.is_file():continue
        dis=subprocess.check_output(['objdump','-d',str(binary)],text=True)
        bad=bool(re.search(r'%zmm|%k[0-7]\b',dis))
        function='';leaks=[]
        for line in dis.splitlines():
            label=re.match(r'^[0-9a-f]+ <([^>]+)>:',line)
            if label:function=label[1]
            # objdump wraps long instruction bytes onto continuation lines; those are not opcodes.
            if len(line.split('\t'))>=3 and re.match(r'^\s*[0-9a-f]+:\s+(c4|c5|62)\s',line) and 'avx2_residual_row' not in function:
                leaks.append({'function':function,'instruction':line.strip()})
        report.append({'binary':binary.name,'sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'avx512_found':bad,'baseline_vex_evex_leaks':leaks})
        if bad or leaks:raise RuntimeError('ISA isolation failed')
    atomic_json(out/'isa.json',report)


def campaign_identity():
    identity=hashlib.sha256()
    for path in sorted([*ROOT.glob('src/*.c'),*ROOT.glob('include/*.h'),*ROOT.glob('mission_lab_bridge/*.py'),ROOT/'Makefile',Path(__file__)]):identity.update(path.read_bytes())
    identity.update(subprocess.check_output(['gcc','--version']))
    identity.update((ROOT/'build/portable/solver_runner').read_bytes())
    return identity.hexdigest()


def safe_epoch(value):
    if value!='initial' and (not isinstance(value,str) or re.fullmatch('[0-9a-f]{64}',value) is None):
        raise ValueError('invalid cached source epoch')
    return value


def main():
    campaign=campaign_identity()
    out=ROOT/'results/qualification'
    if out.exists():
        old=safe_epoch(json.loads((out/'identity.json').read_text())['sha256']) if (out/'identity.json').exists() else 'initial'
        if old!=campaign:
            archive=ROOT/'results/history';archive.mkdir(exist_ok=True)
            out.rename(archive/f'{old}-{time.time_ns()}')
    out.mkdir(parents=True,exist_ok=True)
    if (out/'manifest.json').exists():
        from mission_lab_bridge.admission import verify_files
        verify_files(out,json.loads((out/'manifest.json').read_text())['files'])
    atomic_json(out/'identity.json',{'sha256':campaign})
    budget=Budget();budget.reserve(600)
    try:
        oracle=json.loads((out/'oracle.json').read_text()) if (out/'oracle.json').exists() else oracle_suite(out)
        if oracle['failures']:raise RuntimeError('oracle falsified candidate; no promotion')
        ablations(out);isa_audit(out)
        files={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*')
               if p.is_file() and p.suffix in ('.json','.npz') and p!=out/'manifest.json'}
        atomic_json(out/'manifest.json',{'files':files,'sha256':hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()})
    finally:
        budget.settle();budget.close()


if __name__=='__main__':main()
