"""Feasibility controls. Result credit always comes from the external FCC verifier."""
from collections import defaultdict
import random
import threading
import time

def greedy(case, deadline_ns, publish):
    """Seed from the licensed prior and repair by minimum-conflict channel ejections."""
    domains, prior = case["domains"], case["prior"]
    n = len(prior)
    if any(not d for d in domains):
        return "UNKNOWN"
    neighbors = defaultdict(set)
    for u, a, v, b in case["forbidden"]:
        neighbors[u, a].add((v, b))
        neighbors[v, b].add((u, a))
    rng = random.Random(918037)
    for trial in range(24):
        values = [p if p in ds else None for p, ds in zip(prior, domains)]
        missing = {i for i, c in enumerate(values) if c is None}
        # A request may impose new pair restrictions even when all old channels remain in its domains.
        for u, a, v, b in case["forbidden"]:
            if values[u] == a and values[v] == b:
                values[v] = None
                missing.add(v)
        tabu = set()
        for _ in range(6 * n + 1):
            if time.monotonic_ns() >= deadline_ns:
                return "UNKNOWN"
            if not missing:
                if sum(a != b for a, b in zip(prior, values)) <= case["max_retunes"]:
                    publish(values.copy())
                    return "FEASIBLE"
                break
            decisions = []
            for i in sorted(missing):
                moves = []
                for channel in domains[i]:
                    if (i, channel) in tabu:
                        continue
                    collides = sorted(j for j, c in neighbors[i, channel] if values[j] == c)
                    if any(len(domains[j]) == 1 for j in collides):
                        continue
                    moved = channel != prior[i]
                    tie = rng.random() if trial else channel
                    moves.append(((len(collides), moved, tie), channel, collides))
                if moves:
                    free = sum(not collisions for _, _, collisions in moves)
                    best = min(moves, key=lambda move: move[0])
                    decisions.append(((free, len(moves), i if not trial else rng.random()), i, best))
            if not decisions:
                break
            _, i, (_, channel, collides) = min(decisions, key=lambda decision: decision[0])
            values[i] = channel
            missing.remove(i)
            for j in collides:
                tabu.add((j, values[j]))
                values[j] = None
                missing.add(j)
    return "UNKNOWN"


def cp_sat(case, deadline_ns, publish):
    """Single-worker CP-SAT with original integer channel domains and an exact churn cap."""
    from ortools.sat.python import cp_model

    domains, prior = case["domains"], case["prior"]
    if any(not ds for ds in domains):
        return "INFEASIBLE"
    model = cp_model.CpModel()
    channels, retuned = [], []
    for i, ds in enumerate(domains):
        x = model.new_int_var_from_domain(cp_model.Domain.from_values(ds), f"ch{i}")
        channels.append(x)
        if prior[i] in ds:
            changed = model.new_bool_var(f"changed{i}")
            model.add(x != prior[i]).only_enforce_if(changed)
            model.add(x == prior[i]).only_enforce_if(~changed)
            model.add_hint(x, prior[i])
            retuned.append(changed)
        else:
            retuned.append(1)
    model.add(sum(retuned) <= case["max_retunes"])
    pairs = defaultdict(list)
    for u, c, v, d in case["forbidden"]:
        pairs[u, v].append((c, d))
    for (u, v), forbidden in pairs.items():
        model.add_forbidden_assignments([channels[u], channels[v]], forbidden)
    solver = cp_model.CpSolver()
    remaining = (deadline_ns - time.monotonic_ns()) / 1e9
    if remaining <= 0:
        return "UNKNOWN"
    solver.parameters.max_time_in_seconds = remaining
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 918037
    result = solver.solve(model)
    if result in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        publish([int(solver.value(x)) for x in channels])
        return "FEASIBLE"
    return "INFEASIBLE" if result == cp_model.INFEASIBLE else "UNKNOWN"


def sat_pb(case, deadline_ns, publish):
    """Direct station-channel SAT encoding with sequential counters and a native CDCL engine."""
    from pysat.card import CardEnc, EncType
    from pysat.solvers import Glucose4

    domains, prior = case["domains"], case["prior"]
    if any(not ds for ds in domains):
        return "INFEASIBLE"
    var, next_id = {}, 0
    clauses, kept = [], []
    for i, ds in enumerate(domains):
        for channel in ds:
            next_id += 1
            var[i, channel] = next_id
        literals = [var[i, c] for c in ds]
        clauses.append(literals)
        if len(literals) > 1:
            enc = CardEnc.atmost(literals, bound=1, top_id=next_id, encoding=EncType.seqcounter)
            clauses.extend(enc.clauses)
            next_id = max(next_id, enc.nv)
        if prior[i] in ds:
            kept.append(var[i, prior[i]])
    allowed_extra = case["max_retunes"] - (len(domains) - len(kept))
    if allowed_extra < 0:
        return "INFEASIBLE"
    if allowed_extra < len(kept):
        enc = CardEnc.atmost([-k for k in kept], bound=allowed_extra,
                             top_id=next_id, encoding=EncType.seqcounter)
        clauses.extend(enc.clauses)
    clauses.extend([-var[u, c], -var[v, d]] for u, c, v, d in case["forbidden"])
    with Glucose4(bootstrap_with=clauses) as sat:
        sat.set_phases(kept)
        remaining = (deadline_ns - time.monotonic_ns()) / 1e9
        if remaining <= 0:
            return "UNKNOWN"
        stop = threading.Timer(remaining, sat.interrupt)
        stop.daemon = True
        stop.start()
        try:
            result = sat.solve_limited(expect_interrupt=True)
            if result is True:
                positive = {x for x in sat.get_model() if x > 0}
                publish([next(c for c in ds if var[i, c] in positive) for i, ds in enumerate(domains)])
                return "FEASIBLE"
            return "INFEASIBLE" if result is False else "UNKNOWN"
        finally:
            stop.cancel()
            stop.join()


def preload(name):
    """Uncharged warm-mode loading of the chosen engine's Python/native runtime."""
    if name == "cp_sat":
        from ortools.sat.python import cp_model
        cp_model.CpSolver()
    elif name == "sat_pb":
        from pysat.card import CardEnc
        from pysat.solvers import Glucose4
        with Glucose4() as solver:
            solver.nof_vars()
    elif name != "greedy":
        raise ValueError(f"Unknown frequency control: {name}")
