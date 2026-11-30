"""Run a command as one bounded, journaled campaign step."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mission_lab_bridge.runtime import Budget, bounded_process, ProcessFailure

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--seconds',type=float,default=120)
p.add_argument('command',nargs=argparse.REMAINDER)
a=p.parse_args();cmd=a.command[1:] if a.command[:1]==['--'] else a.command
if not cmd or not 0<a.seconds<=7190:p.error('bounded command required')
budget=Budget();budget.reserve(a.seconds+2)
try:
    checked='check-inner' in cmd
    building=checked or any(t in cmd for t in ('build-inner','cuda-offer-inner','cuda-device-inner'))
    if building:
        from mission_lab_bridge.build_identity import inputs_digest
        from mission_lab_bridge.admission import pipeline_digest
        before_inputs=inputs_digest()
        before_pipeline=pipeline_digest() if checked else None
    if 'check-inner' in cmd:
        profile=next((x.split('=',1)[1] for x in cmd if x.startswith('PROFILE=')),'portable')
        (ROOT/f'.private/check-admission-{profile}.json').unlink(missing_ok=True)
    try:stdout,stderr=bounded_process(cmd,a.seconds,cwd=ROOT)
    except ProcessFailure as exc:
        sys.stdout.buffer.write(exc.stdout);sys.stderr.buffer.write(exc.stderr)
        raise SystemExit(exc.returncode if 0<exc.returncode<256 else 1)
    sys.stdout.buffer.write(stdout);sys.stderr.buffer.write(stderr)
    if building and (inputs_digest()!=before_inputs or (checked and pipeline_digest()!=before_pipeline)):
        profile='experimental-cuda' if any(t in cmd for t in ('cuda-offer-inner','cuda-device-inner')) else next((x.split('=',1)[1] for x in cmd if x.startswith('PROFILE=')),'portable')
        (ROOT/'build'/profile/'build_identity.json').unlink(missing_ok=True)
        raise RuntimeError('source changed during build/check; admission invalidated')
    if 'check-inner' in cmd:
        from mission_lab_bridge.build_identity import inputs_digest
        from mission_lab_bridge.admission import pipeline_digest
        from mission_lab_bridge.runtime import atomic_json
        import hashlib
        profile=next((x.split('=',1)[1] for x in cmd if x.startswith('PROFILE=')),'portable')
        atomic_json(ROOT/f'.private/check-admission-{profile}.json',{
            'inputs_sha256':inputs_digest(),'pipeline_sha256':pipeline_digest(),
            'stdout_sha256':hashlib.sha256(stdout).hexdigest(),'stderr_sha256':hashlib.sha256(stderr).hexdigest(),
            'command':cmd,'passed':True})
finally:
    budget.settle();budget.close()
