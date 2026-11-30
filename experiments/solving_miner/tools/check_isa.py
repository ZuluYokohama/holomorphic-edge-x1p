"""Inspect executable instruction lines, excluding wrapped byte continuations."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from mission_lab_bridge.build_identity import inputs_digest
profile=sys.argv[1] if len(sys.argv)>1 else 'portable'
records=[]
for binary in sorted((root/'build'/profile).iterdir()):
    if binary.suffix or not binary.is_file():continue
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
path=root/'build'/profile/'isa_build.json'
path.write_text(json.dumps(records,indent=2)+'\n')
if any(r['bad_instructions'] for r in records):raise SystemExit('ISA audit FAILED')
(root/'build'/profile/'build_identity.json').write_text(json.dumps({
    'inputs_sha256':inputs_digest(root),'binaries':{r['binary']:r['sha256'] for r in records},
    'profile':profile},sort_keys=True)+'\n')
print(f'ISA audit passed: {profile}, {len(records)} executables')
