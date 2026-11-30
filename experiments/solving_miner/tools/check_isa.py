"""Audit selected built executables without stamping unrelated stale artifacts."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mission_lab_bridge.build_identity import inputs_digest


def audit(profile='portable',names=None,root=ROOT):
    folder=root/'build'/profile
    if names is None:
        raise ValueError('explicit rebuilt executable names required')
    else:
        if not names or any(Path(n).name!=n or not n or n in {'.','..'} for n in names):raise ValueError('invalid executable selection')
        binaries=[folder/n for n in names]
    records=[]
    for binary in binaries:
        lines=subprocess.check_output(['objdump','-d',str(binary)],text=True).splitlines()
        function='';bad=[];ymm=0
        for line in lines:
            label=re.match(r'^[0-9a-f]+ <([^>]+)>:',line)
            if label:function=label[1]
            if len(line.split('\t'))<3:continue
            ymm+=bool(re.search(r'%ymm\d+',line))
            if re.search(r'%zmm|%k[0-7]\b',line) or re.match(r'^\s*[0-9a-f]+:\s+62\s',line):bad.append(line)
            if profile in {'portable','experimental-cuda'} and re.match(r'^\s*[0-9a-f]+:\s+(c4|c5)\s',line) and 'avx2_residual_row' not in function:bad.append(line)
        records.append({'binary':binary.name,'sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),
                        'ymm_instruction_lines':ymm,'bad_instructions':bad})
    (folder/'isa_build.json').write_text(json.dumps(records,indent=2)+'\n')
    if any(r['bad_instructions'] for r in records):raise RuntimeError('ISA audit FAILED')
    (folder/'build_identity.json').write_text(json.dumps({'inputs_sha256':inputs_digest(root),
        'binaries':{r['binary']:r['sha256'] for r in records},'profile':profile},sort_keys=True)+'\n')
    return records


if __name__=='__main__':
    profile=sys.argv[1] if len(sys.argv)>1 else 'portable'
    result=audit(profile,sys.argv[2:] or None)
    print(f'ISA audit passed: {profile}, {len(result)} executables')
