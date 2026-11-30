"""Source/AST identity and existing JoVin anchored evidence integration."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
WORKSPACE=ROOT.parents[1]
sys.path[:0]=[str(ROOT),str(WORKSPACE)]
from mission_lab_bridge.runtime import atomic_json
from jovin.evidence import LedgerChain, anchored_append


def main():
    manifest={}
    for folder in ('src','include','cuda','feeds','ledger','mission_lab_bridge','tools','tests','studio'):
        for path in sorted((ROOT/folder).rglob('*')):
            if path.is_file() and '__pycache__' not in str(path):manifest[str(path.relative_to(ROOT))]=hashlib.sha256(path.read_bytes()).hexdigest()
    for name in ('Makefile','requirements.lock','archive_identity.json'):
        manifest[name]=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    atomic_json(ROOT/'results/source_manifest.json',{'files':manifest,'sha256':hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()})
    compiler=WORKSPACE/'.deps/ubuntu/usr/bin/clang-18'
    nodes=[]
    for function in ('propagate','build_core_objective_conflict','polish_feasible_witness','probe_failed_literals','ingest_incumbent'):
        proc=subprocess.run([str(compiler),'-std=c11','-march=x86-64','-Iinclude','-Xclang','-ast-dump',
                             '-Xclang','-ast-dump-filter='+function,'-fsyntax-only','src/hx1p_oryon_cdcl_wmaxsat.c'],cwd=ROOT,capture_output=True)
        if proc.returncode:raise RuntimeError(proc.stderr.decode()[:500])
        stable=re.sub(rb'\b0x[0-9a-fA-F]+\b',b'PTR',proc.stdout)
        nodes.append({'function':function,'ast_sha256':hashlib.sha256(stable).hexdigest(),
                      'abstraction_resistance_before':'UNKNOWN','abstraction_resistance_after':'UNKNOWN',
                      'profile_measurement':'available only in separate instrumented profiling runs; not inferred from flags'})
    graph={'schema':'hx1p.control_execution.v1','compiler':subprocess.check_output([str(compiler),'--version'],text=True).splitlines()[0],
           'stages':['source_lock','environment_verify','baseline','profile','hypothesis','optional_wcnf','independent_verify','development','holdout','retain_or_reject'],
           'solver_nodes':nodes,'financial_scenario_weights_are_observations':False}
    atomic_json(ROOT/'results/control_execution_graph.json',graph)
    private=ROOT/'.private';private.mkdir(mode=0o700,exist_ok=True);private.chmod(0o700)
    key_path=private/'evidence.key'
    if not key_path.exists():key_path.write_bytes(secrets.token_bytes(32));key_path.chmod(0o600)
    chain=LedgerChain(private/'evidence.jsonl',key_path.read_bytes())
    artifacts={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'results').glob('*.json') if p.name!='evidence_seal.json'}
    q=ROOT/'results/qualification'
    artifacts.update({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in q.glob('*.json')})
    artifacts.update({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'results/nightly').rglob('*.json')})
    anchored_append(chain,'solving-miner-r4',{'kind':'qualification_seal','artifacts':artifacts},private/'evidence_head.json')
    ok,count,head=chain.verify_all()
    atomic_json(ROOT/'results/evidence_seal.json',{'verified':ok,'events':count,'head':head,'artifacts':artifacts,
                'authentication':'local HMAC-SHA256; not a public signature or independent proof of market performance'})


if __name__=='__main__':main()
