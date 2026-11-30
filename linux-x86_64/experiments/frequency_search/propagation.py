"""Channel-domain propagation with a lower bound on unavoidable retunes."""
from time import monotonic_ns


def solve(case, deadline_ns, publish):
    """Return a feasible bounded retune plan or an explicit search outcome."""
    if monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    cap = case["max_retunes"]
    prior = case["prior"]
    masks = [sum(1 << c for c in set(domain)) for domain in case["domains"]]
    old = [1 << c for c in prior]
    forced = sum(not (mask & keep) for mask, keep in zip(masks, old))
    if forced > cap or not all(masks):
        return "INFEASIBLE"
    # At the retune floor every currently legal prior channel is mandatory.
    if forced == cap:
        masks = [keep if choices & keep else choices for keep, choices in zip(old, masks)]
    conflicts = [{} for _ in masks]
    for i, (u, a, v, b) in enumerate(case["forbidden"]):
        if i % 512 == 0 and monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        left, right = 1 << a, 1 << b
        if not (masks[u] & left and masks[v] & right):
            continue
        if u == v:
            if a == b:
                masks[u] &= ~left
        elif masks[u] == left:
            masks[v] &= ~right
        elif masks[v] == right:
            masks[u] &= ~left
        else:
            conflicts[u].setdefault(left, []).append((v, right))
            conflicts[v].setdefault(right, []).append((u, left))
        if masks[u] == 0 or masks[v] == 0:
            return "INFEASIBLE"

    class Deadline(Exception):
        pass

    def search(domains, fixed):
        while True:
            if monotonic_ns() >= deadline_ns:
                raise Deadline
            while fixed:
                u = fixed.pop()
                for v, other in conflicts[u].get(domains[u], ()):
                    if domains[v] & other:
                        domains[v] ^= other
                        if not domains[v]:
                            return None
                        if domains[v].bit_count() == 1:
                            fixed.append(v)
            required = sum(not (m & p) for m, p in zip(domains, old))
            if required > cap:
                return None
            if required == cap:
                for v, (m, keep) in enumerate(zip(domains, old)):
                    if m & keep and m != keep:
                        domains[v] = keep
                        fixed.append(v)
            if not fixed:
                break
        u = min((v for v, m in enumerate(domains) if m.bit_count() > 1),
                key=lambda v: (domains[v].bit_count(), bool(domains[v] & old[v]), v),
                default=None)
        if u is None:
            if monotonic_ns() >= deadline_ns:
                raise Deadline
            return [m.bit_length() - 1 for m in domains]
        choices = domains[u]
        ordered = []
        while choices:
            bit = choices & -choices
            choices ^= bit
            blocked = conflicts[u].get(bit, ())
            pressure = sum(bool(domains[v] & b) for v, b in blocked)
            ordered.append((bit != old[u], pressure, bit))
        for _, _, bit in sorted(ordered):
            child = domains.copy()
            child[u] = bit
            result = search(child, [u])
            if result is not None:
                return result
        return None

    try:
        result = search(masks, [u for u, m in enumerate(masks) if m.bit_count() == 1])
    except Deadline:
        return "UNKNOWN"
    if result is None:
        return "INFEASIBLE"
    publish(result)
    return "FEASIBLE"
