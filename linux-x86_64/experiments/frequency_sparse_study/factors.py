"""Fixed two-by-two Texas packing/ISA diagnostic. This data was already exposed in v1."""
import argparse
import json
from pathlib import Path
import re
from statistics import median
import subprocess
from time import monotonic_ns as clock
from . import study as s

CELLS=(('generic','legacy'),('generic','bulk'),('auto','legacy'),('auto','bulk'))
TEXAS_HASH='b3509211ec4ae2068e19059068de129c7e9d4d0cc98c93686a748b87f55e2506'


def run(output,archive):
    if output.exists(): raise FileExistsError(output)
    pins=s.pins()
    s.shared.verify_archive(archive,pins)
    case,oracle=next((case,oracle) for case,oracle in s.historical.build_cases(s.historical.DEFAULT_CACHE,'confirmation')
                     if case['id']=='confirmation-r00-e0')
    request=s.engine.solver_input(case)
    if s.digest(s.canonical(request))!=TEXAS_HASH: raise ValueError('Texas model differs')
    binaries={}
    for cpu in ('generic','auto'):
        path=Path(s.engine.prepare(cpu))
        asm=subprocess.check_output(['objdump','-d','-M','intel',str(path)],text=True)
        binaries[cpu]={'sha256':s.digest(path.read_bytes()),'flags':list(s.engine.build_flags(cpu)),
                       'popcnt_instructions':len(re.findall(r'\bpopcnt\s',asm)),
                       'popcount_helper_calls':len(re.findall(r'\bcall\s+[^\n]*<__popcountdi2[^>]*>',asm))}
    rows=[]
    first=None
    for block in range(12):
        index=block%4
        order=CELLS[index:]+CELLS[:index]
        if (block//4)%2: order=order[::-1]
        for cpu,binding in order:
            plans=[]
            start=clock()
            st=s.engine.solve(request,start+2_000_000_000,plans.append,mode='intersection',cpu=cpu,binding=binding)
            returned=clock()
            if st!='FEASIBLE' or len(plans)!=1 or s.historical.check(case,plans[0])!=oracle.verify(plans[0]) or oracle.verify(plans[0])!=41:
                raise ValueError('Independent Texas check failed')
            identity=(s.digest(s.canonical(plans[0])),s.engine.last_metrics())
            if first is None: first=identity
            if identity!=first: raise ValueError('Assignment or native search counters changed')
            rows.append({'block':block,'cpu':cpu,'binding':binding,'returned_ns':returned-start,**s.engine.last_phases()})
    medians={}
    for cpu,binding in CELLS:
        sample=[r for r in rows if r['cpu']==cpu and r['binding']==binding and r['block']>=2]
        medians[cpu+'-'+binding]={k:median(r[k] for r in sample) for k in ('returned_ns','packing_ns','native_ns')}
    if pins!=s.pins(): raise ValueError('Source inventory changed')
    s.write(output,{'scope':'Exposed Texas in-process ABI and CPU diagnostic','sources_sha256':s.digest(s.canonical(pins)),
                    'source_archive_sha256':s.digest(archive.read_bytes()),'payload_sha256':TEXAS_HASH,
                    'binaries':binaries,'retunes':41,'plan_sha256':first[0],'native_metrics':first[1],
                    'samples':rows,'medians':medians})
    print(json.dumps({'medians':medians,'sha256':s.digest(output.read_bytes())}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--archive',type=Path,required=True)
    a=p.parse_args();run(a.output,a.archive)
