"""Generate the exact, bounded Gate 1 Modern WCNF pilot corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random


CASE_COUNT = 20
U64_MAX = (1 << 64) - 1
FAMILIES = ("planted", "clustered", "sparse", "mixed")


def enumerate_costs(variables: int, hard: list[list[int]], soft: list[tuple[int, list[int]]]) -> tuple[int, int]:
    def masks(clause: list[int]) -> tuple[int, int]:
        return (sum(1 << (literal - 1) for literal in clause if literal > 0),
                sum(1 << (-literal - 1) for literal in clause if literal < 0))

    hard_masks = [masks(clause) for clause in hard]
    soft_masks = [(weight, *masks(clause)) for weight, clause in soft]
    best = None
    feasible = 0
    for assignment in range(1 << variables):
        if not all(assignment & positive or ~assignment & negative for positive, negative in hard_masks):
            continue
        feasible += 1
        cost = sum(weight for weight, positive, negative in soft_masks
                   if not (assignment & positive or ~assignment & negative))
        best = cost if best is None else min(best, cost)
    if best is None:
        raise ValueError("The generated pilot fixture must have a feasible assignment")
    return best, feasible


def make_case(index: int) -> tuple[str, bytes, dict]:
    case = f"case-{index + 1:02d}"
    family = FAMILIES[index % len(FAMILIES)]
    seed = int.from_bytes(hashlib.sha256(f"hhx-x1p-gate1-v1/{case}".encode("ascii")).digest()[:8], "big")
    rng = random.Random(seed)
    variables = 14 + index % 3 if index % 5 in (0, 2) else 8 + index % 5
    planted = {number: rng.choice((False, True)) for number in range(3, variables + 1)}
    hard = [[1], [2]]
    soft = [(U64_MAX, [-1]), (7 + index, [-2])]
    for _ in range(3 + index % 4):
        first, second = rng.sample(range(3, variables + 1), 2)
        hard.append([first if planted[first] else -first, rng.choice((-second, second))])
    for row in range(variables + 5):
        width = 1 + (row + index) % 3
        if family == "sparse":
            width = min(width, 2)
        pool = list(range(3, variables + 1))
        if family == "clustered":
            midpoint = (len(pool) + 1) // 2
            pool = pool[:midpoint] if row % 2 == 0 else pool[-midpoint:]
            width = min(width, len(pool))
        atoms = rng.sample(pool, width)
        literals = [rng.choice((-value, value)) for value in atoms]
        weights = (1, 3, 17, 127, 65_537, 2**32 + 15, 2**48 + 33)
        weight = weights[(row + rng.randrange(len(weights))) % len(weights)]
        soft.append((weight, literals))
    soft.append((13, [variables]))
    minimum, feasible = enumerate_costs(variables, hard, soft)
    text = [f"c Gate 1 frozen {case} family={family} seed={seed} variables={variables}"]
    text.extend("h " + " ".join(map(str, clause)) + " 0" for clause in hard)
    text.extend(f"{weight} " + " ".join(map(str, clause)) + " 0" for weight, clause in soft)
    raw = ("\n".join(text) + "\n").encode("ascii")
    filename = f"{case}.wcnf"
    return filename, raw, {"id": case, "file": filename, "family": family, "seed": str(seed),
                           "variables": variables, "feasible_assignments": feasible,
                           "optimum": str(minimum), "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify the checked-in corpus byte-for-byte")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    files, rows = {}, []
    for index in range(CASE_COUNT):
        filename, raw, row = make_case(index)
        files[filename] = raw
        rows.append(row)
    manifest = {"schema": "hhx-edge-x1p-pilot.v1", "cases": rows}
    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("ascii")
    for filename, raw in files.items():
        path = root / filename
        if args.check:
            if path.read_bytes() != raw:
                raise ValueError(f"Frozen fixture drifted: {filename}")
        else:
            path.write_bytes(raw)
    print(f"Verified {CASE_COUNT} cases" if args.check else f"Generated {CASE_COUNT} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
