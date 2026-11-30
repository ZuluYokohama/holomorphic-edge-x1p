"""Recompute source-only admission without invoking any planning engine."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import benchmark as model
from .sources import DEFAULT_CACHE, SOURCES, fetch, load, plan, raw


def packed_layout(n, m, labels, words):
    """Exact malloc payload counts for current Linux x86-64 frequency_shift ABI, excluding Python objects."""
    ffi = 4 * (2 * n + 1 + labels) + 16 * m
    allocations = [8 * words * n] * 2 + [4 * n] * 5 + [16 * n, 16 * labels, 40 * m, 8 * m, 2 * m]
    native = 0
    for size in allocations:
        native = (native + 15) // 16 * 16 + size
    return ffi + native


def preflight(src, witnesses):
    slots = model.carrier_layout(src)
    domains = list(model.domain_rows(src, slots))
    n, labels = len(domains), sum(map(len, domains))
    words = (max(src.channels) - min(src.channels)) // 64 + 1
    base = {'domains': domains, 'prior': [d[0] if d else 0 for d in domains], 'max_retunes': n, 'rules': []}
    wire = len(json.dumps(base, separators=(',', ':'), sort_keys=True).encode())
    counts = Counter()
    positive_names = list(witnesses)
    for u, v, op, t in model.distance_rules(src, slots):
        # Count the compact JSON bytes incrementally without materializing the expanded graph.
        wire += len(f'[{u},{v},"{op}",{t}]') + 1
        counts[op] += 1
        for name in positive_names:
            assignment = witnesses[name]
            gap = abs(assignment[u] - assignment[v])
            if (op == 'ne' and gap == t) or (op == 'gt' and gap <= t):
                raise ValueError('Independent source witness rejected by compiled rule')
    for assignment in witnesses.values():
        if any(v not in d for v, d in zip(assignment, domains, strict=True)):
            raise ValueError('Independent source witness rejected by compiled domain')
    m = sum(counts.values())
    return {'rule_counts': dict(counts), 'compact_payload_bytes': wire - int(m != 0), 'domain_entries': labels,
            'max_domain_size': max(map(len, domains)), 'shift_ffi_plus_arena_bytes_x86_64': packed_layout(n, m, labels, words)}


def scan(name, cache):
    rec = SOURCES[name]
    src = load(cache, name)
    oracle = model.SourceOracle(src)
    plans, positives = {}, {}
    for path, digest in rec['plans'].items():
        try:
            identifier, assignment = plan(raw(cache, path, digest))
            if identifier.lower() != src.identifier.lower():
                raise ValueError('Scenario identifier mismatch')
            flat = []
            for i, slots in oracle.slots.items():
                values = [ch for ch, _ in assignment.get(i, ())]
                if len(values) != len(slots) or None in values:
                    raise ValueError('Incomplete or mismatched carrier assignment')
                flat.extend(values)
            score = oracle.assess(flat)
            row = {'status': 'positive_cost' if score else 'zero_cost', 'raw_downlink_interference': str(score)}
            if not score:
                positives[path] = flat
                row['assignment_sha256'] = sha256(' '.join(map(str, flat)).encode()).hexdigest()
        except ValueError as failure:
            row = {'status': 'invalid_or_incomplete', 'reason': str(failure)}
        plans[path] = row
    result = {'group': rec['group'], 'split': 'development' if name == 'TINY' else 'confirmation',
              'label': 'witnessed' if positives else 'no_verified_zero_witness', 'carriers': oracle.total,
              'cells': len(src.cells), 'sites': len(oracle.sites), 'directed_rows': len(src.relations),
              'fixed_channels': len(src.fixed), 'plans': plans}
    if positives:
        result['preflight'] = preflight(src, positives)
    return result


def census(cache=DEFAULT_CACHE):
    return {'scenarios': {name: scan(name, cache) for name in SOURCES}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=DEFAULT_CACHE)
    parser.add_argument('--fetch', action='store_true')
    args = parser.parse_args()
    if args.fetch:
        fetch(args.cache)
    print(json.dumps(census(args.cache), sort_keys=True, indent=2))
