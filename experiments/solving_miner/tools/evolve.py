"""Bounded nightly replay. No promotion without verified real replay evidence."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from feeds.l2g_collector import canonical, require_lake
from mission_lab_bridge.runtime import Budget, atomic_json, bounded_process


def records(path):
    import zstandard
    head='0'*64
    with Path(path).open('rb') as f:
        with zstandard.ZstdDecompressor().stream_reader(f) as raw:
            for line in io.TextIOWrapper(raw,encoding='utf-8'):
                if len(line)>2*1024*1024:raise ValueError('oversized replay record')
                row=json.loads(line)
                digest=row.pop('sha256')
                if row['previous']!=head or hashlib.sha256(canonical(row)).hexdigest()!=digest:
                    raise ValueError('replay chain mismatch')
                head=digest
                yield row['event']


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--lake',default='/mnt/hdd/l2g_tick_lake')
    p.add_argument('--seconds',type=float,default=600)
    a=p.parse_args()
    if not 0<a.seconds<=7100:p.error('invalid bounded runtime')
    out=ROOT/'results/nightly';out.mkdir(parents=True,exist_ok=True)
    try:lake=require_lake(a.lake)
    except RuntimeError as e:
        atomic_json(out/'latest.json',{'status':'unavailable','reason':str(e),'promoted':False});return
    budget=Budget();budget.reserve(a.seconds+5)
    deadline=time.monotonic()+a.seconds
    report={'status':'complete','promoted':False,'replays':0,'snapshots':0,'errors':[],
            'reason':'Candidate AST promotion requires paired development and holdout superiority on this replay corpus.'}
    try:
        for path in sorted(lake.glob('*.jsonl.zst')):
            if time.monotonic()>=deadline:report['status']='budget_exhausted';break
            report['replays']+=1
            try:
                for row in records(path):
                    if time.monotonic()>=deadline:report['status']='budget_exhausted';break
                    if row['source']!='scanner' or row['kind']!='scenario_only':continue
                    values=row['payload']['observation']['values']
                    raw=(' '.join(map(str,values))+'\n').encode()
                    result,_=bounded_process([str(ROOT/'build/portable/zec_l2g_scanner'),'--stdin-one'],
                                              min(2,max(.001,deadline-time.monotonic())),input_data=raw,stdin=-1)
                    actual=json.loads(result)
                    expected=row['payload']['result']
                    for key in ('triggered','strategy','expected_pnl','worst_16state_pnl'):
                        if actual[key]!=expected[key]:raise ValueError('replay decision mismatch')
                    report['snapshots']+=1
            except Exception as e:report['errors'].append({'file':path.name,'error_type':type(e).__name__})
        if report['snapshots']==0:report['reason']='No eligible joined snapshots; no synthetic substitution or promotion.'
        atomic_json(out/'latest.json',report)
    finally:budget.settle();budget.close()


if __name__=='__main__':main()
