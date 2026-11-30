"""Paired same-binary engineering diagnostic on the two exposed positive-cost networks."""
import argparse
from collections import Counter
import json
import multiprocessing as mp
import os
from pathlib import Path
from time import monotonic_ns as clock

from experiments.frequency_repair_study import study
from . import engine

ARMS = ('order_on','order_off')
SCHEDULE = (
    (('SWISSCOM','order_on'),('SWISSCOM','order_off'),('K','order_off'),('K','order_on')),
    (('K','order_on'),('K','order_off'),('SWISSCOM','order_off'),('SWISSCOM','order_on')),
)
BUDGET = 10_000_000_000
HERE = Path(__file__).resolve().parent


def pins():
    result = study.sources()
    names = ('__init__.py','engine.py','hard.c','reduction.c','solver.c','test_engine.py','test_native.c','diagnostic.py')
    for name in names:
        path = HERE/name
        result[str(path.relative_to(study.ROOT))] = study.digest(path.read_bytes())
    return dict(sorted(result.items()))


def worker(arm,pipe):
    start = clock()
    binary = engine.prepare()
    pipe.send_bytes(study.canonical({'kind':'ready','binary_sha256':study.digest(Path(binary).read_bytes()),'init_ns':clock()-start}))
    while True:
        try:
            packet=json.loads(pipe.recv_bytes())
        except EOFError:
            return
        if packet is None:
            return
        if packet == 'inspect':
            links=engine.last_order_links()
            size={}
            for left,right in links:
                length=size.pop(left,1)
                size[right]=length+1
            hist=dict(sorted(Counter(size.values()).items()))
            pipe.send_bytes(study.canonical({'best':engine.last_plan(),'class_sizes':hist}))
            continue
        def publish(plan):
            pipe.send_bytes(study.canonical({'kind':'candidate','plan':plan}))
            raise study.base.Published
        try:
            if set(packet['case'])!=study.FIELDS:
                raise ValueError('Unexpected solver fields')
            status=engine.solve(packet['case'],packet['deadline_ns'],publish,use_symmetry=(arm=='order_on'))
        except study.base.Published:
            status='PROPOSED'
        except Exception as error:
            status='ERROR'
            pipe.send_bytes(study.canonical({'kind':'error','error_type':type(error).__name__}))
        pipe.send_bytes(study.canonical({'kind':'done','status':status,'metrics':engine.last_metrics(),'healthy':True}))


class Service(study.Service):
    def start(self):
        begin=clock()
        context=mp.get_context('spawn')
        self.pipe,child=context.Pipe()
        self.wire=study.base.Wire(self.pipe)
        self.process=context.Process(target=worker,args=(self.arm,child))
        self.process.start()
        child.close()
        try:
            ready=self.wire.receive(begin+180_000_000_000)
            if not ready or ready['kind']!='ready':
                raise RuntimeError('Engine startup failed')
            case,oracle=study.synthetic()
            start=clock()
            reply=self.trial(case,oracle,2_000_000_000,start)
            reply.row['returned_ns']=clock()-start
            if not self.drain(reply) or not study.base.timely(reply.row) or (reply.row['score'],reply.row['raw_score'])!=(4,43):
                raise RuntimeError('Positive-cost independent warmup failed')
            ready.update(arm=self.arm,warmup_ns=reply.row['returned_ns'],cold_and_warm_ns=clock()-begin,
                         warmup_witness_sha256=reply.row['witness_sha256'],warmup_raw=43,warmup_filtered=4)
            self.starts.append(ready)
        except BaseException:
            self.close()
            raise


def record(case,oracle,service,private,reference):
    start=clock()
    reply=service.trial(case,oracle,BUDGET,start)
    reply.row['returned_ns']=clock()-start
    post=clock()
    row=reply.row
    healthy=service.drain(reply)
    row['worker_restarted']=not healthy
    for plan in reply.plans:
        private.save(plan)
    details=None
    if healthy:
        cutoff=clock()+5_000_000_000
        service.wire.send(b'"inspect"',cutoff)
        message=service.wire.receive(cutoff)
        if message is None:
            raise ValueError('Missing post-return diagnostic')
        incumbent=message['best']
        hist=message['class_sizes']
        if not all(int(k)>1 and type(v) is int and v>0 for k,v in hist.items()):
            raise ValueError('Unexpected class size data')
        stats=row['native_metrics']
        if (sum(v*int(k)*(int(k)-1)//2 for k,v in hist.items())!=stats['interchangeable_pairs']
                or sum(v*(int(k)-1) for k,v in hist.items())!=stats['order_arcs']):
            raise ValueError('Order chain cardinalities disagree')
        checked=None
        if incumbent is not None:
            raw,filtered=oracle.source_costs(incumbent)
            ceiling=sum(co+adj for _,_,co,adj in case['costs'])
            score=study.model.check({**case,'budget':ceiling},incumbent)
            if score!=filtered or score!=(stats['best_cost_hi']<<64)+stats['best_cost_lo']:
                raise ValueError('Independent incumbent cost differs')
            checked={'private_sha256':private.save(incumbent),'raw_units':raw,'filtered_units':filtered}
        if bool(incumbent is not None)!=bool(stats['seed_complete']):
            raise ValueError('Private incumbent and search state disagree')
        details={'nontrivial_class_sizes':hist,'incumbent':checked}
    else:
        service.close()
        service.start()
    row['cleanup_ns']=clock()-post
    if (row['payload_sha256'],row['payload_bytes'])!=(reference['payload_sha256'],reference['payload_bytes']):
        raise ValueError('Original measured request identity differs')
    if row['witness_sha256']:
        study.compare_plan(case,oracle,private.load(row['witness_sha256']))
    stats=row['native_metrics']
    if stats:
        extra={'interchangeable_pairs','order_arcs','nontrivial_classes','largest_class','preprocessing_ns'}
        if any(type(stats.get(k)) is not int or stats[k]<0 for k in extra):
            raise ValueError('Unexpected symmetry metrics')
        normalized={k:v for k,v in stats.items() if k not in extra}
    else:
        normalized=None
    study.validate_row({**row,'arm':'repair','native_metrics':normalized},case,oracle,private,BUDGET)
    return {'trial':row,'after_return':details}


def run(archive,output,cache,witnesses,reference):
    inventory=pins()
    study.shared.verify_archive(archive,inventory)
    refs=study.read(reference)
    sha=study.digest(reference.read_bytes())
    if sha!='1bb40d3afaaba4a755698df7f2246de032c99f507750ffce9db9c91a81285931':
        raise ValueError('Original frozen reference receipt changed')
    original={z['case_id']:z for z in refs['rows'] if z['arm']=='repair'}
    if output.exists():
        raise FileExistsError(output)
    study.base.paths_disjoint(output.parent,cache,witnesses)
    private=study.base.PrivateWitnesses(witnesses)
    passes=[]
    for schedule in SCHEDULE:
        pool={}
        try:
            for arm in ARMS:
                pool[arm]=Service(arm)
            if len({x.starts[0]['binary_sha256'] for x in pool.values()})!=1:
                raise ValueError('Ablation loaded different native libraries')
            rows=[]
            for key,arm in schedule:
                case,oracle=study.model.load_case(key,cache)
                result=record(case,oracle,pool[arm],private,original[key])
                rows.append(result)
                z=result['trial']
                print(key,arm,z['status'],'verified',study.base.timely(z),'seed',(z['native_metrics'] or {}).get('seed_complete'),flush=True)
            passes.append({'starts':{a:s.starts for a,s in pool.items()},'rows':rows})
        finally:
            for service in pool.values():
                service.close()
    if inventory!=pins(): raise ValueError('Sources changed')
    result={'scope':'Opened Swisscom and K, matched same-binary engineering ablation','budget_ns':BUDGET,
            'schedules':SCHEDULE,'passes':passes,'reference_sha256':sha,
            'sources_sha256':study.digest(study.canonical(inventory)),'archive_sha256':study.digest(archive.read_bytes())}
    study.write(output,result)
    print('receipt',study.digest(output.read_bytes()),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('archive','output','reference'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--cache',type=Path,default=study.data.DEFAULT_CACHE)
    p.add_argument('--private',type=Path,default=study.data.DEFAULT_CACHE/'private-symmetry-ablation-v1')
    a=p.parse_args()
    run(a.archive,a.output,a.cache,a.private,a.reference)
