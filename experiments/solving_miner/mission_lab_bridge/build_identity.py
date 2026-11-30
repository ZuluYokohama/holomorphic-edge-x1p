"""Refuse stale local executables after source, header, recipe or binary changes."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def inputs_digest(root=ROOT):
    entries={}
    for path in sorted([*root.glob('src/*.c'),*root.glob('include/*.h'),*root.glob('cuda/*.cu'),root/'Makefile']):
        entries[str(path.relative_to(root))]=hashlib.sha256(path.read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps(entries,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def require_binary(name,profile='portable',root=ROOT):
    folder=root/'build'/profile
    receipt=json.loads((folder/'build_identity.json').read_text())
    if receipt.get('inputs_sha256')!=inputs_digest(root):raise RuntimeError('stale build: source/header/recipe changed')
    binary=folder/name
    digest=hashlib.sha256(binary.read_bytes()).hexdigest()
    if receipt.get('binaries',{}).get(name)!=digest:raise RuntimeError('stale or corrupted executable')
    return binary,digest
