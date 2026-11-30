"""Build the positive-cost source inventory using historical plans only."""
import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from . import weighted
from .sources import DEFAULT_CACHE, HERE, SOURCES, fetch, load, plan, raw


def scan(name, cache):
    rec = SOURCES[name]
    src = load(cache, name)
    oracle = weighted.SourceOracle(src)
    slots = oracle._binding.slots
    records, accepted = {}, []
    for filename, digest in rec['plans'].items():
        try:
            identifier, assignment = plan(raw(cache, filename, digest))
            if identifier.lower() != src.identifier.lower():
                raise ValueError('Reference scenario ID differs')
            flat = []
            for i, indexes in slots.items():
                row = assignment.get(i, ())
                if len(row) != len(indexes):
                    raise ValueError('Incomplete or mismatched carrier count')
                flat.extend(v for v, _ in row)
            raw_total, filtered = oracle.source_costs(flat)
            accepted.append((filtered, filename, flat))
            records[filename] = {'sha256': digest, 'status': 'complete', 'raw_units': raw_total, 'filtered_units': filtered,
                                 'raw_score': weighted.decimal_text(raw_total, oracle.raw_scale),
                                 'filtered_score': weighted.decimal_text(filtered, oracle.scale),
                                 'assignment_sha256': sha256(' '.join(map(str, flat)).encode()).hexdigest()}
        except ValueError as failure:
            records[filename] = {'sha256': digest, 'status': 'invalid_or_incomplete', 'reason': str(failure)}
    accepted.sort(key=lambda row: (row[0], row[1]))
    if not accepted:
        raise ValueError('No independently verifiable historical assignment')
    best = accepted[0][0]
    if best <= 0:
        raise ValueError('Expected a strictly positive published threshold')
    compiled = weighted.compile_case(src, best, oracle.scale)
    for expected, filename, historical in accepted:
        # Recheck the normalized score without forcing worse historical plans to meet the best budget.
        if weighted.check({**compiled, 'budget': expected}, historical) != expected:
            raise ValueError(f'Compiled score differs for {filename}')
    earlier = json.loads((HERE / 'census.json').read_text())['scenarios'][name]['plans']
    for path, row in records.items():
        older = earlier[path]
        if ('raw_downlink_interference' in older) != (row['status'] == 'complete'):
            raise ValueError('Source validity differs from previous raw audit')
        if row['status'] == 'complete' and Decimal(row['raw_score']) != Decimal(older['raw_downlink_interference']):
            raise ValueError('Exact raw arithmetic differs from previous raw audit')
    weights = compiled['costs']
    return {'group': rec['group'], 'split': 'development' if name in weighted.DEVELOPMENT else 'confirmation',
            'scenario_sha256': rec['sha256'], 'carriers': len(compiled['domains']), 'cells': len(src.cells),
            'site_ids': len({v[0] for v in src.cells.values()}), 'fixed_channels': len(src.fixed),
            'significance': str(src.significant), 'max_tolerable': str(src.maximum),
            'domain_entries': sum(map(len, compiled['domains'])), 'hard_rules': len(compiled['rules']),
            'cost_pairs': len(weights), 'sum_coefficients': sum(a+b for _,_,a,b in weights),
            'sum_max_pair_coefficients': sum(max(a,b) for _,_,a,b in weights),
            'scale': oracle.scale, 'raw_scale': oracle.raw_scale, 'best_verified_units': best,
            'lower_median_verified_units': accepted[(len(accepted)-1)//2][0],
            'source_references': records}


def census(cache=DEFAULT_CACHE):
    return {'version': 'cost259-positive-v1', 'objective': 'directed DA at or above source significance; no quantization',
            'networks': {n: scan(n, cache) for n in weighted.DEVELOPMENT + weighted.CONFIRMATION}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=DEFAULT_CACHE)
    parser.add_argument('--fetch', action='store_true')
    args = parser.parse_args()
    if args.fetch:
        fetch(args.cache)
    print(json.dumps(census(args.cache), indent=2, sort_keys=True))
