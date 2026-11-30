"""Translate COST259 zero total downlink interference and verify in original cell space."""
from collections import defaultdict
from decimal import Decimal
from itertools import combinations
import json

from .sources import DEFAULT_CACHE, HERE, SOURCES, load


def carrier_layout(src):
    ids = sorted(src.cells)
    slots = {cell: [] for cell in ids}
    count = 0
    for cell in ids:
        slots[cell] = list(range(count, count + src.cells[cell][1]))
        count += len(slots[cell])
    return slots


class SourceOracle:
    def __init__(self, source, label='unlabelled', group=None):
        self.source, self.label, self.group = source, label, group
        self.slots = carrier_layout(source)
        self.total = sum(map(len, self.slots.values()))
        sites = defaultdict(list)
        for i, (site, _, _, _) in source.cells.items():
            sites[site].append(i)
        self.sites = list(sites.values())

    def _bind(self, channels):
        if type(channels) not in (list, tuple) or len(channels) != self.total:
            raise ValueError('Incomplete assignment')
        src = self.source
        cells = {}
        for i, indexes in self.slots.items():
            blocked = src.cells[i][2]
            row = tuple(channels[k] for k in indexes)
            for j, ch in enumerate(row):
                if type(ch) is not int or ch not in src.channels or ch in blocked:
                    raise ValueError('Unassigned or blocked channel')
                if ch != src.fixed.get((i, j), ch):
                    raise ValueError('Fixed initial assignment violated')
            cells[i] = row
        return cells

    def assess(self, channels, *, zero_only=False):
        """Check every hard rule, then sum the source's directed nonnegative DA terms."""
        rows = self._bind(channels)
        src = self.source
        for i, values in rows.items():
            separation = src.relations.get((i, i), (None, False, ()))[0]
            if separation is None:
                local = src.cells[i][3]
                separation = src.cocell if local is None else local
            if any(abs(a - b) < separation for a, b in combinations(values, 2)):
                raise ValueError('Co-cell separation violated')
        for same_site in self.sites:
            for a, b in combinations(same_site, 2):
                ab = src.relations.get((a, b), (None, False, ()))[0]
                ba = src.relations.get((b, a), (None, False, ()))[0]
                if ab is None or ba is None:
                    if any(abs(x - y) < src.cosite for x in rows[a] for y in rows[b]):
                        raise ValueError('Co-site separation violated')
        total = Decimal(0)
        for (a, b), (separation, handover, weights) in src.relations.items():
            if a == b:
                if handover or weights:
                    raise ValueError('Unsupported diagonal interference or handover')
                continue
            for i, x in enumerate(rows[a]):
                for j, y in enumerate(rows[b]):
                    gap = abs(x - y)
                    hard = separation
                    if hard is None and handover:
                        hard = src.handover[2 * int(i != 0) + int(j != 0)]
                    if hard is not None and gap < hard:
                        raise ValueError('Directed minimum separation violated')
                    if gap < len(weights):
                        cost = weights[gap]
                        if cost > src.maximum:
                            raise ValueError('Maximum tolerable interference exceeded')
                        if zero_only and cost:
                            raise ValueError('Nonzero interference')
                        total += cost
        return total

    def verify(self, channels):
        self.assess(channels, zero_only=True)
        return 0


def _distance_rules(u, v, floor, co, adjacent):
    if co:
        floor = max(floor, 1)
    if adjacent and floor >= 1:
        floor = max(floor, 2)
        adjacent = False
    if floor:
        yield [u, v, 'gt', floor - 1]
    if adjacent:
        yield [u, v, 'ne', 1]


def domain_rows(src, slots):
    for cell, row in slots.items():
        base = sorted(src.channels - src.cells[cell][2])
        for j in range(len(row)):
            value = src.fixed.get((cell, j))
            yield base.copy() if value is None else ([value] if value in base else [])


def distance_rules(src, slots):
    sites = defaultdict(list)
    pairs = set()
    for cell, row in slots.items():
        site, demand, blocked, local = src.cells[cell]
        sites[site].append(cell)
        override, handover, weights = src.relations.get((cell, cell), (None, False, ()))
        if handover or weights:
            raise ValueError('Unsupported diagonal interference or handover')
        within = src.cocell if local is None else local
        within = override if override is not None else within
        if within:
            yield from ([u, v, 'gt', within - 1] for u, v in combinations(row, 2))
    for cells in sites.values():
        pairs.update(combinations(sorted(cells), 2))
    pairs.update((min(a, b), max(a, b)) for a, b in src.relations if a != b)
    for a, b in sorted(pairs):
        forward = src.relations.get((a, b), (None, False, ()))
        backward = src.relations.get((b, a), (None, False, ()))
        cosite = src.cosite if src.cells[a][0] == src.cells[b][0] else 0
        co = any(weights and weights[0] > 0 for _, _, weights in (forward, backward))
        adj = any(len(weights) == 2 and weights[1] > 0 for _, _, weights in (forward, backward))
        for i, u in enumerate(slots[a]):
            for j, v in enumerate(slots[b]):
                floors = []
                for (override, handover, _), bcch_roles in ((forward, (i > 0, j > 0)), (backward, (j > 0, i > 0))):
                    if override is not None:
                        floors.append(override)
                    else:
                        left_tch, right_tch = bcch_roles
                        floor = src.handover[2 * left_tch + right_tch] if handover else 0
                        floors.append(max(cosite, floor))
                yield from _distance_rules(u, v, max(floors), co, adj)


def compile_case(src):
    slots = carrier_layout(src)
    domains = list(domain_rows(src, slots))
    rules = list(distance_rules(src, slots))
    return {'domains': domains, 'rules': rules, 'prior': [d[0] if d else 0 for d in domains], 'max_retunes': len(domains)}


def check(case, channels):
    if type(channels) not in (list, tuple) or len(channels) != len(case['domains']):
        raise ValueError('Expected one frequency per carrier')
    if any(type(ch) is not int or ch not in domain for ch, domain in zip(channels, case['domains'], strict=True)):
        raise ValueError('Invalid frequency domain')
    for u, v, op, threshold in case['rules']:
        gap = abs(channels[u] - channels[v])
        if op not in ('gt', 'ne') or (op == 'gt' and gap <= threshold) or (op == 'ne' and gap == threshold):
            raise ValueError('Invalid frequency separation')
    return 0


def solver_input(case):
    return {k: case[k] for k in ('domains', 'rules', 'prior', 'max_retunes')}


def build_cases(cache=DEFAULT_CACHE, split='confirmation'):
    if split not in ('confirmation', 'development'):
        raise ValueError('Use development or confirmation')
    manifest = json.loads((HERE / 'census.json').read_text())
    for name, entry in manifest['scenarios'].items():
        if entry['split'] != split or entry['label'] != 'witnessed':
            continue
        src = load(cache, name)
        yield {'id': name, **compile_case(src)}, SourceOracle(src, entry['label'], SOURCES[name]['group'])
