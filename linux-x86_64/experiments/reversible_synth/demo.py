"""Minimum-Toffoli synthesis of small reversible blocks.

Reference counts come from kickmix's iadd and ixor_gf2_mul, which the
independent checker accepts on every basis input. The search is exact inside
the encoded fragment: a fixed horizon of NCT gates. Multipliers keep the
factor registers read-only and start the product register at |0>, which is
enough because those gates never read the product. Kickmix's own multipliers
temporarily overwrite the factors, so their Toffoli counts are a different
fragment.
"""
from __future__ import annotations

import json
from pathlib import Path

from .encode import adder_worlds, gf2_mul_worlds
from .search import synthesize

OUT = Path(__file__).resolve().parent / "results.json"
REFERENCES = {
    "add2": {"toffoli": 1, "t": 0, "ancilla": 0, "source": "kickmix iadd n=2"},
    "add3": {"toffoli": 2, "t": 0, "ancilla": 1, "source": "kickmix iadd n=3, uses one HMR ancilla"},
    "gf2^2": {"toffoli": 3, "t": 0, "ancilla": 0, "source": "kickmix ixor_gf2_mul m=2"},
    "gf2^3": {"toffoli": 7, "t": 0, "ancilla": 0, "source": "kickmix ixor_gf2_mul m=3"},
}


def zero_target(spec, degree: int):
    worlds, roles, cases = spec
    kept = [(i, e) for i, e in cases if all(bit == 0 for bit in i[:degree])]
    return [tuple(i) for i, _e in kept], roles, kept


def main() -> None:
    jobs = [
        ("add2", 4, 90.0, adder_worlds(2), (), None),
        ("add3", 6, 120.0, adder_worlds(3), (), None),
        # Factors are read-only controls. Five (m=2) or twelve (m=3) CCX steps
        # match the bilinear monomials, which this fragment cannot share.
        ("gf2^2", 5, 180.0, zero_target(gf2_mul_worlds(2, 7), 2), tuple(range(2, 6)), tuple(range(2, 6))),
        ("gf2^3", 12, 180.0, zero_target(gf2_mul_worlds(3, 11), 3), tuple(range(3, 9)), tuple(range(3, 9))),
    ]
    rows = []
    for name, steps, timeout, spec, read_only, controls in jobs:
        worlds, roles, cases = spec
        print(f"=== {name} qubits={roles.n} worlds={len(worlds)} steps={steps}", flush=True)
        found = synthesize(worlds, steps, roles, cases, [], timeout, read_only, controls)
        row = {
            "name": name,
            "reference": REFERENCES[name],
            "qubits": found["qubits"],
            "worlds": found["worlds"],
            "steps": found["steps"],
            "vars": found["vars"],
            "clauses": found["clauses"],
            "optimum_toffoli": found["optimum"],
            "lower_bound": found["lower_bound"],
            "checked": found["checked"],
            "counts": found["counts"],
            "seconds": round(found["seconds"], 3),
            "stopped": found["stopped"],
            "calls": [{k: (round(v, 3) if k == "seconds" else v) for k, v in call.items()} for call in found["calls"]],
            "gates": found["gates"],
        }
        print(json.dumps({k: row[k] for k in row if k not in {"calls", "gates"}}), flush=True)
        rows.append(row)
    OUT.write_text(json.dumps(rows, indent=1) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
