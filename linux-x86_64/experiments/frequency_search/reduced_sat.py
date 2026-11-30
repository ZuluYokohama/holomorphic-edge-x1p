"""Eliminate provably fixed channels and run the existing SAT/PB feasibility control."""
from time import monotonic_ns

from experiments.frequency_repack import controls


def presolve(case, deadline_ns):
    """Return (status, reduced request, surviving indexes, fixed plan).

    Pins use original station indexes. None marks a station sent to SAT.
    The reduced cap already accounts for changed pins.
    """
    if monotonic_ns() >= deadline_ns:
        return "UNKNOWN", None, None, None
    prior = case["prior"]
    cap = case["max_retunes"]
    domains = [set(row) for row in case["domains"]]
    if any(not row for row in domains):
        return "INFEASIBLE", None, None, None
    pairs = case["forbidden"]
    # A singleton exclusion can force another retune. Repeat until both
    # singleton implications and the forced-retune bound are stable.
    while True:
        if monotonic_ns() >= deadline_ns:
            return "UNKNOWN", None, None, None
        forced = sum(p not in row for p, row in zip(prior, domains))
        if forced > cap:
            return "INFEASIBLE", None, None, None
        if forced == cap:
            for i, row in enumerate(domains):
                if prior[i] in row and len(row) != 1:
                    domains[i] = {prior[i]}
        remaining = []
        changed = False
        for j, pair in enumerate(pairs):
            if j % 512 == 0 and monotonic_ns() >= deadline_ns:
                return "UNKNOWN", None, None, None
            u, a, v, b = pair
            if a not in domains[u] or b not in domains[v]:
                continue
            if u == v:
                if a != b:
                    continue
                target, rejected = u, a
            elif len(domains[u]) == 1:
                target, rejected = v, b
            elif len(domains[v]) == 1:
                target, rejected = u, a
            else:
                remaining.append(pair)
                continue
            domains[target].remove(rejected)
            if not domains[target]:
                return "INFEASIBLE", None, None, None
            changed = True
        pairs = remaining
        if not changed:
            break

    fixed = [next(iter(row)) if len(row) == 1 else None for row in domains]
    active = [i for i, value in enumerate(fixed) if value is None]
    paid = sum(value is not None and value != prior[i] for i, value in enumerate(fixed))
    remap = {u: j for j, u in enumerate(active)}
    reduced_pairs = []
    for j, (u, a, v, b) in enumerate(pairs):
        if j % 512 == 0 and monotonic_ns() >= deadline_ns:
            return "UNKNOWN", None, None, None
        reduced_pairs.append((remap[u], a, remap[v], b))
    reduced = {"domains": [sorted(domains[i]) for i in active], "prior": [prior[i] for i in active],
               "max_retunes": cap - paid, "forbidden": reduced_pairs}
    return "READY", reduced, active, fixed


def solve(case, deadline_ns, publish):
    status, reduced, active, fixed = presolve(case, deadline_ns)
    if status != "READY":
        return status
    if monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    if not active:
        publish(fixed)
        return "FEASIBLE"

    delivered = False
    def reconstruct(channels):
        nonlocal delivered
        assignment = fixed.copy()
        for i, c in zip(active, channels, strict=True):
            assignment[i] = c
        if monotonic_ns() < deadline_ns:
            publish(assignment)
            delivered = True

    status = controls.sat_pb(reduced, deadline_ns, reconstruct)
    return "UNKNOWN" if status == "FEASIBLE" and not delivered else status
