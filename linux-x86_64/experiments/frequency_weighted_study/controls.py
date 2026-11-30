"""Single-worker CP-SAT and Choco controls for the identical exact weighted model."""
from time import monotonic_ns


def cp_sat(case, deadline_ns, publish):
    from ortools.sat.python import cp_model
    if any(not row for row in case['domains']):
        return 'INFEASIBLE'
    # The model's upper bound is deliberately checked before calling OR-Tools:
    # CP-SAT rejects arithmetic that could overflow even when the budget is small.
    if sum(a + b for _, _, a, b in case['costs']) > (1 << 62) - 1:
        return 'RESOURCE_LIMIT'
    model = cp_model.CpModel()
    variables = [model.new_int_var_from_domain(cp_model.Domain.from_values(sorted(set(ds))), f'x{i}')
                 for i, ds in enumerate(case['domains'])]
    for i, (u, v, op, gap) in enumerate(case['rules']):
        if i % 64 == 0 and monotonic_ns() >= deadline_ns:
            return 'UNKNOWN'
        if op == 'eq':
            model.add_abs_equality(gap, variables[u] - variables[v])
        elif op in ('gt', 'ne'):
            high = max(abs(max(case['domains'][u]) - min(case['domains'][v])),
                       abs(max(case['domains'][v]) - min(case['domains'][u])))
            if op == 'gt' and high <= gap:
                return 'INFEASIBLE'
            difference = model.new_int_var(gap + 1 if op == 'gt' else 0, high, f'd{i}')
            model.add_abs_equality(difference, variables[u] - variables[v])
            if op == 'ne':
                model.add(difference != gap)
        else:
            raise ValueError('Unsupported distance predicate')
    terms = []
    for i, (u, v, w0, w1) in enumerate(case['costs']):
        if i % 64 == 0 and monotonic_ns() >= deadline_ns:
            return 'UNKNOWN'
        if u == v:
            terms.append(w0)
            continue
        for distance, weight in enumerate((w0, w1)):
            if not weight:
                continue
            b = model.new_bool_var(f'p{i}_{distance}')
            # Both implications are required: a false indicator must not hide cost.
            if distance == 0:
                model.add(variables[u] == variables[v]).only_enforce_if(b)
                model.add(variables[u] != variables[v]).only_enforce_if(~b)
            else:
                high = max(abs(max(case['domains'][u]) - min(case['domains'][v])),
                           abs(max(case['domains'][v]) - min(case['domains'][u])))
                diff = model.new_int_var(0, high, f'pdist{i}')
                model.add_abs_equality(diff, variables[u] - variables[v])
                model.add(diff == 1).only_enforce_if(b)
                model.add(diff != 1).only_enforce_if(~b)
            terms.append(weight * b)
    model.add(sum(terms) <= case['budget'])
    solver = cp_model.CpSolver()
    remaining = (deadline_ns - monotonic_ns()) / 1e9
    if remaining <= 0:
        return 'UNKNOWN'
    solver.parameters.max_time_in_seconds = remaining
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 20261130
    status = solver.solve(model)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        plan = [int(solver.value(x)) for x in variables]
        if monotonic_ns() >= deadline_ns:
            return 'UNKNOWN'
        publish(plan)
        return 'FEASIBLE'
    if status == cp_model.MODEL_INVALID:
        raise ValueError(solver.solution_info())
    return 'INFEASIBLE' if status == cp_model.INFEASIBLE else 'UNKNOWN'
