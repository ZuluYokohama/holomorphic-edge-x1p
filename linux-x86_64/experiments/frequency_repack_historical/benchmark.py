"""Historical UHF clearance cases, with held-back published feasible assignments."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from experiments.frequency_repack import benchmark as base
from experiments.frequency_repack import sources as original
from .sources import DEFAULT_CACHE, FILES, fetch, get, phase_records, technical_records


HERE = Path(__file__).resolve().parent
check = base.check


def solver_input(case):
    """Keep case labels, public facility keys, and the historical target channels out of the solver."""
    redacted = {**case, "stations": list(range(len(case["stations"])))}
    return base.solver_input(redacted)


def _select_states(pools, edges):
    names = sorted(pools)
    largest = min(names, key=lambda s: (-len(pools[s]), s))
    choices = tuple(s for s in names if s != largest and s not in edges[largest])

    @lru_cache(maxsize=None)
    def independent(available):
        if not available:
            return ()
        state = max(available, key=lambda s: (len(edges[s].intersection(available)), s))
        rest = tuple(s for s in available if s != state)
        passed = independent(rest)
        chosen = tuple(sorted((state, *independent(tuple(s for s in rest if s not in edges[state])))))
        return min((chosen, passed), key=lambda group: (-len(group), -sum(len(pools[s]) for s in group), group))

    return sorted((largest, *independent(choices)), key=lambda s: (-len(pools[s]), s))


def _inventory(cache):
    source = original.load(cache)
    tech = technical_records(get(cache, "Post_Auction_Paramters.xlsx"))
    phases = phase_records(get(cache, "Phase_Assignment_Closing_PN.csv"))
    joined = {s: post for s, (_, post, _) in tech.items() if s in source.domains}
    if joined != source.prior:
        raise ValueError("April published channels disagree with the verified June reference")
    # The earlier study generated its cohort entirely from source topology. Do not use its solver captures.
    earlier = {s for _, ids, *_ in base._regions(source) for s in ids}
    if len(earlier) != 168:
        raise ValueError("Earlier benchmark source cohort changed")
    eligible = base._eligible(source)
    mismatches = {s for s in tech.keys() & phases.keys() if tech[s][:2] != phases[s][:2]}
    pools = defaultdict(set)
    exclusions = defaultdict(list)
    for s, (old, new, state) in sorted(tech.items()):
        if s not in source.domains:
            reason = "missing_domain"
        elif s in mismatches:
            reason = "published_channel_disagreement"
        elif old < 14 or old > 51 or old == 37 or new not in base.UHF:
            reason = "outside_historical_UHF_scope"
        elif s not in eligible:
            reason = "unobserved_exterior_could_conflict_with_reference"
        elif s in earlier:
            reason = "prior_benchmark_core"
        else:
            pools[state].add(s)
            continue
        exclusions[reason].append(s)
    failed_size = {state for state, st in pools.items() if len(st) < 3}
    failed_forced = {state for state, st in pools.items() if not any(tech[s][0] > 36 for s in st)}
    candidates = {s: v for s, v in pools.items() if s not in failed_size | failed_forced}
    state_for = {station: state for state, stations in candidates.items() for station in stations}
    conflicts = {s: set() for s in candidates}
    for station, state in state_for.items():
        for other in source.graph.get(station, ()):
            other_state = state_for.get(other)
            if other_state is not None and other_state != state:
                conflicts[state].add(other_state)
    selected = _select_states(candidates, conflicts)
    if any(b in conflicts[a] for i, a in enumerate(selected) for b in selected[i + 1:]):
        raise ValueError("Selected states share a pairwise interference edge")
    if len(selected) < 12:
        raise ValueError("Too few independent historical regions")
    split = {s: "development" if i % 3 == 1 else "confirmation" for i, s in enumerate(selected)}
    census = {
        "version": "fcc-historical-clearance-v1",
        "source_pins": {**{name: d for name, (_, d) in original.FILES.items()}, **FILES},
        "protocol_sha256": sha256((HERE / "protocol.json").read_bytes()).hexdigest(),
        "technical_stations": len(tech), "domains": len(source.domains), "joined": len(joined),
        "phase_rows": len(phases), "phase_technical_joined": len(tech.keys() & phases.keys()),
        "cross_source_disagreements": sorted(mismatches), "earlier_core_count": len(earlier),
        "station_exclusions_in_order": dict(exclusions), "selected_states": selected,
        "below_minimum_size_states": sorted(failed_size), "no_forced_exit_states": sorted(failed_forced),
        "graph_excluded_states": sorted(candidates.keys() - set(selected)),
        "state_pool_counts": {s: len(v) for s, v in sorted(pools.items())},
        "selected": {
            s: {"region": i, "split": split[s], "stations": sorted(candidates[s]),
                "forced_exits": sum(tech[t][0] > 36 for t in candidates[s]),
                "historical_retune_cap": sum(tech[t][0] != tech[t][1] for t in candidates[s])}
            for i, s in enumerate(selected)
        },
    }
    return source, tech, census


@dataclass
class HistoricalOracle:
    original: base.Oracle
    _certificate: tuple
    positive: bool

    def verify(self, channels):
        return self.original.verify(channels)

    def check_source_label(self):
        if self.positive:
            if self.verify(self._certificate) != self.original.cap:
                raise ValueError("Published plan disagrees with historical retune cap")
        elif self.original.cap >= sum(c > 36 for c in self.original.region.prior):
            raise ValueError("Negative control lacks the forced-exit certificate")


def build_cases(cache=DEFAULT_CACHE, split="development"):
    if split not in ("development", "confirmation"):
        raise ValueError("Use development or confirmation")
    source, tech, census = _inventory(cache)
    records = []
    for state, row in census["selected"].items():
        if row["split"] != split:
            continue
        ids = row["stations"]
        domains, pairs, post_channels = base._compile_region(source, ids)
        prior = tuple(tech[s][0] for s in ids)
        region = replace(base.RegionOracle.from_source(source, ids), prior=prior)
        for event, cap in [(0, row["historical_retune_cap"]), (3, row["forced_exits"] - 1)]:
            case = {"id": f"{split}-r{row['region']:02d}-e{event}", "stations": list(ids),
                    "prior": list(prior), "domains": [sorted(d) for d in domains],
                    "forbidden": [list(pair) for pair in pairs], "max_retunes": cap}
            oracle = HistoricalOracle(base.Oracle(region, {}, cap), tuple(post_channels), event == 0)
            oracle.check_source_label()
            if event == 0 and check(case, list(post_channels)) != cap:
                raise ValueError("Independent historical certificate and emitted model disagree")
            records.append((case, oracle))
    return records


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["fetch", "census", "prepare"])
    p.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    p.add_argument("--split", choices=["development", "confirmation"], default="development")
    p.add_argument("--out", type=Path, help="census JSON file or directory for prepared requests")
    args = p.parse_args()
    if args.action == "fetch":
        fetch(args.cache)
    elif args.action == "census":
        _, _, census = _inventory(args.cache)
        snapshot = json.dumps(census, sort_keys=True, indent=2) + "\n"
        if args.out:
            args.out.write_text(snapshot)
        else:
            print(snapshot, end="")
    else:
        if args.out is None:
            p.error("prepare requires --out")
        cases = build_cases(args.cache, args.split)
        args.out.mkdir(parents=True, exist_ok=True)
        for case, _ in cases:
            (args.out / (case["id"] + ".json")).write_text(json.dumps(solver_input(case), separators=(",", ":")) + "\n")
        print(f"Prepared {len(cases)} {args.split} requests")


if __name__ == "__main__":
    main()
