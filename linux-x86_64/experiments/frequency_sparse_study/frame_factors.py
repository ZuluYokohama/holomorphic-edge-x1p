"""End-to-end opened Texas trial crossing socket encoding and lazy branch-score caching."""
import argparse
from pathlib import Path
from statistics import median
from time import monotonic_ns as clock
from . import study as s
from .factors import TEXAS_HASH

CELLS=(('json',False),('json',True),('frame',False),('frame',True))


def run(output,archive):
    if output.exists(): raise FileExistsError(output)
    pins=s.pins()
    s.shared.verify_archive(archive,pins)
    case,oracle=next((c,o) for c,o in s.historical.build_cases(s.historical.DEFAULT_CACHE,'confirmation') if c['id']=='confirmation-r00-e0')
    if s.digest(s.canonical(s.engine.solver_input(case)))!=TEXAS_HASH: raise ValueError('Texas differs')
    private=s.base.PrivateWitnesses(s.historical.DEFAULT_CACHE/'private-sparse-historical-v1')
    pool={}; rows=[]; invariant=None
    try:
        for key in CELLS:
            wire,cached=key;pool[key]=s.Service('intersection',wire_format=wire,cache_lcv=cached)
        for block in range(12):
            index=block%4
            order=CELLS[index:]+CELLS[:index]
            if block//4%2: order=order[::-1]
            for wire,cached in order:
                service=pool[wire,cached];begin=clock()
                reply=service.trial(case,oracle,2_000_000_000,begin)
                reply.row['returned_ns']=clock()-begin
                service.settle(reply,private)
                r=reply.row;m=r['native_metrics']
                if not s.base.timely(r) or r['score']!=41 or r['invalid_sha256'] or r['error_type']: raise ValueError('Original Texas witness failed')
                identity=(r['witness_sha256'],m['decisions'],m['arc_revisions'])
                if invariant is None: invariant=identity
                if invariant!=identity: raise ValueError('Deterministic search changed')
                rows.append({'block':block,'wire':wire,'cache':cached,'trial':r})
        starts={f'{w}-{int(c)}':v.starts for (w,c),v in pool.items()}
    finally:
        for service in pool.values(): service.close()
    medians={}
    for w,c in CELLS:
        r=[x['trial'] for x in rows if (x['wire'],x['cache'])==(w,c) and x['block']>=2]
        medians[f'{w}-{int(c)}']={'returned_ns':median(x['returned_ns'] for x in r),
             'request_sent_ns':median(x['request_sent_ns'] for x in r),
             'packing_ns':median(x['native_metrics']['packing_ns'] for x in r),
             'native_ns':median(x['native_metrics']['native_ns'] for x in r)}
    if s.pins()!=pins: raise ValueError('Sources changed')
    s.write(output,{'scope':'Opened Texas caller-side transport/cache factorial','sources_sha256':s.digest(s.canonical(pins)),
                    'source_archive_sha256':s.digest(archive.read_bytes()),'semantic_sha256':TEXAS_HASH,
                    'starts':starts,'samples':rows,'medians':medians})
    print(medians,s.digest(output.read_bytes()),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.output,a.archive)
