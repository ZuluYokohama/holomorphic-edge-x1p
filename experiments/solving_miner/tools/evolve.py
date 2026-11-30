"""Bounded, resumable comparison of scanner operators. Fixture runs never promote."""
import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from feeds.l2g_collector import canonical, require_lake
from feeds.replay import load_segment
from mission_lab_bridge.runtime import Budget, atomic_json, control_state
from mission_lab_bridge.scanner import ScannerSession, semantic_result, verify_result
from mission_lab_bridge.build_identity import inputs_digest, require_binary
from mission_lab_bridge.admission import pipeline_digest, require_checks, require_oracle


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def corpus(paths,deadline):
    """Admit no prefix of an incomplete or corrupt segment."""
    cases={};segments=[];live=True
    for path in paths:
        segment=load_segment(path,deadline)
        segments.append({k:segment[k] for k in ('sha256','head','records','scanner_records')})
        for sample in segment['snapshots']:
            event=sample['event'];payload=event['payload'];expected=verify_result(payload['result'])
            if expected['scenario_count']!=16:continue
            values=payload['observation']['values']
            if not isinstance(values,list) or len(values)!=12 or any(type(v) not in (float,int) or not math.isfinite(v) for v in values):
                raise ValueError('malformed bounded observation')
            key=digest(values)
            live=live and event.get('evidence')=='LIVE_OBSERVATION'
            cases[key]={'id':key,'values':values,'expected':semantic_result(expected),
                        'receive_ns':event['receive_unix_ns']}
        if len(segments)>=64:break
    # A bounded, deterministic sample; timestamps determine chronological holdout.
    selected=[cases[k] for k in sorted(cases)[:96]]
    selected.sort(key=lambda x:(x['receive_ns'],x['id']))
    return {'cases':selected,'segments':segments,'live_observations_only':bool(selected) and live}


def split_cases(cases):
    if len(cases)<6:raise ValueError('at least six distinct eligible observations required')
    midpoint=len(cases)//2
    result=[]
    for stage,items,seeds in [('development',cases[:midpoint],(101,103,107)),
                             ('holdout',cases[midpoint:],(1009,1013,1019))]:
        for index,seed in enumerate(seeds):
            selected=items[index::3]
            if not selected:raise ValueError('empty predeclared seed group')
            result.append({'stage':stage,'seed':seed,'cases':selected})
    return result


async def arm(engine,cases,seed,deadline):
    if time.monotonic()>=deadline or control_state()!='resume':raise InterruptedError('campaign stopped')
    ordered=list(cases);random.Random(seed).shuffle(ordered)
    started=time.perf_counter_ns();samples=[]
    async with ScannerSession(engine,timeout=min(2,max(.001,deadline-time.monotonic()))) as session:
        # Cold request is charged and checked, never erased by warm-up accounting.
        cold=await session.evaluate(ordered[0]['values'])
        if semantic_result(cold)!=ordered[0]['expected']:raise ValueError('cold replay semantics changed')
        for case in ordered:
            if time.monotonic()>=deadline or control_state()!='resume':raise InterruptedError('campaign stopped')
            value=await session.evaluate(case['values'])
            if semantic_result(value)!=case['expected']:raise ValueError('replay semantics changed')
            samples.append({'id':case['id'],'wall_ns':value['process_wall_ns'],
                            'c_ns':value['elapsed_ns'],'minimum_cents':min(value['scenario_pnl_cents']),
                            'certified':value['exact_verified']})
    return {'engine':engine,'samples':samples,'cold_ns':cold['process_wall_ns'],
            'charged_ns':time.perf_counter_ns()-started,'startup_ns':session.startup_ns}


def p95(values):return sorted(values)[max(0,(95*len(values)+99)//100-1)]


def summarize(records):
    def metrics(engine):
        rows=[r for r in records if r['engine']==engine]
        return {'charged_ns':statistics.median(r['charged_ns'] for r in rows),
                'p95_wall_ns':statistics.median(p95([s['wall_ns'] for s in r['samples']]) for r in rows),
                'p95_c_ns':statistics.median(p95([s['c_ns'] for s in r['samples']]) for r in rows),
                'max_request_ns':max(max(r['cold_ns'],*[s['wall_ns'] for s in r['samples']]) for r in rows),
                'certified':all(s['certified'] for r in rows for s in r['samples'])}
    baseline=metrics('cdcl');candidate=metrics('enumerate')
    # Same scenario semantics were checked for every request, including the cold request.
    passed=(candidate['certified'] and baseline['certified'] and candidate['max_request_ns']<=8_000_000
            and candidate['p95_wall_ns']<=.9*baseline['p95_wall_ns']
            and candidate['p95_c_ns']<=baseline['p95_c_ns']
            and candidate['charged_ns']<=baseline['charged_ns'])
    return {'baseline':baseline,'candidate':candidate,'passed':passed}


async def evaluate(data,deadline,rounds=5,fixture=False,out=None):
    if type(rounds) is not int or not 1<=rounds<=9:raise ValueError('bounded repeat count required')
    _,binary_hash=require_binary('zec_l2g_scanner')
    groups=split_cases(data['cases'])
    identity={'source':inputs_digest(),'pipeline':pipeline_digest(),'binary':binary_hash,
              'corpus':digest(data),'rounds':rounds,'fixture':fixture,'candidate':'enumerate'}
    campaign=digest(identity);out=Path(out or ROOT/'results/nightly')
    folder=out/campaign;folder.mkdir(parents=True,exist_ok=True)
    atomic_json(folder/'plan.json',{'identity':identity,'splits':groups})
    report={'schema':'hx1p.operator_evolution.v2','campaign':campaign,'candidate':'enumerate',
            'evidence':'SYNTHETIC_FIXTURE' if fixture else 'DEVELOPMENT_EVIDENCE',
            'venue_income_evidence':False,'promoted':False,'groups':[],'identity':identity}
    history=out/'holdout-history.json'
    for index,group in enumerate(groups):
        if group['stage']=='holdout':
            # A changed operator/source cannot repeatedly tune against a spent holdout.
            ledger=json.loads(history.read_text()) if history.exists() else {}
            corpus_id=identity['corpus']
            if corpus_id in ledger and ledger[corpus_id]!=campaign:raise ValueError('holdout already consumed by another campaign')
            ledger[corpus_id]=campaign;atomic_json(history,ledger)
        records=[]
        for repeat in range(rounds):
            order=['cdcl','enumerate']
            if (index+repeat)%2:order.reverse()
            for engine in order:
                receipt=folder/f"{group['stage']}-{group['seed']}-{repeat}-{engine}.json"
                if receipt.exists():
                    record=json.loads(receipt.read_text());claimed=record.pop('receipt_sha256')
                    if digest(record)!=claimed:raise ValueError('cached arm receipt corrupted')
                else:
                    record=await arm(engine,group['cases'],group['seed'],deadline)
                    atomic_json(receipt,{**record,'receipt_sha256':digest(record)})
                records.append(record)
        result={'stage':group['stage'],'seed':group['seed'],**summarize(records)}
        report['groups'].append(result)
        atomic_json(folder/'report.json',report)
        if not result['passed']:
            report['reason']='Candidate failed a predeclared cost/latency/non-regression gate.'
            break
    else:
        report['reason']='All paired groups passed; fixture or unclassified evidence cannot promote.'
        if not fixture and data['live_observations_only']:
            require_checks();report['oracle_manifest_sha256']=require_oracle()
            report['promoted']=True;report['reason']='All predeclared paired development and fresh holdout groups passed.'
    atomic_json(folder/'report.json',report);atomic_json(out/'latest.json',report)
    if report['promoted']:
        atomic_json(ROOT/'.private/scanner_policy.json',{'binary_sha256':binary_hash,'inputs_sha256':inputs_digest(),
            'report':str((folder/'report.json').relative_to(ROOT)),
            'report_sha256':hashlib.sha256((folder/'report.json').read_bytes()).hexdigest()})
    return report


async def run(args,out):
    deadline=time.monotonic()+args.seconds
    try:
        lake=require_lake(args.lake,args.fixture)
        paths=sorted(lake.glob('*.jsonl.zst'))[-64:]
        if not paths:raise ValueError('No completed replay segments; no synthetic substitution.')
        if not args.fixture:require_checks();require_oracle()
        data=await asyncio.to_thread(corpus,paths,deadline)
        return await evaluate(data,deadline,args.rounds,args.fixture,out)
    except (ValueError,RuntimeError,OSError,TimeoutError) as exc:
        report={'status':'unavailable_or_rejected','reason':str(exc),'promoted':False,'venue_income_evidence':False}
        atomic_json(out/'latest.json',report);return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--lake',default='/mnt/hdd/l2g_tick_lake')
    p.add_argument('--seconds',type=float,default=600)
    p.add_argument('--rounds',type=int,default=5)
    p.add_argument('--fixture',action='store_true',help='explicit local fixtures, never eligible for promotion')
    a=p.parse_args()
    if not 0<a.seconds<=7100 or not 1<=a.rounds<=9:p.error('invalid bounded runtime or repeats')
    out=ROOT/'results/nightly';out.mkdir(parents=True,exist_ok=True)
    budget=Budget()
    try:
        budget.reserve(a.seconds+5)
        try:asyncio.run(run(a,out))
        finally:budget.settle()
    finally:budget.close()


if __name__=='__main__':main()
