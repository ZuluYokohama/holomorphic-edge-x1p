"""Independent computational-basis replay of a small kickmix circuit.

The simulator tracks one basis bit and a Z-phase per qubit. It does not call
the MaxSAT solver. HMR (X-basis measure and reset to |0>) forks both outcomes,
because a Z-basis ancilla is not an X eigenstate. A spec passes only when every
branch leaves the data qubits correct and every ancilla at |0>.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Gate:
    op: str
    args: tuple[int, ...]
    condition: int | None = None  # classical bit that must be 1, if any


def parse_circuit(text: str) -> list[Gate]:
    gates: list[Gate] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("REGISTER", "APPEND_", "INFO_TAG", "c ")):
            continue
        condition = None
        if " if " in line:
            line, cond = line.split(" if ", 1)
            cond = cond.strip()
            if not (cond[:1] == "b" and cond[1:].isdigit()):
                raise ValueError(f"unsupported condition {cond!r}")
            condition = int(cond[1:])
        parts = line.split()
        op = parts[0].upper()
        args = []
        for token in parts[1:]:
            if len(token) >= 2 and token[0] in "qb" and token[1:].isdigit():
                args.append(int(token[1:]))
            else:
                raise ValueError(f"unsupported token {token!r} in {raw!r}")
        gates.append(Gate(op, tuple(args), condition))
    return gates


def resource_counts(gates: list[Gate], ancilla: int) -> dict[str, int]:
    toffoli = sum(1 for gate in gates if gate.op in {"CCX", "CCZ"})
    t_like = sum(1 for gate in gates if gate.op == "Z_POW")
    return {"toffoli": toffoli, "t": t_like, "ancilla": ancilla}


def replay(gates: list[Gate], init: list[int]) -> list[tuple[tuple[int, ...], int]]:
    """Return (final qubits, Z-phase mod 2) for every HMR branch."""
    results: list[tuple[tuple[int, ...], int]] = []

    def rec(qubits: list[int], phase: int, bits: dict[int, int], index: int) -> None:
        if index == len(gates):
            results.append((tuple(qubits), phase & 1))
            return
        gate = gates[index]
        if gate.condition is not None and bits.get(gate.condition, 0) == 0:
            rec(qubits, phase, bits, index + 1)
            return
        if gate.op == "HMR":
            qubit, bit = gate.args
            for outcome in (0, 1):
                nxt = qubits[:]
                nxt[qubit] = 0
                branched = dict(bits)
                branched[bit] = outcome
                rec(nxt, phase, branched, index + 1)
            return
        nxt = qubits[:]
        nxt_phase = phase
        if gate.op == "R":
            nxt[gate.args[0]] = 0
        elif gate.op == "X":
            nxt[gate.args[0]] ^= 1
        elif gate.op == "CX":
            if nxt[gate.args[0]]:
                nxt[gate.args[1]] ^= 1
        elif gate.op == "CCX":
            if nxt[gate.args[0]] and nxt[gate.args[1]]:
                nxt[gate.args[2]] ^= 1
        elif gate.op == "Z":
            if nxt[gate.args[0]]:
                nxt_phase ^= 1
        elif gate.op == "CZ":
            if nxt[gate.args[0]] and nxt[gate.args[1]]:
                nxt_phase ^= 1
        elif gate.op == "CCZ":
            if all(nxt[q] for q in gate.args):
                nxt_phase ^= 1
        elif gate.op == "SWAP":
            a, b = gate.args
            nxt[a], nxt[b] = nxt[b], nxt[a]
        elif gate.op == "CSWAP":
            if nxt[gate.args[0]]:
                a, b = gate.args[1], gate.args[2]
                nxt[a], nxt[b] = nxt[b], nxt[a]
        else:
            raise ValueError(f"unsupported kickmix op {gate.op}")
        rec(nxt, nxt_phase, bits, index + 1)

    rec(list(init), 0, {}, 0)
    return results


def ancillas_clean(final: tuple[int, ...], ancilla_ids: list[int]) -> bool:
    return all(final[i] == 0 for i in ancilla_ids)


def satisfies(gates: list[Gate], cases: list[tuple[list[int], list[int]]], ancilla_ids: list[int]) -> bool:
    """Every HMR branch must match the expected data qubits and clean ancillas."""
    for init, expect in cases:
        branches = replay(gates, init)
        if not branches:
            return False
        for qubits, _phase in branches:
            if list(qubits) != expect or not ancillas_clean(qubits, ancilla_ids):
                return False
    return True
