"""Source-only admission of historical FCC post-auction clearance regions."""
from collections import Counter, defaultdict
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import argparse
import json
import re
import subprocess
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from experiments.frequency_repack import benchmark as b
from experiments.frequency_repack_historical import benchmark as h
from experiments.frequency_repack_historical.sources import DEFAULT_CACHE, phase_records, get, fetch as fetch_original

HERE = Path(__file__).resolve().parent
URL = 'https://docs.fcc.gov/public/attachments/DA-17-314A2.pdf'
PDF_SHA = '620e009cec06ee83e7ad3e603d7b370804e373bf04a079c033b91d7e6313c7ed'
PDF = Path.home() / '.cache/nw-engine-pro/independent-radio-sources/DA-17-314A2.pdf'


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()


def pin_ids(ids):
    return sha256(canonical(sorted(ids))).hexdigest()


def winners(path, fetch=False):
    path = Path(path)
    if fetch and not path.exists():
        data = urlopen(URL, timeout=45).read()
        if sha256(data).hexdigest() != PDF_SHA:
            raise ValueError('Unexpected FCC appendix')
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).replace(path)
    if sha256(path.read_bytes()).hexdigest() != PDF_SHA:
        raise ValueError('Winning-bids attachment has changed')
    lines = subprocess.check_output(['pdftotext', '-layout', str(path), '-'], text=True).splitlines()
    records = {}
    for line in lines:
        row = re.match(r'^\s*\S+\s+(\d+)\s+.*?\s(Go off-air|Move to (?:Low|High)-VHF)\s+\$', line)
        if row:
            facility = int(row.group(1))
            if facility in records:
                raise ValueError('Duplicate winning facility')
            records[facility] = row.group(2)
    if len(records) != 175 or Counter(records.values())['Go off-air'] != 145:
        raise ValueError('Incomplete Appendix A extraction')
    return records


def halo(source, stations):
    result = set(stations)
    for s in stations:
        result.update(source.graph.get(s, ()))
    return result


def components(nodes, neighbors):
    unseen = set(nodes)
    while unseen:
        pending = [min(unseen)]
        unseen.remove(pending[0])
        group = set(pending)
        while pending:
            extra = set(neighbors(pending.pop())) & unseen
            group.update(extra)
            unseen.difference_update(extra)
            pending.extend(extra)
        yield group


def distance_structure(domains, forbidden):
    """Count relations which distinguish channel pairs at the same absolute gap."""
    by_pair = defaultdict(set)
    for u, x, v, y in forbidden:
        by_pair[u, v].add((x, y))
    mixed = sum(
        bool({abs(x-y) for x,y in exclusions} &
             {abs(x-y) for x in domains[u] for y in domains[v] if (x,y) not in exclusions})
        for (u,v), exclusions in by_pair.items())
    return dict(binary_pairs=len(by_pair), channel_specific_pairs=mixed,
                distance_only_pairs=len(by_pair)-mixed)


def audit(cache=DEFAULT_CACHE, appendix=PDF):
    outcomes = winners(appendix)
    original, tech, old = h._inventory(cache)
    earlier_one = {s for _, stations, *_ in b._regions(original) for s in stations}
    earlier_two = {s for row in old['selected'].values() for s in row['stations']}
    earlier = earlier_one | earlier_two
    old_boundary = halo(original, earlier)
    blocked = halo(original, old_boundary)
    # Reconstruct separately radiating facilities at the final plan. A station
    # continuing programming on a host uses the host's already modeled RF assignment.
    off = {s for s,option in outcomes.items() if option == 'Go off-air'}
    overlap = off.intersection(original.prior)
    if overlap:
        raise ValueError('Off-air winner also has a final independent assignment')
    domains = {s:(frozenset() if s in off else d) for s,d in original.domains.items()}
    source = replace(original, domains=domains)
    before = b._eligible(original)
    eligible = b._eligible(source)
    phases = phase_records(get(cache, 'Phase_Assignment_Closing_PN.csv'))
    previous_states = set(old['selected'])
    counts = Counter()
    omitted = defaultdict(list)
    retained = set()
    for s,(pre,post,state) in sorted(tech.items()):
        if s not in original.domains: reason = 'missing_original_domain'
        elif s in phases and phases[s][:2] != (pre,post): reason = 'phase_assignment_disagreement'
        elif not 14 <= pre <= 51 or pre == 37 or post not in b.UHF: reason = 'outside_uhf_scope'
        elif state in previous_states: reason = 'historical_study_state'
        elif s in blocked: reason = 'closed_footprint_overlaps_previous'
        elif s not in eligible: reason = 'reference_incompatible_with_unresolved_exterior'
        else:
            retained.add(s)
            continue
        counts[reason] += 1
        omitted[reason].append(s)
    # Nodes with shared boundary protection stay in a single request. Proximity
    # comes from all original physical edges, including now-retired facilities.
    groups = list(components(retained, lambda s: halo(original, halo(original, {s}))))
    physical = {}
    for group in components(original.domains, lambda s: original.graph.get(s, ())):
        for s in group: physical[s] = group
    details = []
    data = []
    for group in groups:
        ids = sorted(group)
        forced = sum(tech[s][0] > 36 for s in ids)
        states = sorted({tech[s][2] for s in ids})
        footprint = halo(original, ids)
        if footprint & old_boundary: raise ValueError('Original one-hop boundary overlaps previous campaign')
        status = 'admitted' if len(ids) >= 3 and forced else 'below_three_or_no_mandatory_exit'
        whole = physical[ids[0]]
        entire_new = not bool(whole & earlier)
        row = dict(states=states, mutable=len(ids), core_sha256=pin_ids(ids), footprint=len(footprint),
                   footprint_sha256=pin_ids(footprint), forced_exits=forced, status=status,
                   physical_connected_component=len(whole), whole_component_unseen=entire_new,
                   old_core_or_boundary_overlap=0, new_with_exit_evidence=len(group-before),
                   excluded_previous_mutables_in_entire_physical_component=len(whole & earlier),
                   explicit_off_air_boundary=len(footprint&off))
        if status == 'admitted':
            allowed,pairs,published = b._compile_region(source,ids)
            prior = tuple(tech[s][0] for s in ids)
            region = replace(b.RegionOracle.from_source(source,ids),prior=prior)
            cap = sum(c != old_ch for c,old_ch in zip(published,prior,strict=True))
            check = h.HistoricalOracle(b.Oracle(region,{},cap),tuple(published),True)
            check.check_source_label()
            key='fcc-exit-'+row['core_sha256'][:12]
            request=dict(id=key,stations=ids,prior=list(prior),domains=[sorted(d) for d in allowed],
                         forbidden=[list(t) for t in pairs],max_retunes=cap)
            if b.check(request,published) != cap: raise ValueError('Certificate failed normalized FCC checker')
            row.update(id=key, cap=cap, domain_entries=sum(map(len,allowed)), forbidden_tuples=len(pairs),
                       request_sha256=sha256(canonical(solver_input(request))).hexdigest(),
                       historical_certificate_sha256=pin_sequence(published),
                       relation_structure=distance_structure(allowed,pairs))
            data.append((request,check))
        details.append(row)
    details.sort(key=lambda r:(r['states'],r['core_sha256']))
    admitted_footprints = [halo(original,request['stations']) for request,_ in data]
    if any(a & b for i,a in enumerate(admitted_footprints) for b in admitted_footprints[i+1:]):
        raise ValueError('Admitted cases share an original RF boundary')
    strict_old = defaultdict(set)
    for s in tech:
        pre,post,state = tech[s]
        if state in previous_states or s not in before or not 14<=pre<=51 or pre==37 or post not in b.UHF: continue
        if s in phases and phases[s][:2] != (pre,post):continue
        if s not in old_boundary:strict_old[state].add(s)
    comparison = {}
    for state,ids in strict_old.items():
        if len(ids)>=3 and any(tech[s][0]>36 for s in ids):
            comparison[state]={'mutable':len(ids),'shared_old_boundary':len(halo(original,ids)&old_boundary),
                'strict_mutable':len(ids-blocked),'strict_forced':sum(tech[s][0]>36 for s in ids-blocked)}
    census=dict(official_file_sha256=PDF_SHA, earlier_source_sha256=old['source_pins'],
                source_only=True, winner_options=dict(Counter(outcomes.values())), old_mutable=len(earlier),
                before_exit_evidence=comparison, previous_footprint=len(old_boundary),
                previous_selection_sha256=pin_ids(earlier), previous_footprint_sha256=pin_ids(old_boundary),
                excluded=dict(sorted(counts.items())), excluded_facility_sets={k:pin_ids(v) for k,v in sorted(omitted.items())},
                retained_before_group_admission=len(retained), groups=details)
    return census, data


def pin_sequence(values):
    return sha256(canonical(list(values))).hexdigest()


def build_cases(cache=DEFAULT_CACHE, appendix=PDF):
    """Return the frozen source cohort and recorder-only original-source verifiers."""
    census, records = audit(cache, appendix)
    expected = json.loads((HERE/'fcc-census.json').read_bytes())
    if census != expected:
        raise ValueError('Source admission differs from the frozen census')
    return records


check = b.check
def solver_input(case):
    """Project exactly the shared solver fields; identifiers stay with the recorder."""
    return {
        'stations': list(range(len(case['stations']))),
        'domains': case['domains'],
        'prior': case['prior'],
        'forbidden': case['forbidden'],
        'max_retunes': case['max_retunes'],
    }


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--fetch',action='store_true')
    a=ap.parse_args()
    if a.fetch:
        fetch_original(DEFAULT_CACHE)
        winners(PDF,True)
    census,_=audit()
    print(json.dumps(census,sort_keys=True,indent=2))
