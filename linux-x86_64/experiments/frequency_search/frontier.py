"""Index channel conflicts only at stations reached during bounded repair."""
from .repair import solve as repair


def solve(case, deadline_ns, publish):
    return repair(case, deadline_ns, publish, lazy=True)
