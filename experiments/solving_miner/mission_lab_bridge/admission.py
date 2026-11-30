"""Bind promotion prerequisites to the exact tested local source and binaries."""
import hashlib
import json
from pathlib import Path

from mission_lab_bridge.build_identity import ROOT, inputs_digest, require_binary


def pipeline_digest():
    paths=[]
    for folder in ('feeds','ledger','mission_lab_bridge','tools','tests'):
        paths.extend((ROOT/folder).glob('*.py'))
    return hashlib.sha256(b''.join(str(p.relative_to(ROOT)).encode()+p.read_bytes() for p in sorted(paths))).hexdigest()


def require_checks():
    receipt=json.loads((ROOT/'.private/check-admission-portable.json').read_text())
    if receipt.get('inputs_sha256')!=inputs_digest() or receipt.get('pipeline_sha256')!=pipeline_digest():
        raise RuntimeError('make check receipt is missing or stale for current source')
    require_binary('zec_l2g_scanner')
    require_binary('solver_runner')
    return receipt


def require_oracle():
    from tools.qualify import campaign_identity
    folder=ROOT/'results/qualification'
    if json.loads((folder/'identity.json').read_text())['sha256']!=campaign_identity():
        raise RuntimeError('oracle qualification is stale')
    manifest=json.loads((folder/'manifest.json').read_text())
    verify_files(folder,manifest['files'])
    oracle=json.loads((folder/'oracle.json').read_text())
    if oracle['failures'] or not oracle['configurations']['r4_full']['passed'] or any(v['failed'] for v in oracle['configurations'].values()):
        raise RuntimeError('independent oracle prerequisite failed')
    return hashlib.sha256((folder/'manifest.json').read_bytes()).hexdigest()


def verify_files(folder,files):
    base=Path(folder).resolve()
    for name,digest in files.items():
        path=(base/name).resolve()
        if Path(name).is_absolute() or not path.is_relative_to(base) or path==base:
            raise RuntimeError('qualification manifest escaped its directory')
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise RuntimeError('qualification manifest failed')


def active_engine():
    """A missing or stale local policy always falls back to the verified CDCL path."""
    path=ROOT/'.private/scanner_policy.json'
    if not path.exists():return 'cdcl'
    policy=json.loads(path.read_text())
    binary,digest=require_binary('zec_l2g_scanner')
    if policy.get('binary_sha256')!=digest or policy.get('inputs_sha256')!=inputs_digest():return 'cdcl'
    report=(ROOT/policy['report']).resolve()
    if not report.is_relative_to((ROOT/'results/nightly').resolve()):raise ValueError('policy report escaped evidence directory')
    if hashlib.sha256(report.read_bytes()).hexdigest()!=policy['report_sha256']:raise ValueError('policy evidence corrupted')
    value=json.loads(report.read_text())
    if value.get('promoted') is not True or value.get('candidate')!='enumerate':raise ValueError('invalid promotion decision')
    require_checks();require_oracle()
    return 'enumerate'
