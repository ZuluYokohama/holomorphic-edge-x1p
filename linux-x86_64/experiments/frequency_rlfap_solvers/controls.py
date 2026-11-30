"""Natural integer CP and compact order-encoded SAT feasibility controls."""
from bisect import bisect_right
from time import monotonic_ns


def preload(name):
    if name == "cp_sat":
        from ortools.sat.python import cp_model
    else:
        from pysat.solvers import Glucose4


def cp_sat(case, deadline_ns, publish):
    from ortools.sat.python import cp_model
    if any(not ds for ds in case["domains"]):
        return "INFEASIBLE"
    if case["max_retunes"] < len(case["domains"]):
        raise ValueError("This control expects a neutral retune cap")
    model = cp_model.CpModel()
    domains = [sorted(set(ds)) for ds in case["domains"]]
    variables = [model.new_int_var_from_domain(cp_model.Domain.from_values(ds), f"x{i}")
                 for i, ds in enumerate(domains)]
    for i, (u, v, op, bound) in enumerate(case["rules"]):
        if i % 128 == 0 and monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        difference = variables[u] - variables[v]
        if op == "eq":
            model.add_abs_equality(bound, difference)
        elif op == "gt":
            high = max(abs(domains[u][-1] - domains[v][0]), abs(domains[v][-1] - domains[u][0]))
            if high <= bound:
                return "INFEASIBLE"
            target = model.new_int_var(bound + 1, high, f"d{i}")
            model.add_abs_equality(target, difference)
        else:
            raise ValueError("Unsupported separation predicate")
    solver = cp_model.CpSolver()
    remaining = (deadline_ns - monotonic_ns()) / 1e9
    if remaining <= 0:
        return "UNKNOWN"
    solver.parameters.max_time_in_seconds = remaining
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 20261130
    result = solver.solve(model)
    if result in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        answer = [int(solver.value(v)) for v in variables]
        if monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        publish(answer)
        return "FEASIBLE"
    return "INFEASIBLE" if result == cp_model.INFEASIBLE else "UNKNOWN"


def encode_order(case, deadline_ns):
    """Encode |x-y| predicates in O(sum of endpoint domain sizes) clauses.

    A threshold literal means x <= domain[k]. None and zero represent the
    constant true and false respectively, leaving native SAT IDs positive.
    """
    if case["max_retunes"] < len(case["domains"]):
        raise ValueError("This encoder expects a neutral retune cap")
    domains = [sorted(set(ds)) for ds in case["domains"]]
    thresholds, clauses = [], []
    next_id = 0
    for ds in domains:
        row = list(range(next_id + 1, next_id + max(1, len(ds))))
        next_id += len(row)
        thresholds.append(row)
        if not ds:
            clauses.append([])
        clauses.extend([-a, b] for a, b in zip(row, row[1:]))

    def le(u, value):
        k = bisect_right(domains[u], value) - 1
        if k < 0:
            return 0
        return None if k == len(domains[u]) - 1 else thresholds[u][k]

    def neg(literal):
        if literal is None:
            return 0
        return None if literal == 0 else -literal

    def clause(*literals):
        if None in literals:
            return
        clauses.append([v for v in literals if v != 0])

    def difference(gate, u, v, gap):
        for a in domains[u]:
            clause(neg(gate), neg(le(u, a)), le(v, a - gap))

    for i, (u, v, op, bound) in enumerate(case["rules"]):
        if i % 128 == 0 and monotonic_ns() >= deadline_ns:
            return None
        if op not in ("eq", "gt") or bound < 0:
            raise ValueError("Unsupported separation predicate")
        if u == v:
            if op != "eq" or bound != 0:
                clauses.append([])
            continue
        next_id += 1
        selector = next_id
        gap = bound + (op == "gt")
        difference(selector, u, v, gap)
        difference(-selector, v, u, gap)
        if op == "eq":
            difference(selector, v, u, -gap)
            difference(-selector, u, v, -gap)
    return clauses, thresholds, domains


def sat_order(case, deadline_ns, publish):
    import threading
    from pysat.solvers import Glucose4
    prepared = encode_order(case, deadline_ns)
    if prepared is None:
        return "UNKNOWN"
    clauses, thresholds, domains = prepared
    if monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    with Glucose4(bootstrap_with=clauses) as solver:
        remaining = (deadline_ns - monotonic_ns()) / 1e9
        if remaining <= 0:
            return "UNKNOWN"
        timer = threading.Timer(remaining, solver.interrupt)
        timer.daemon = True
        timer.start()
        try:
            result = solver.solve_limited(expect_interrupt=True)
            if result is not True:
                return "INFEASIBLE" if result is False else "UNKNOWN"
            positive = {v for v in solver.get_model() if v > 0}
            answer = []
            for ds, ts in zip(domains, thresholds):
                chosen = next((i for i, v in enumerate(ts) if v in positive), len(ds) - 1)
                answer.append(ds[chosen])
            if monotonic_ns() >= deadline_ns:
                return "UNKNOWN"
            publish(answer)
            return "FEASIBLE"
        finally:
            timer.cancel()
            timer.join()
