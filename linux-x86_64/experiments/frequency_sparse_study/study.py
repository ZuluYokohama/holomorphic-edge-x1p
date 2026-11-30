"""Paired caller-timed sparse tuple study, restricted to previously exposed historical states."""
import argparse
from collections import Counter
import json
import math
import multiprocessing as mp
from pathlib import Path
import platform
import random
from time import monotonic_ns as clock

from experiments.frequency_cost259_solvers import study as base
from experiments.frequency_repack import controls
from experiments.frequency_repack_historical import benchmark as historical
from experiments.frequency_search import study as shared
from experiments.frequency_sparse import engine
from experiments.frequency_sparse_frame import codec
from .frame_transport import RequestReader, RequestWire

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
PROTOCOL=HERE/'protocol.json'
ARMS=('intersection','support','cp_sat','sat_pb')
FIELDS=engine.FIELDS
canonical,digest,read,write=base.canonical,base.digest,base.read,base.write


def pins():
    p=base.sources()
    p.update(shared.sources(shared.HERE/'protocol-historical-v1.json',historical,'experiments.frequency_search.propagation'))
    for directory,names in ((HERE,('__init__.py','study.py','protocol.json','test_study.py','factors.py','frame_factors.py','frame_transport.py','test_frame.py')),
                            (HERE.parent/'frequency_sparse_frame',('__init__.py','codec.py','test_codec.py')),
                            (HERE.parent/'frequency_sparse',('__init__.py','solver.c','engine.py','test_native.c','test_engine.py'))):
        for name in names:
            path=directory/name
            p[str(path.relative_to(ROOT))]=digest(path.read_bytes())
    return dict(sorted(p.items()))


def population(cache):
    pairs=[pair for split in ('development','confirmation') for pair in historical.build_cases(cache,split)]
    cases={c['id']:(c,o) for c,o in pairs}
    if len(cases)!=30 or sum(o.positive for c,o in pairs)!=15:
        raise ValueError('Historical cohort changed')
    return cases


class WarmOracle:
    def verify(self,plan):
        if list(plan)!=[1,3]:
            raise ValueError('Synthetic oracle rejected the assignment')
        return 1


def synthetic():
    return dict(id='synthetic',stations=[92014,82930],domains=[[1],[2,3]],prior=[1,2],forbidden=[[0,1,1,2]],max_retunes=1),WarmOracle()


def worker(arm,pipe,wire_format,cache_lcv):
    try:
        began=clock()
        binary=None
        if arm in engine.MODES:
            binary=digest(Path(engine.prepare('auto')).read_bytes())
            native=engine.solve_frame if wire_format=='frame' else engine.solve
            def solve(c,d,p):
                return native(c,d,p,mode=arm,cache_lcv=cache_lcv)
        else:
            controls.preload(arm)
            solve=getattr(controls,arm)
        pipe.send_bytes(canonical({'kind':'ready','binary_sha256':binary,'flags':list(engine.build_flags()) if arm in engine.MODES else None,
                                   'binding':('frame' if wire_format=='frame' else 'bulk' if engine._BULK_LAYOUT else 'legacy') if arm in engine.MODES else None,'init_ns':clock()-began}))
    except Exception as e:
        pipe.send_bytes(canonical({'kind':'error','error_type':type(e).__name__}))
        return
    reader=RequestReader(pipe) if wire_format=='frame' else None
    while True:
        try:
            if reader:
                record=reader.receive()
                if record is None: return
                payload,deadline=record
            else:
                req=json.loads(pipe.recv_bytes())
                if req is None: return
                payload,deadline=req['case'],req['deadline_ns']
        except (EOFError,TimeoutError,ValueError,OSError,MemoryError):
            # A broken or partially delivered frame cannot be reused for another request.
            if reader: reader.close()
            return
        def publish(plan):
            pipe.send_bytes(canonical({'kind':'candidate','plan':plan}))
            raise base.Published
        c=None
        try:
            if reader and arm not in engine.MODES:
                c=codec.decode(payload,deadline).to_case(deadline)
            else:
                c=payload
            if not reader and (set(c)!=FIELDS or any(v!=i for i,v in enumerate(c['stations']))):
                raise ValueError('Unexpected worker fields')
            status=solve(c,deadline,publish)
        except base.Published:
            status='PROPOSED'
        except TimeoutError:
            status='UNKNOWN'
        except MemoryError:
            status='RESOURCE_LIMIT'
        except Exception as e:
            pipe.send_bytes(canonical({'kind':'error','error_type':type(e).__name__}))
            status='ERROR'
        pipe.send_bytes(canonical({'kind':'done','status':status,'healthy':True,
                                   'metrics':{**engine.last_metrics(),**engine.last_phases()} if arm in engine.MODES else None}))
        # Release the full frame/decode graph before receiving the next body.
        del c,payload
        if reader: del record
        else: del req


class Service(base.Service):
    def __init__(self,arm,wire_format='frame',cache_lcv=True):
        if wire_format not in ('json','frame'): raise ValueError('Unknown request format')
        self.wire_format=wire_format
        self.cache_lcv=cache_lcv
        super().__init__(arm)

    def start(self):
        ctx=mp.get_context('spawn')
        begin=clock()
        self.pipe,child=ctx.Pipe()
        self.wire=RequestWire(self.pipe) if self.wire_format=='frame' else base.Wire(self.pipe)
        self.process=ctx.Process(target=worker,args=(self.arm,child,self.wire_format,self.cache_lcv))
        self.process.start()
        child.close()
        try:
            ready=self.wire.receive(begin+180_000_000_000)
            if not ready or ready['kind']!='ready': raise RuntimeError('Worker failed startup')
            ready['cold_ns']=clock()-begin
            c,o=synthetic()
            start=clock()
            reply=self.trial(c,o,2_000_000_000,start)
            reply.row['returned_ns']=clock()-start
            if not self.drain(reply) or not base.timely(reply.row) or reply.row['score']!=1:
                raise RuntimeError('Synthetic positive-cost warmup failed')
            ready.update(warmup_ns=reply.row['returned_ns'],warmup_witness_sha256=reply.row['witness_sha256'],
                         warmup_payload_sha256=reply.row['payload_sha256'],score=1)
            self.starts.append(ready)
        except BaseException:
            self.close()
            raise

    def trial(self,case,oracle,budget,begin):
        # Bodies live in memory until the paid clock stops. These fields alone can leave the process.
        row = {"case_id":case["id"],"arm":self.arm,"budget_ns":budget,"score":None,"witness_sha256":None,
               "invalid_sha256":None,"late":[],"first_candidate_ns":None,"normalized_end_ns":None,"verified_ns":None,
               "request_sent_ns":None,"error_type":None,"status":"INTERRUPTED","native_metrics":None,
               "payload_sha256":None,"payload_bytes":None}
        plans = []
        acknowledgement = None
        deadline = begin+budget

        def consume(message,late):
            if message["kind"]=="done":
                row.update(status=message["status"],native_metrics=message["metrics"])
                return message["healthy"]
            elif message["kind"]=="error":
                row["error_type"] = message["error_type"]
            elif message["kind"]=="candidate":
                plan = message["plan"]
                received = clock()-begin
                plans.append(plan)
                try:
                    norm = historical.check(case,plan)
                    checked = clock()-begin
                    if oracle.verify(plan)!=norm:
                        raise ValueError("Objectives disagree")
                except (ValueError,TypeError,IndexError):
                    row["invalid_sha256"] = digest(canonical(plan))
                    return
                verified = clock()-begin
                key = digest(canonical(plan))
                if late:
                    row["late"].append({"witness_sha256":key,"received_ns":received,"verified_ns":verified})
                else:
                    row.update(witness_sha256=key,score=norm,first_candidate_ns=received,
                               normalized_end_ns=checked,verified_ns=verified)
            else:
                raise ValueError("Unexpected worker message")
        try:
            payload = engine.solver_input(case)
            if set(payload)!=FIELDS:
                raise ValueError("Unexpected outgoing schema")
            if self.wire_format=='frame':
                raw=codec.encode(payload,deadline)
                row.update(payload_sha256=digest(raw),payload_bytes=len(raw))
                self.wire.send_request(raw,deadline)
            else:
                raw=canonical(payload)
                row.update(payload_sha256=digest(raw),payload_bytes=len(raw))
                self.wire.send(b'{"case":'+raw+b',"deadline_ns":'+str(deadline).encode()+b'}',deadline)
            row["request_sent_ns"] = clock()-begin
            while clock()<deadline:
                message = self.wire.receive(deadline)
                if message is None:
                    break
                acknowledgement = consume(message,False)
                if acknowledgement is not None or row["witness_sha256"] is not None:
                    break
        except TimeoutError:
            row["status"] = "DELIVERY_TIMEOUT"
        except MemoryError:
            row["status"]="RESOURCE_LIMIT"
        except ValueError as e:
            row["status"]="INVALID"
            row["error_type"]=type(e).__name__
        except (EOFError,BrokenPipeError,OSError) as e:
            row["error_type"] = type(e).__name__
        return base.Reply(row,plans,consume,acknowledgement)

    def settle(self,reply,private):
        start=clock()
        healthy=self.drain(reply)
        r=reply.row
        r['worker_restarted']=not healthy
        if not healthy:
            self.close()
            self.start()
        reported={v for v in (r['invalid_sha256'],r['witness_sha256']) if v is not None}
        reported.update(x['witness_sha256'] for x in r['late'])
        if {private.save(plan) for plan in reply.plans}!=reported:
            raise ValueError('Private witness inventory differs')
        r['cleanup_ns']=clock()-start
        public(r)


def public(row):
    fields={k for k,_ in engine.Metrics._fields_}|{'ffi_buffer_bytes','workspace_limit_bytes','packing_ns','native_ns'}
    m=row['native_metrics']
    if m is not None:
        if row['arm'] not in engine.MODES or set(m)!=fields or any(type(x) is not int or x<0 for x in m.values()):
            raise ValueError('Unexpected native metrics')
        if m['workspace_limit_bytes']!=64*1024**2 or m['arena_used_bytes']>m['arena_limit_bytes'] or m['arena_limit_bytes']+m['ffi_buffer_bytes']>m['workspace_limit_bytes']:
            raise ValueError('Native arena or FFI limit exceeded')
    elif row['request_sent_ns'] is not None and row['arm'] in engine.MODES and row['status'] not in ('INTERRUPTED','ERROR','DELIVERY_TIMEOUT'):
        raise ValueError('Missing native metrics')
    base.public_row({**row,'native_metrics':None})


def schedules(keys,spec):
    result=[]
    for i,seed in enumerate(spec['seeds']):
        order=sorted(keys);random.Random(seed).shuffle(order)
        tasks=[]
        for j,k in enumerate(order):
            rot=j%len(ARMS)
            arms=ARMS[rot:]+ARMS[:rot]
            tasks.extend([k,a] for a in (arms[::-1] if i else arms))
        result.append(tasks)
    return result


def summarize(rows,cases):
    out={}
    for arm in ARMS:
        primary=[r for r in rows if r['arm']==arm and cases[r['case_id']][1].positive]
        negative=[r for r in rows if r['arm']==arm and not cases[r['case_id']][1].positive]
        times=sorted(r['returned_ns'] if base.timely(r) else r['budget_ns'] for r in primary)
        n=len(times);rank=math.ceil(.95*n)
        checked=[r for r in primary if base.timely(r)]
        out[arm]={'primary':n,'verified':len(checked),'p95_ns':times[rank-1],'p95_censored':len(checked)<rank,
                  'statuses':dict(Counter(r['status'] for r in primary)),
                  'negative_statuses':dict(Counter(r['status'] for r in negative)),
                  'false_infeasible':sum(r['status']=='INFEASIBLE' for r in primary),
                  'false_feasible':sum(r['witness_sha256'] is not None or r['status']=='FEASIBLE' for r in negative),
                  'invalid':sum(r['invalid_sha256'] is not None for r in primary+negative),
                  'errors':sum(r['error_type'] is not None or r['status'] in ('ERROR','INVALID') for r in primary+negative),
                  'verified_retunes':{r['case_id']:r['score'] for r in checked}}
    return out


def engineering_threshold(summary, negative_count):
    candidate = summary['intersection']
    best = min(summary[arm]['p95_ns'] for arm in ARMS[1:])
    clean = all(not any(result[k] for k in ('invalid','errors','false_infeasible','false_feasible'))
                and result['negative_statuses']=={'INFEASIBLE':negative_count} for result in summary.values())
    full = candidate['verified']==candidate['primary']
    costs = candidate['verified_retunes']
    matched = all(k in costs and costs[k]<=v for arm in ARMS[1:]
                  for k,v in summary[arm]['verified_retunes'].items())
    speed = 4*candidate['p95_ns']<=3*best
    return {'clean':clean,'full_coverage':full,'matched_costs_no_higher':matched,
            'minimum_control_p95_ns':best,'fastest_controls':[a for a in ARMS[1:] if summary[a]['p95_ns']==best],
            'p95_25_percent_lower':speed,'engineering_target_met':clean and full and matched and speed}


def run(out,cache,private,cases=None):
    if out.exists(): raise FileExistsError(out)
    if cases is None: cases=population(cache)
    spec=read(PROTOCOL)
    if spec['arms']!=list(ARMS) or spec['deadline_ns']!=2_000_000_000: raise ValueError('Protocol differs')
    sources=pins(); schedule=schedules(cases,spec)
    out.mkdir(parents=True)
    shared.source_archive(out/'sources.tar.gz',sources)
    catalog={k:{'positive':o.positive,'stations':len(c['stations']),'forbidden':len(c['forbidden']),
                'cap':c['max_retunes'],'semantic_sha256':digest(canonical(engine.solver_input(c)))} for k,(c,o) in cases.items()}
    write(out/'setup.json',{'sources':sources,'protocol':spec,'schedules':schedule,'catalog':catalog,
                            'dependencies':shared.dependencies(),'platform':platform.platform(),'python':platform.python_version()})
    for no,tasks in enumerate(schedule,1):
        workers={}
        try:
            for arm in ARMS: workers[arm]=Service(arm)
            rows=[]
            for key,arm in tasks:
                c,o=cases[key]
                service=workers[arm]
                start=clock()
                reply=service.trial(c,o,spec['deadline_ns'],start)
                reply.row['returned_ns']=clock()-start
                rows.append(reply.row)
                service.settle(reply,private)
                if len(rows)%20==0: print(f'Pass {no}: {len(rows)}/{len(tasks)} caller requests',flush=True)
            result=summarize(rows,cases)
            threshold=engineering_threshold(result,sum(not o.positive for c,o in cases.values()))
            write(out/f'run-{no}.json',{'rows':rows,'starts':{a:s.starts for a,s in workers.items()},'summary':result,'threshold':threshold})
        finally:
            for s in workers.values(): s.close()
    if sources!=pins(): raise ValueError('Measured sources changed')
    manifest={p.name:digest(p.read_bytes()) for p in sorted(out.iterdir())}
    write(out/'manifest.json',manifest)
    (out/'manifest.sha256').write_text(digest(canonical(manifest))+'\n')
    replay(out,cache,private,cases=cases)


def replay(out,cache,private,expected=None,cases=None):
    m=read(out/'manifest.json')
    receipt=digest((out/'manifest.json').read_bytes())
    expected_files={'setup.json','sources.tar.gz','run-1.json','run-2.json'}
    if (set(m)!=expected_files or {p.name for p in out.iterdir()}!=expected_files|{'manifest.json','manifest.sha256'}
            or any(digest((out/k).read_bytes())!=v for k,v in m.items()) or receipt!=(out/'manifest.sha256').read_text().strip()
            or expected is not None and receipt!=expected): raise ValueError('Manifest or files changed')
    if cases is None: cases=population(cache)
    setup=read(out/'setup.json');spec=read(PROTOCOL)
    if setup['sources']!=pins() or setup['protocol']!=spec or setup['schedules']!=schedules(cases,spec):
        raise ValueError('Run source, protocol or schedule changed')
    shared.verify_archive(out/'sources.tar.gz',pins())
    observed={}
    for no,tasks in enumerate(setup['schedules'],1):
        record=read(out/f'run-{no}.json')
        fixture,oracle=synthetic()
        warm_witness=digest(canonical([1,3]))
        warm_req=digest(codec.encode(engine.solver_input(fixture),clock()+2_000_000_000))
        starts=record['starts']
        if set(starts)!=set(ARMS) or not all(starts.values()): raise ValueError('Missing readiness')
        digests=set()
        for arm,entries in starts.items():
            for e in entries:
                if (e['score']!=1 or e['warmup_witness_sha256']!=warm_witness or e['warmup_payload_sha256']!=warm_req
                        or not 0<e['warmup_ns']<=2_000_000_000): raise ValueError('Warm readiness differs')
                if arm in engine.MODES:
                    if tuple(e['flags']) not in (engine.FLAGS,engine.FLAGS+('-mpopcnt',)) or e['binding']!='frame':
                        raise ValueError('Unrecognized native build configuration')
                    digests.add((e['binary_sha256'],tuple(e['flags']),e['binding']))
                elif e['flags'] is not None or e['binding'] is not None:
                    raise ValueError('Unexpected control build flags')
        if len(digests)!=1 or not all(isinstance(d[0],str) and len(d[0])==64 for d in digests): raise ValueError('Native modes used different binaries')
        for (k,arm),r in zip(tasks,record['rows'],strict=True):
            public(r)
            c,o=cases[k];semantics=engine.solver_input(c);raw=codec.encode(semantics,clock()+10_000_000_000)
            cat={'positive':o.positive,'stations':len(c['stations']),'forbidden':len(c['forbidden']),'cap':c['max_retunes'],'semantic_sha256':digest(canonical(semantics))}
            completed_encoding=r['payload_sha256'] is not None or r['payload_bytes'] is not None
            wire_ok=(r['payload_sha256']==digest(raw) and r['payload_bytes']==len(raw)) if completed_encoding else (
                r['request_sent_ns'] is None and r['status'] in ('DELIVERY_TIMEOUT','RESOURCE_LIMIT','INVALID'))
            if (setup['catalog'][k]!=cat or (r['case_id'],r['arm'])!=(k,arm) or not wire_ok
                    or r['budget_ns']!=spec['deadline_ns']): raise ValueError('Request differs')
            if r['witness_sha256']:
                plan=private.load(r['witness_sha256'])
                if o.verify(plan)!=r['score'] or historical.check(c,plan)!=r['score']: raise ValueError('Cost differs')
                events=[r[x] for x in ('request_sent_ns','first_candidate_ns','normalized_end_ns','verified_ns','returned_ns')]
                if events!=sorted(events): raise ValueError('Delivery sequence differs')
            for x in r['late']:
                plan=private.load(x['witness_sha256'])
                if historical.check(c,plan)!=o.verify(plan): raise ValueError('Late witness differs')
        rebuilt=summarize(record['rows'],cases)
        if (rebuilt!=record['summary'] or record['threshold']!=engineering_threshold(rebuilt,sum(not o.positive for c,o in cases.values()))):
            raise ValueError('Replayed metrics or threshold differs')
        observed[no]={a:rebuilt[a]['verified'] for a in ARMS}
    print(json.dumps({'receipt':receipt,'verified':observed,'scope':'exposed historical engineering'}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','replay'));p.add_argument('--out',type=Path,required=True)
    p.add_argument('--cache',type=Path,default=historical.DEFAULT_CACHE)
    p.add_argument('--private',type=Path,default=historical.DEFAULT_CACHE/'private-sparse-historical-v1')
    p.add_argument('--expected-sha256')
    a=p.parse_args()
    base.paths_disjoint(a.out,a.cache,a.private)
    private=base.PrivateWitnesses(a.private)
    if a.action=='run': run(a.out,a.cache,private)
    else: replay(a.out,a.cache,private,a.expected_sha256)
