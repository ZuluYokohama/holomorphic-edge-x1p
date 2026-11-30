"""Repair a prior channel plan under a hard limit on station retunes."""

from time import monotonic_ns


def solve(case, deadline_ns, publish, *, lazy=False):
    """Publish the first complete plan found before the absolute deadline.

    Station indexes, channel domains and forbidden pairs follow frequency_repack.
    Returning without publishing makes no claim about feasibility.
    """
    domains = case["domains"]
    prior = case["prior"]
    cap = case["max_retunes"]
    forced = {i for i, choices in enumerate(domains) if prior[i] not in choices}
    if len(forced) > cap or any(not choices for choices in domains):
        return

    neighbors = [{} for _ in domains]
    old_collisions = []
    for index, (u, cu, v, cv) in enumerate(case["forbidden"]):
        if index % 512 == 0 and monotonic_ns() >= deadline_ns:
            return
        if not lazy:
            neighbors[u].setdefault(cu, []).append((v, cv))
            neighbors[v].setdefault(cv, []).append((u, cu))
        if prior[u] == cu and prior[v] == cv:
            old_collisions.append((u, v))

    assigned = list(prior)
    for u in forced:
        assigned[u] = None
    committed = set()
    indexed = set()

    def adjacency(u):
        if not lazy or u in indexed:
            return neighbors[u]
        for index, (left, a, right, b) in enumerate(case["forbidden"]):
            if index % 512 == 0 and monotonic_ns() >= deadline_ns:
                return None
            if left == u:
                neighbors[u].setdefault(a, []).append((right, b))
            elif right == u:
                neighbors[u].setdefault(b, []).append((left, a))
        indexed.add(u)
        return neighbors[u]

    def options(u, extra, graph):
        choices = []
        for channel in domains[u]:
            if channel == prior[u]:
                continue
            blocked = set()
            for v, cv in graph.get(channel, ()):
                if assigned[v] != cv:
                    continue
                if v in committed:
                    break
                blocked.add(v)
                if len(blocked) > extra:
                    break
            else:
                choices.append((len(blocked), channel, blocked))
        choices.sort(key=lambda item: (item[0], item[1]))
        return choices

    def search(pending):
        if monotonic_ns() >= deadline_ns:
            return False
        if not pending:
            # A newly introduced forbidden pair can invalidate two old channels
            # even when both stations still have their old channel in-domain.
            for u, v in old_collisions:
                if assigned[u] != prior[u] or assigned[v] != prior[v]:
                    continue
                if len(committed) >= cap:
                    return False
                for endpoint in (u, v):
                    assigned[endpoint] = None
                    found = search({endpoint})
                    assigned[endpoint] = prior[endpoint]
                    if found:
                        return True
                return False
            publish(assigned.copy())
            return True

        # Each pending station is either forbidden its old channel or conflicts
        # with a permanent choice on this branch. All of them must change.
        extra = cap - len(committed) - len(pending)
        if extra < 0:
            return False
        u = min(pending, key=lambda i: (len(domains[i]), i))
        graph = adjacency(u)
        if graph is None:
            return False
        rest = pending - {u}
        committed.add(u)
        for _, channel, blocked in options(u, extra, graph):
            assigned[u] = channel
            for v in blocked:
                assigned[v] = None
            found = search(rest | blocked)
            for v in blocked:
                assigned[v] = prior[v]
            if found:
                break
        else:
            found = False
        assigned[u] = None
        committed.remove(u)
        return found

    search(forced)
