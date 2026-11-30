"""Compile and independently validate COST 259 positive-interference threshold requests."""
from collections import defaultdict
from itertools import combinations
import json

from . import benchmark as zero
from .sources import DEFAULT_CACHE, HERE, SOURCES, load, plan, raw

DEVELOPMENT = ('SIEMENS1', 'SIEMENS2', 'SIEMENS3', 'SIEMENS4')
CONFIRMATION = ('SWISSCOM', 'K')
MANIFEST = HERE / 'weighted-census.json'
LIMIT = 2**63 - 1
FIELDS = ('domains', 'rules', 'costs', 'budget')


def decimal_scale(weights):
    """Minimal power-of-ten denominator for the finite decimals, independent of context."""
    places = 0
    for value in weights:
        if not value:
            continue
        digits = value.as_tuple()
        fraction = max(0, -digits.exponent)
        for digit in reversed(digits.digits):
            if digit or not fraction:
                break
            fraction -= 1
        places = max(places, fraction)
    return 10**places


def units(value, scale):
    n, d = value.as_integer_ratio()
    result, remainder = divmod(n * scale, d)
    if remainder:
        raise ValueError('Rating is not representable at the frozen scale')
    return result


def decimal_text(number, scale):
    whole, fraction = divmod(number, scale)
    if not fraction:
        return str(whole)
    return (str(whole) + '.' + str(fraction).zfill(len(str(scale)) - 1)).rstrip('0')


def scales(src):
    values = {w for _, _, weights in src.relations.values() for w in weights}
    return decimal_scale(values), decimal_scale(w for w in values if w >= src.significant)


def _source_hard_rows(src, slots):
    """Canonical pairs and their original directional records, including implicit co-sites."""
    by_site = defaultdict(list)
    for a in slots:
        by_site[src.cells[a][0]].append(a)
    pairs = {(min(a, b), max(a, b)) for a, b in src.relations if a != b}
    for cells in by_site.values():
        pairs.update(combinations(sorted(cells), 2))
    empty = (None, False, ())
    for a, b in sorted(pairs):
        yield a, b, src.relations.get((a, b), empty), src.relations.get((b, a), empty)


def compile_case(src, budget, scale=None):
    if type(budget) is not int or not 0 <= budget <= LIMIT:
        raise OverflowError('Budget exceeds signed 64-bit input range')
    if scale is None:
        _, scale = scales(src)
    slots = zero.carrier_layout(src)
    domains = list(zero.domain_rows(src, slots))
    rules, costs = [], []
    for a, row in slots.items():
        override, handover, weights = src.relations.get((a, a), (None, False, ()))
        if handover or weights:
            raise ValueError('Unsupported self-cell handover or interference annotation')
        local = src.cells[a][3]
        floor = override if override is not None else (local if local is not None else src.cocell)
        if floor:
            rules.extend([u, v, 'gt', floor - 1] for u, v in combinations(row, 2))
    coefficient_total = 0
    for a, b, forward, backward in _source_hard_rows(src, slots):
        weights = [0, 0]
        tolerable_floor = 0
        for _, _, ratings in (forward, backward):
            for gap, value in enumerate(ratings):
                if value > src.maximum:
                    tolerable_floor = max(tolerable_floor, gap + 1)
                if value >= src.significant:
                    weights[gap] += units(value, scale)
        co_site = src.cosite if src.cells[a][0] == src.cells[b][0] else 0
        for i, u in enumerate(slots[a]):
            for j, v in enumerate(slots[b]):
                floor = tolerable_floor
                for (override, handover, _), roles in ((forward, (i > 0, j > 0)), (backward, (j > 0, i > 0))):
                    if override is not None:
                        directed = override
                    else:
                        directed = max(co_site, src.handover[2 * roles[0] + roles[1]] if handover else 0)
                    floor = max(floor, directed)
                if floor:
                    rules.append([u, v, 'gt', floor - 1])
                if weights[0] or weights[1]:
                    costs.append([u, v, weights[0], weights[1]])
                    coefficient_total += weights[0] + weights[1]
    if coefficient_total > LIMIT:
        raise OverflowError('Full objective coefficient sum exceeds signed 64-bit control range')
    return {'domains': domains, 'rules': rules, 'costs': costs, 'budget': budget}


def check(case, channels):
    if type(channels) not in (tuple, list) or len(channels) != len(case['domains']):
        raise ValueError('Expected one frequency per carrier')
    if any(type(x) is not int or x not in d for x, d in zip(channels, case['domains'], strict=True)):
        raise ValueError('Frequency outside candidate domain')
    for u, v, op, bound in case['rules']:
        gap = abs(channels[u] - channels[v])
        if (op not in ('gt', 'eq', 'ne') or (op == 'gt' and gap <= bound)
                or (op == 'eq' and gap != bound) or (op == 'ne' and gap == bound)):
            raise ValueError('Hard channel-separation rule violated')
    total = 0
    for u, v, co, adjacent in case['costs']:
        gap = abs(channels[u] - channels[v])
        if gap == 0:
            total += co
        elif gap == 1:
            total += adjacent
    if total > case['budget']:
        raise ValueError('Interference budget exceeded')
    return total


class SourceOracle:
    """Re-evaluate the original, directed cell rows in original carrier order."""

    def __init__(self, src, budget=None, group=None):
        self.src = src
        self.budget, self.group = budget, group
        self.label = 'witnessed' if budget is not None else 'reference_audit'
        self._binding = zero.SourceOracle(src)
        self.raw_scale, self.scale = scales(src)
        weights = {w for _, _, row in src.relations.values() for w in row}
        self._units = {w: (units(w, self.raw_scale), units(w, self.scale) if w >= src.significant else 0) for w in weights}

    def source_costs(self, channels):
        src = self.src
        rows = self._binding._bind(channels)
        for a, ch in rows.items():
            explicit = src.relations.get((a, a), (None, False, ()))[0]
            local = src.cells[a][3]
            sep = src.cocell if local is None else local
            sep = sep if explicit is None else explicit
            if any(abs(x - y) < sep for x, y in combinations(ch, 2)):
                raise ValueError('Co-cell separation violated')
        for colocated in self._binding.sites:
            for a, b in combinations(colocated, 2):
                protected = any(src.relations.get(pair, (None,))[0] is None for pair in ((a, b), (b, a)))
                if protected and any(abs(x - y) < src.cosite for x in rows[a] for y in rows[b]):
                    raise ValueError('Co-site separation violated')
        raw_total = filtered_total = 0
        for (a, b), (override, handover, ratings) in src.relations.items():
            if a == b:
                if handover or ratings:
                    raise ValueError('Unsupported self-cell handover or interference annotation')
                continue
            for i, x in enumerate(rows[a]):
                for j, y in enumerate(rows[b]):
                    gap = abs(x - y)
                    if override is not None and gap < override:
                        raise ValueError('Explicit directed separation violated')
                    if override is None and handover and gap < src.handover[2 * bool(i) + bool(j)]:
                        raise ValueError('Directed BCCH/TCH handover violated')
                    if gap < len(ratings):
                        if any(value > src.maximum for value in ratings[gap:]):
                            raise ValueError('Intolerable interference separation violated')
                        raw_cost, filtered_cost = self._units[ratings[gap]]
                        raw_total += raw_cost
                        filtered_total += filtered_cost
        return raw_total, filtered_total

    def verify(self, channels):
        _, filtered = self.source_costs(channels)
        if self.budget is None or filtered > self.budget:
            raise ValueError('Published interference target exceeded or unavailable')
        return filtered


def solver_input(case):
    return {name: case[name] for name in FIELDS}


def load_case(name, cache=DEFAULT_CACHE):
    rec = json.loads(MANIFEST.read_text())['networks'][name]
    src = load(cache, name)
    oracle = SourceOracle(src, rec['best_verified_units'], rec['group'])
    if oracle.scale != rec['scale'] or oracle.raw_scale != rec['raw_scale']:
        raise ValueError('Source scale changed')
    return {'id': name, **compile_case(src, oracle.budget, oracle.scale)}, oracle


def build_cases(cache=DEFAULT_CACHE, split='development'):
    if split not in ('development', 'confirmation'):
        raise ValueError('Expected development or confirmation')
    for name in DEVELOPMENT if split == 'development' else CONFIRMATION:
        yield load_case(name, cache)
