"""Deterministic source-to-case transformation and source-level FCC checker."""
import argparse
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from .sources import DEFAULT_CACHE, fetch, load


HERE = Path(__file__).resolve().parent
PROTOCOL = json.loads((HERE / "protocol.json").read_text())
UHF = frozenset(range(14, 37))


@lru_cache(maxsize=40000)
def rank(*key):
    value = "/".join(map(str, (PROTOCOL["selection_seed"], *key)))
    return sha256(value.encode()).digest()


def _row_ids(source, stations):
    return sorted({i for s in stations for i in source.incident.get(s, ())})


def _outside_possible(source, station, channel):
    if station in source.prior:
        return source.prior[station] == channel
    return channel in source.domains[station]


def _eligible(source):
    """Only include stations whose published plan is safe with unknown exterior channels."""
    eligible = {s for s, ch in source.prior.items() if ch in UHF}
    for left, ch, adj, peers in source.rows:
        if left not in source.prior and ch in source.domains[left]:
            eligible.difference_update(v for v in peers if source.prior.get(v) == adj)
        elif source.prior.get(left) == ch and any(
            v not in source.prior and adj in source.domains[v] for v in peers
        ):
            eligible.discard(left)
    return eligible


def _compile_region(source, stations):
    index = {station: i for i, station in enumerate(stations)}
    domains = [set(source.domains[s] & UHF) for s in stations]
    pairs = set()
    for row_id in _row_ids(source, stations):
        left, ch, adj, peers = source.rows[row_id]
        u = index.get(left)
        for right in peers:
            v = index.get(right)
            if u is not None and v is not None:
                if u < v:
                    pairs.add((u, ch, v, adj))
                else:
                    pairs.add((v, adj, u, ch))
            elif u is not None and _outside_possible(source, right, adj):
                domains[u].discard(ch)
            elif v is not None and _outside_possible(source, left, ch):
                domains[v].discard(adj)
    pairs = sorted(t for t in pairs if t[1] in domains[t[0]] and t[3] in domains[t[2]])
    prior = [source.prior[s] for s in stations]
    if any(c not in d for c, d in zip(prior, domains)):
        raise ValueError("A core's published plan violates its protected boundary")
    return domains, pairs, prior


def _events(stations, domains, pairs, prior):
    counts = Counter(prior)
    withdraw = min(counts, key=lambda c: (-counts[c], rank("withdraw", c)))
    forced = counts[withdraw]
    vacant = UHF - set(counts)
    shortlist = set(counts)
    if vacant:
        alternate = min(vacant, key=lambda c: (-sum(c in d for d in domains), rank("spare", c)))
        shortlist.add(alternate)
    blockers = defaultdict(set)
    for u, c, v, d in pairs:
        if c != prior[u] and d == prior[v]:
            blockers[u, c].add(v)
        if d != prior[v] and c == prior[u]:
            blockers[v, d].add(u)
    if not blockers:
        return None
    u, channel = min(blockers, key=lambda x: (-len(blockers[x]), rank("move", stations[x[0]], x[1])))
    lower = 1 + len(blockers[u, channel])
    return [
        ({"withdraw": withdraw}, forced),
        ({"withdraw": withdraw, "shortlist": sorted(shortlist)}, forced + 2),
        ({"move": [stations[u], channel]}, lower),
        ({"move": [stations[u], channel]}, lower - 1),
    ]


def _spectrum(event, station, channel):
    if channel not in UHF or channel == event.get("withdraw"):
        return False
    if "shortlist" in event and channel not in event["shortlist"]:
        return False
    return "move" not in event or event["move"][0] != station or event["move"][1] == channel


def _regions(source):
    eligible = _eligible(source)
    centers = sorted(eligible, key=lambda s: rank("center", s))
    halo_used = set()
    for region, needed in enumerate(PROTOCOL["region_sizes"]):
        # No two experimental cores share a station or an exterior interference neighbor.
        available = {s for s in eligible if s not in halo_used and
                     not halo_used.intersection(source.graph.get(s, ()))}
        for center in centers:
            if center not in available:
                continue
            core, seen, frontier = [], {center}, deque([center])
            while frontier and len(core) < needed:
                s = frontier.popleft()
                core.append(s)
                nxt = set(source.graph.get(s, ())) & available - seen
                frontier.extend(sorted(nxt, key=lambda x: rank("neighbor", x)))
                seen.update(nxt)
            if len(core) != needed:
                continue
            core.sort()
            domains, pairs, prior = _compile_region(source, core)
            events = _events(core, domains, pairs, prior)
            if events is None:
                continue
            halo_used.update(core)
            for s in core:
                halo_used.update(source.graph.get(s, ()))
            yield region, core, domains, pairs, prior, events
            break
        else:
            raise ValueError(f"Could not construct region {region} of size {needed} under the frozen rule")


def _shape(channels, size):
    if not isinstance(channels, (list, tuple)) or len(channels) != size:
        raise ValueError("One channel per station is required")
    if any(type(c) is not int for c in channels):
        raise ValueError("A channel must be an integer")


def check(case, channels):
    """Direct check of the candidate-facing normalized request."""
    _shape(channels, len(case["stations"]))
    if any(c not in d for c, d in zip(channels, case["domains"])):
        raise ValueError("Channel outside request domain")
    if any(channels[u] == c and channels[v] == d for u, c, v, d in case["forbidden"]):
        raise ValueError("Forbidden channel pair")
    cost = sum(a != b for a, b in zip(channels, case["prior"]))
    if cost > case["max_retunes"]:
        raise ValueError("Retune cap exceeded")
    return cost


def solver_input(case):
    """Opaque request identity for engines; experiment labels stay in the recorder."""
    payload = {k: v for k, v in case.items() if k != "id"}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return {"id": sha256(encoded).hexdigest(), **payload}


@dataclass
class RegionOracle:
    stations: tuple
    prior: tuple
    original_domains: tuple
    # Each tuple is derived from one original grouped directional row, retaining its orientation.
    # left_index=-1 means an exterior transmitter can occupy this channel.
    rows: list

    @classmethod
    def from_source(cls, source, stations):
        local = {s: i for i, s in enumerate(stations)}
        rows = []
        for row_id in _row_ids(source, stations):
            origin, first, second, targets = source.rows[row_id]
            i = local.get(origin, -1)
            if i == -1:
                if origin in source.prior and source.prior[origin] != first:
                    continue
                if first not in source.domains[origin]:
                    continue
            interior = tuple(local[t] for t in targets if t in local)
            # For a missing reference, assume every original domain value is possible.
            exterior = i != -1 and any(
                t not in local and (source.prior[t] == second if t in source.prior else
                                    second in source.domains[t]) for t in targets
            )
            if interior or exterior:
                rows.append((i, first, second, interior, exterior))
        return cls(tuple(stations), tuple(source.prior[s] for s in stations),
                   tuple(source.domains[s] for s in stations), rows)


@dataclass
class Oracle:
    region: RegionOracle
    event: dict
    cap: int

    def verify(self, channels):
        """Verify under the original FCC domains, oriented rows, event rules and fixed neighbors."""
        region = self.region
        _shape(channels, len(region.stations))
        cost = 0
        for i, c in enumerate(channels):
            if c not in region.original_domains[i] or not _spectrum(self.event, region.stations[i], c):
                raise ValueError("Original channel domain or request restriction violated")
            cost += c != region.prior[i]
        if cost > self.cap:
            raise ValueError("Retune cap exceeded")
        for i, first, second, interior, exterior in region.rows:
            if (i < 0 or channels[i] == first) and (exterior or any(channels[j] == second for j in interior)):
                raise ValueError("Violation in original FCC interference rows")
        return cost


def build_cases(cache=DEFAULT_CACHE, split="development"):
    if split not in ("development", "confirmation"):
        raise ValueError("Use development or confirmation")
    source = load(cache)
    keep = set(PROTOCOL[split + "_regions"])
    result = []
    for number, stations, domains, pairs, prior, events in _regions(source):
        if number not in keep:
            continue
        original = RegionOracle.from_source(source, stations)
        for scenario, (event, cap) in enumerate(events):
            allowed = [sorted(c for c in ds if _spectrum(event, s, c)) for s, ds in zip(stations, domains)]
            eligible_pairs = [[i, c, j, d] for i, c, j, d in pairs if c in allowed[i] and d in allowed[j]]
            case = {"id": f"{split}-r{number:02d}-e{scenario}", "stations": list(stations),
                    "domains": allowed, "prior": list(prior), "forbidden": eligible_pairs, "max_retunes": cap}
            result.append((case, Oracle(original, event, cap)))
    if len(result) != 4 * len(keep):
        raise ValueError("Incomplete case grid")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["fetch", "prepare"])
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--split", choices=["development", "confirmation"], default="development")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.action == "fetch":
        fetch(args.cache)
        return
    if args.out is None:
        parser.error("--out is required for prepare")
    cases = build_cases(args.cache, args.split)
    args.out.mkdir(parents=True, exist_ok=True)
    for case, _ in cases:
        (args.out / (case["id"] + ".json")).write_text(json.dumps(case, separators=(",", ":")) + "\n")
    print(f"Prepared {len(cases)} {args.split} requests")


if __name__ == "__main__":
    main()
