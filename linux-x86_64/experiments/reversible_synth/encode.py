"""Exact NCT synthesis as weighted partial MaxSAT.

Each time step picks one gate. A selected CCX pays weight 1. X, CX, and NOP
are free, so the soft cost is the Toffoli count. The hard clauses force the
spec on every basis input and send ancillas back to |0>.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LineRoles:
    n: int
    preserved: tuple[int, ...]
    ancilla: tuple[int, ...]


@dataclass
class Instance:
    text: str
    nvars: int
    nclauses: int
    steps: int
    gates: list[tuple]
    roles: LineRoles
    worlds: list[tuple[int, ...]]


class _WCNF:
    def __init__(self) -> None:
        self.nvars = 0
        self.hard: list[list[int]] = []
        self.soft: list[tuple[int, list[int]]] = []

    def var(self) -> int:
        self.nvars += 1
        return self.nvars

    def h(self, lits: list[int]) -> None:
        self.hard.append(lits)

    def s(self, weight: int, lits: list[int]) -> None:
        self.soft.append((weight, lits))

    def emit(self) -> str:
        lines = [f"p wcnf {self.nvars} {len(self.hard) + len(self.soft)}"]
        lines += ["h " + " ".join(map(str, clause)) + " 0" for clause in self.hard]
        lines += [f"{w} " + " ".join(map(str, clause)) + " 0" for w, clause in self.soft]
        return "\n".join(lines) + "\n"


def gate_pool(n: int, read_only: tuple[int, ...] = (), controls: tuple[int, ...] | None = None) -> list[tuple]:
    """NOP, X, CX, and CCX. CCX controls are ordered so each pair appears once."""
    writable = [q for q in range(n) if q not in set(read_only)]
    sources = list(range(n) if controls is None else controls)
    gates: list[tuple] = [("nop",)]
    for t in writable:
        gates.append(("x", t))
    for c in sources:
        for t in writable:
            if c != t:
                gates.append(("cx", c, t))
    for i, c1 in enumerate(sources):
        for c2 in sources[i + 1:]:
            for t in writable:
                if t != c1 and t != c2:
                    gates.append(("ccx", c1, c2, t))
    return gates


def _xor_next(wcnf: _WCNF, prev: int, flip: int, nxt: int) -> None:
    wcnf.h([-prev, flip, nxt])
    wcnf.h([prev, -flip, nxt])
    wcnf.h([prev, flip, -nxt])
    wcnf.h([-prev, -flip, -nxt])


def build(worlds: list[tuple[int, ...]], expected: list[tuple[int, ...]], steps: int, roles: LineRoles,
          read_only: tuple[int, ...] = (), controls: tuple[int, ...] | None = None) -> Instance:
    gates = gate_pool(roles.n, read_only, controls)
    wcnf = _WCNF()
    select = [[wcnf.var() for _ in gates] for _ in range(steps)]
    value = [[[wcnf.var() for _ in range(roles.n)] for _ in range(steps + 1)] for _ in worlds]
    for step in range(steps):
        wcnf.h(select[step])  # at least one gate
        for a in range(len(gates)):
            for b in range(a + 1, len(gates)):
                wcnf.h([-select[step][a], -select[step][b]])
            if gates[a][0] == "ccx":
                wcnf.s(1, [-select[step][a]])
    for w, init in enumerate(worlds):
        for q, bit in enumerate(init):
            wcnf.h([value[w][0][q] if bit else -value[w][0][q]])
        for step in range(steps):
            for q in range(roles.n):
                flip = wcnf.var()
                _xor_next(wcnf, value[w][step][q], flip, value[w][step + 1][q])
                for g, gate in enumerate(gates):
                    sel = select[step][g]
                    kind = gate[0]
                    writes = kind != "nop" and gate[-1] == q and kind in {"x", "cx", "ccx"}
                    if not writes:
                        wcnf.h([-sel, -flip])
                    elif kind == "x":
                        wcnf.h([-sel, flip])
                    elif kind == "cx":
                        control = value[w][step][gate[1]]
                        wcnf.h([-sel, -flip, control])
                        wcnf.h([-sel, flip, -control])
                    else:
                        c1 = value[w][step][gate[1]]
                        c2 = value[w][step][gate[2]]
                        wcnf.h([-sel, -c1, -c2, flip])
                        wcnf.h([-sel, c1, -flip])
                        wcnf.h([-sel, c2, -flip])
        for q, bit in enumerate(expected[w]):
            wcnf.h([value[w][steps][q] if bit else -value[w][steps][q]])
    return Instance(wcnf.emit(), wcnf.nvars, len(wcnf.hard) + len(wcnf.soft), steps, gates, roles, worlds)


def circuit_from_model(instance: Instance, bits: str) -> list[str]:
    """Drop NOPs. bits is the solver's 0/1 string, variable 1 at index 0."""
    chosen = []
    cursor = 0
    for _step in range(instance.steps):
        picked = None
        for gate in instance.gates:
            if bits[cursor] == "1":
                picked = gate
            cursor += 1
        if picked is None or picked[0] == "nop":
            continue
        op = picked[0].upper()
        args = " ".join(f"q{q}" for q in picked[1:])
        chosen.append(f"{op} {args}".strip())
    return chosen


def adder_worlds(n: int) -> tuple[list[tuple[int, ...]], LineRoles, list[tuple[list[int], list[int]]]]:
    """In-place a += b (mod 2^n) on lines [a0..a(n-1), b0..b(n-1)]."""
    roles = LineRoles(2 * n, preserved=tuple(range(n, 2 * n)), ancilla=())
    worlds = []
    cases = []
    for a in range(1 << n):
        for b in range(1 << n):
            init = [(a >> i) & 1 for i in range(n)] + [(b >> i) & 1 for i in range(n)]
            total = (a + b) & ((1 << n) - 1)
            final = [(total >> i) & 1 for i in range(n)] + [(b >> i) & 1 for i in range(n)]
            worlds.append(tuple(init))
            cases.append((init, final))
    return worlds, roles, cases


def gf2_mul_worlds(degree: int, modulus: int) -> tuple[list[tuple[int, ...]], LineRoles, list[tuple[list[int], list[int]]]]:
    """target ^= lhs * rhs on [t*, l*, r*], with every initial target."""
    n = 3 * degree
    roles = LineRoles(n, preserved=tuple(range(degree, n)), ancilla=())

    def mul(lhs: int, rhs: int) -> int:
        product = 0
        x = lhs
        y = rhs
        while y:
            if y & 1:
                product ^= x
            y >>= 1
            x <<= 1
            if x >> degree:
                x ^= modulus
        return product

    worlds = []
    cases = []
    mask = (1 << degree) - 1
    for target in range(1 << degree):
        for lhs in range(1 << degree):
            for rhs in range(1 << degree):
                init = ([(target >> i) & 1 for i in range(degree)]
                        + [(lhs >> i) & 1 for i in range(degree)]
                        + [(rhs >> i) & 1 for i in range(degree)])
                out = (target ^ mul(lhs, rhs)) & mask
                final = ([(out >> i) & 1 for i in range(degree)]
                         + [(lhs >> i) & 1 for i in range(degree)]
                         + [(rhs >> i) & 1 for i in range(degree)])
                worlds.append(tuple(init))
                cases.append((init, final))
    return worlds, roles, cases
