"""Explicit bounded sm_61 contract diagnostic. Never promotes a production GPU policy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mission_lab_bridge.runtime import Budget,ProcessFailure,atomic_json,atomic_npz,bounded_process,canonical,control_state,guarded_argv,process_identity,ram_scratch,solve_verified
from mission_lab_bridge.build_identity import require_binary,inputs_digest
from mission_lab_bridge.admission import require_checks,require_oracle
from tools.qualify import planted,write_wcnf


def plan():
    rows=[(2,0,0,False,False)]+[(n,0,0,False,False) for n in range(1,257)]
    for kind in range(1,8):
        for at in range(1,(3 if kind in (1,3) else 2 if kind==2 else 1)+1):rows.append((3,kind,at,False,False))
    return rows+[(3,0,0,True,False),(3,0,0,False,True)]


def profile_cpu():
    rows=[]
    with tempfile.TemporaryDirectory(dir=ram_scratch(1024*1024)) as temp:
        path=Path(temp)/'profile.wcnf'
        for seed in (101,103,107):
            n,clauses=planted(seed);write_wcnf(path,n,clauses);started=time.perf_counter_ns()
            value=solve_verified(path,flags=511,seed=seed,propagation_fuel=20000,conflict_fuel=2000,wall_ns=500_000_000)
            total=time.perf_counter_ns()-started
            rows.append({'seed':seed,'solver_ns':value['elapsed_ns'],'total_with_external_verification_ns':total,
                         'cpu_affinity_mask':value.get('cpu_affinity_mask'),'affinity_observed':value.get('affinity_observed',False),
                         'solver_share':value['elapsed_ns']/total,'independent_witness':value['independent_witness'],
                         'binary_sha256':value['binary_sha256']})
    return {'evidence':'SYNTHETIC_DIAGNOSTIC_ONLY','rows':rows,'inputs_sha256':inputs_digest(),
            'gpu_hardware_diagnostic_eligible':all(r['independent_witness'] and r['solver_share']>.15 for r in rows),
            'production_gpu_admitted':False}


def verify_device_witness(row,temp):
    n=row['n'];model=row['model'];cost=row['cost']
    if type(n) is not int or not 1<=n<=256 or not isinstance(model,str) or len(model)!=n or set(model)-{'0','1'} or type(cost) is not int or not 0<=cost<=15:
        raise ValueError('invalid device witness envelope')
    case=Path(temp)/'device.wcnf';witness=Path(temp)/'device.log'
    case.write_text(f'p wcnf {n} 5\nh 1 {n} 0\n7 -1 0\n2 1 0\n5 -{n} 0\n1 {n} 0\n')
    witness.write_text(f'o {cost}\ns SATISFIABLE\nv {model}\n')
    verifier,_=require_binary('hhx_wcnf_verify')
    bounded_process([verifier,case,witness],3)
    return True


def stop_owned(p):
    if p.poll() is None:
        try:os.killpg(p.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        try:p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            p.wait(timeout=3)


def stream_worker(binary,folder,deadline,cancel=False):
    env={**os.environ,'CUDA_MODULE_LOADING':'EAGER','CUDA_CACHE_DISABLE':'1'}
    argv=guarded_argv([binary]+(['--pause-after-launch'] if cancel else []),required=True)
    p=subprocess.Popen(argv,start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
    identity=process_identity(p.pid)
    rows=[];buffer=bytearray();errors=bytearray();ready=False
    selector=selectors.DefaultSelector();selector.register(p.stdout,selectors.EVENT_READ,'stdout');selector.register(p.stderr,selectors.EVENT_READ,'stderr')
    try:
        while selector.get_map():
            if time.monotonic()>=deadline:raise TimeoutError('device diagnostic deadline')
            if control_state()!='resume':raise InterruptedError('operator stopped device diagnostic')
            for key,_ in selector.select(.1):
                chunk=os.read(key.fileobj.fileno(),8192)
                if not chunk:selector.unregister(key.fileobj);continue
                if key.data=='stderr':
                    errors.extend(chunk[:max(0,65536-len(errors))]);continue
                buffer.extend(chunk)
                while b'\n' in buffer:
                    raw,_,rest=buffer.partition(b'\n');buffer=bytearray(rest)
                    if len(raw)>16384:raise ValueError('oversized device record')
                    row=json.loads(raw,parse_constant=lambda x:(_ for _ in ()).throw(ValueError('nonfinite device record')))
                    index=len(rows);rows.append(row)
                    receipt={k:v for k,v in row.items() if k!='model'}
                    if row.get('accepted'):
                        import numpy as np
                        model=row.get('model');n=row.get('n')
                        if type(n) is not int or not 1<=n<=256 or not isinstance(model,str) or len(model)!=n or set(model)-{'0','1'}:raise ValueError('invalid streamed model')
                        trace=folder/f'{"cancel" if cancel else "device"}-{index:03d}.npz'
                        atomic_npz(trace,model=np.array([1 if bit=='1' else -1 for bit in model],dtype=np.int8))
                        receipt['model_npz_sha256']=hashlib.sha256(trace.read_bytes()).hexdigest()
                    atomic_json(folder/f'{"cancel" if cancel else "device"}-{index:03d}.json',{'record':receipt,'sha256':hashlib.sha256(canonical(row)).hexdigest()})
                    if cancel and row.get('ready') is True:
                        if row.get('pid')!=p.pid or p.poll() is not None:raise RuntimeError('cancel target identity mismatch')
                        ready=True;stop_owned(p)
                if len(buffer)>16384:raise ValueError('unterminated oversized device record')
        p.wait(timeout=max(.001,min(3,deadline-time.monotonic())))
        if buffer:raise ValueError('truncated device output')
        return rows,p.returncode,ready,p.pid,errors.decode(errors='replace'),identity
    finally:
        stop_owned(p);selector.close();p.stdout.close();p.stderr.close()


def run(seconds):
    require_checks();oracle=require_oracle();binary,binary_hash=require_binary('test_gpu_device','experimental-cuda')
    deadline=time.monotonic()+seconds;profile=profile_cpu();atomic_json(ROOT/'results/gpu_gate_cpu_profile.json',profile)
    report={'schema':'hx1p.gpu_hardware.v1','production_gpu_admitted':False,'evidence':'SYNTHETIC_CONTRACT_QUALIFICATION',
            'binary_sha256':binary_hash,'source_inputs_sha256':inputs_digest(),'cpu_profile':profile,'oracle_manifest_sha256':oracle}
    if not profile['gpu_hardware_diagnostic_eligible']:
        report.update(status='skipped',reason='CPU share did not exceed 15% on every predeclared diagnostic seed.')
        return report
    folder=ROOT/'.private/gpu_hardware'/f'{binary_hash}-{time.time_ns()}';folder.mkdir(parents=True,mode=0o700)
    expected=plan();atomic_json(folder/'plan.json',{'cases':expected,'binary_sha256':binary_hash,'environment':{'CUDA_MODULE_LOADING':'EAGER','CUDA_CACHE_DISABLE':'1'}})
    started=time.perf_counter_ns()
    rows,code,_,_,stderr,identity=stream_worker(binary,folder,deadline)
    report.update(identity)
    atomic_json(folder/'terminal.json',{'returncode':code,'stderr':stderr})
    cases=[r for r in rows if 'n' in r]
    for i,row in enumerate(cases):
        if i>=len(expected) or (row['n'],row['fault_kind'],row['fault_at'],row['late_test'],row['unsat_test'])!=expected[i]:raise ValueError('device execution diverged from predeclared plan')
    verified=0
    with tempfile.TemporaryDirectory(dir=ram_scratch(1024*1024)) as temp:
        for i,row in enumerate(cases):
            if time.monotonic()>=deadline:raise TimeoutError('external device verification deadline')
            if row['accepted']:
                verify_device_witness(row,temp);verified+=1
                atomic_json(folder/f'verified-{i:03d}.json',{'record_sha256':hashlib.sha256(canonical(row)).hexdigest(),'external_witness':True})
    width_rows=cases[1:257];accepted_widths=[r['n'] for r in width_rows if not r['fault_kind'] and r['accepted']]
    fault_rows=[r for r in cases if r['fault_kind']]
    late_rows=[r for r in cases if r['late_test']]
    no_witness_rows=[r for r in cases if r['unsat_test']]
    summary={'worker_exit':code,'predeclared_cases':len(expected),'completed_cases':len(cases),
             'accepted_widths':accepted_widths,'missing_widths':sorted(set(range(1,257))-set(accepted_widths)),
             'accepted_witnesses_externally_verified':verified,'fault_paths_exercised':sum(r['fault_triggered'] for r in fault_rows),
             'fault_paths_expected':12,'late_offer_rejected':bool(late_rows) and all(r['kernel_launched'] and r['started'] and not r['accepted'] and r['expired'] for r in late_rows),
             'max_explicit_device_bytes':max((r['peak_device_bytes'] for r in cases),default=0),
             'all_cases_balanced':all(r['balanced'] and not r['live_device_bytes'] for r in cases),
             'normal_no_witness_exercised':bool(no_witness_rows) and all(r['no_witness'] and not r['accepted'] and r['passed'] for r in no_witness_rows),
             'cold_context_ns':rows[0].get('cold_context_ns'),'charged_worker_ns':rows[-1].get('charged_process_ns')}
    # Persist numerical traces without object arrays or pickle.
    import numpy as np
    models=np.zeros((len(cases),257),dtype=np.int8)
    for i,r in enumerate(cases):
        if r['accepted']:models[i,1:r['n']+1]=np.array([1 if x=='1' else -1 for x in r['model']],dtype=np.int8)
    atomic_npz(folder/'trace.npz',n=np.array([r['n'] for r in cases],dtype=np.uint16),
        total_ns=np.array([r['total_ns'] for r in cases],dtype=np.uint64),prepare_ns=np.array([r['prepare_ns'] for r in cases],dtype=np.uint64),
        accepted=np.array([r['accepted'] for r in cases],dtype=np.bool_),models=models)
    cancellation={'exercised':False}
    if code==0 and len(cases)==len(expected) and time.monotonic()+10<deadline:
        _,cancel_code,ready,pid,cancel_stderr,cancel_identity=stream_worker(binary,folder,min(deadline,time.monotonic()+15),cancel=True)
        gone=False
        try:os.kill(pid,0)
        except ProcessLookupError:gone=True
        cancellation={'exercised':ready,'returncode':cancel_code,'pid_reaped':gone,'passed':ready and gone and cancel_code==-signal.SIGTERM,**cancel_identity}
        released=False
        if cancellation['passed']:
            for _ in range(10):
                output=bounded_process(['nvidia-smi','--query-compute-apps=pid','--format=csv,noheader,nounits'],2)[0].decode()
                if str(pid) not in {line.strip() for line in output.splitlines()}:released=True;break
                time.sleep(.1)
        cancellation['driver_context_released']=released
        cancellation['passed']=cancellation['passed'] and released
        atomic_json(folder/'cancel-terminal.json',{**cancellation,'stderr':cancel_stderr})
    files={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir() if p.is_file()}
    atomic_json(folder/'manifest.json',{'files':files})
    report.update(status='completed' if code==0 else 'failed',summary=summary,cancellation=cancellation,
        trace_npz_sha256=files['trace.npz'],receipt_manifest_sha256=hashlib.sha256((folder/'manifest.json').read_bytes()).hexdigest(),
        controller_elapsed_ns=time.perf_counter_ns()-started)
    report['hardware_contract_passed']=(code==0 and len(cases)==len(expected) and not summary['missing_widths'] and
        summary['fault_paths_exercised']==12 and summary['late_offer_rejected'] and summary['normal_no_witness_exercised'] and summary['all_cases_balanced'] and
        all(r['passed'] for r in cases) and cancellation.get('passed',False))
    report['qualification_scope']='Warmed context, two active coupled variables at widths 1..256; fixed 1.5-ms offer windows; cold setup and cleanup retained. Not a production speedup or broad-workload claim.'
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--seconds',type=float,default=90);a=p.parse_args()
    if not 15<=a.seconds<=300:p.error('diagnostic duration must be 15..300 seconds')
    budget=Budget()
    try:
        budget.reserve(a.seconds+5)
        try:
            try:report=run(a.seconds)
            except (RuntimeError,ValueError,OSError,TimeoutError,subprocess.SubprocessError) as exc:
                report={'status':'failed_or_unavailable','reason':str(exc),'production_gpu_admitted':False}
            latest=ROOT/'results/gpu_hardware.json';history=ROOT/'results/history/gpu_hardware';history.mkdir(parents=True,exist_ok=True)
            if latest.exists():
                old=json.loads(latest.read_text());atomic_json(history/f'{time.time_ns()}.json',old)
            earlier=[json.loads(p.read_text()) for p in history.glob('*.json')]
            same=[r for r in earlier if r.get('binary_sha256')==report.get('binary_sha256')]
            report['historical_same_binary_failures']=sum(r.get('hardware_contract_passed') is False for r in same)
            report['stable_latency_qualified']=report.get('hardware_contract_passed',False) and not report['historical_same_binary_failures']
            atomic_json(latest,report);print(json.dumps(report,indent=2,sort_keys=True))
        finally:budget.settle()
    finally:budget.close()


if __name__=='__main__':main()
