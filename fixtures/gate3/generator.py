"""Deterministic planted WCNF families for the Gate 3 calibration and study."""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from dataclasses import dataclass
from itertools import combinations, product


SCHEMA = "hhx-edge-x1p.gate3-corpus.v1"
FAMILIES = ("F1_SPECTRUM_KCOL", "F2_HAZARD_SENSOR", "F3_COALITION_HYPER", "F4_COUPLED_SEPARATOR")
TIERS = ("medium", "hard", "frontier")
RATIOS = (1, 1000, 1000000)
SEED_DOMAIN = b"holomorphic-edge-x1p/gate3/v2\0"


def seed_for(*fields: object) -> int:
    raw = SEED_DOMAIN + b"\0".join(str(field).encode("ascii") for field in fields)
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "big")


@dataclass(frozen=True)
class CaseSlot:
    family: str
    tier: str
    slot: int
    ratio: int

    @property
    def id(self) -> str:
        return f"{self.family[:2].lower()}-{self.tier}-{self.slot:02d}"


def case_slots() -> tuple[CaseSlot, ...]:
    slots = []
    for family_index, family in enumerate(FAMILIES):
        for tier_index, tier in enumerate(TIERS):
            trailing = (family_index + tier_index) % len(RATIOS)
            ratios = [ratio for index, ratio in enumerate(RATIOS) for _ in range(2 if index == trailing else 3)]
            slots.extend(CaseSlot(family, tier, slot, ratio) for slot, ratio in enumerate(ratios, 1))
    return tuple(slots)


def rule_satisfied(clause: tuple[int, ...], assignment: tuple[bool, ...]) -> bool:
    return any(assignment[abs(literal) - 1] == (literal > 0) for literal in clause)


def score(hard: list[tuple[int, ...]], soft: list[tuple[int, tuple[int, ...]]], assignment: tuple[bool, ...]) -> int | None:
    if not all(rule_satisfied(clause, assignment) for clause in hard):
        return None
    return sum(weight for weight, clause in soft if not rule_satisfied(clause, assignment))


def domain_variables(family: str, variables: int) -> int:
    return variables - variables % 3 if family == FAMILIES[0] else variables


def spectrum(rng: random.Random, size: int, density: int) -> tuple[list[tuple], list[tuple], tuple]:
    vertices = size // 3
    coloring = [rng.randrange(3) for _ in range(vertices)]
    if len(set(coloring)) != 3:
        coloring[:3] = [0, 1, 2]
    plant = tuple(coloring[vertex] == band for vertex in range(vertices) for band in range(3))
    groups = [tuple(3 * vertex + band + 1 for band in range(3)) for vertex in range(vertices)]
    hard = [group for group in groups]
    hard.extend((-a, -b) for group in groups for a, b in combinations(group, 2))
    edges = [(left, right) for left, right in combinations(range(vertices), 2) if coloring[left] != coloring[right]]
    rng.shuffle(edges)
    hard.extend((-groups[left][band], -groups[right][band]) for left, right in edges[:vertices * density // 100] for band in range(3))
    preferred = []
    for group in groups:
        requested, restricted = rng.sample(group, 2)
        preferred.extend(((requested,), (-restricted,)))
    return hard, preferred, plant


def sensor(rng: random.Random, size: int, density: int) -> tuple[list[tuple], list[tuple], tuple]:
    plant = tuple((index + rng.randrange(3)) % 3 != 0 for index in range(size))
    installed = [index for index in range(1, size + 1) if plant[index - 1]]
    idle = [index for index in range(1, size + 1) if not plant[index - 1]]
    installed = installed or [1]
    if len(installed) == 1 and not plant[installed[0] - 1]:
        plant = (True, *plant[1:])
        idle = [index for index in idle if index != 1]
    nodes = range(1, size + 1)
    hard = []
    for _ in range(max(1, size * density // 100)):
        primary = rng.choice(installed)
        remaining = rng.sample([index for index in nodes if index != primary], rng.randrange(1, 4))
        hard.append((primary, *remaining))
    for _ in range(size // 3 if idle else 0):
        first = rng.choice(idle)
        other = rng.choice([index for index in nodes if index != first])
        hard.append((-first, -other))
    preferences = [(-index,) for index in nodes]
    preferences.extend(tuple(rng.sample(nodes, 2)) for _ in range(size // 3))
    return hard, preferences, plant


def coalition(rng: random.Random, size: int, density: int) -> tuple[list[tuple], list[tuple], tuple]:
    plant = tuple(rng.getrandbits(1) == 1 for _ in range(size))
    if len(set(plant)) == 1:
        plant = (not plant[0], *plant[1:])
    yes = [index + 1 for index, value in enumerate(plant) if value]
    no = [index + 1 for index, value in enumerate(plant) if not value]
    nodes = list(range(1, size + 1))
    hard, preferences = [], []
    for _ in range(max(1, size * density // 100)):
        first, second = rng.choice(yes), rng.choice(no)
        members = (first, second, *rng.sample([node for node in nodes if node not in (first, second)], rng.randrange(1, 4)))
        hard.extend((members, tuple(-node for node in members)))
        preferences.append(tuple(rng.choice((node, -node)) for node in members[: rng.randrange(2, 4)]))
    return hard, preferences, plant


def separator(rng: random.Random, size: int, density: int) -> tuple[list[tuple], list[tuple], tuple]:
    plant = (False, *tuple(rng.getrandbits(1) == 1 for _ in range(size - 2)), True)
    nodes = list(range(1, size + 1))
    hard = [(-1,), (size,)]
    preferences = []
    for _ in range(max(1, size * density // 100)):
        group = tuple(rng.sample(nodes, 3))
        parity = sum(plant[node - 1] for node in group) % 2
        for values in product((False, True), repeat=3):
            if sum(values) % 2 != parity:
                hard.append(tuple(-node if bit else node for node, bit in zip(group, values, strict=True)))
        left, right = group[:2]
        preferences.extend(((-left, right), (left, -right)))
    return hard, preferences, plant


def family_preferences(rng: random.Random, family: str, size: int, plant: tuple[bool, ...],
                       hard: list[tuple[int, ...]], preferred: list[tuple[int, ...]],
                       pressure: int, coupling: int) -> list[tuple[int, ...]]:
    # These preferences describe different application relationships. Use unique rows
    # so changing their count changes the objective itself.
    normalize = lambda clause: tuple(sorted(clause, key=abs))
    existing = set(hard)
    rows = []
    for clause in preferred:
        normalized = normalize(clause)
        if normalized not in existing:
            rows.append(normalized)
            existing.add(normalized)
    count = size * coupling // 100
    for _ in range(count * 12):
        if count <= 0:
            break
        adverse = rng.randrange(100) < pressure
        if family == FAMILIES[0]:
            left, right = rng.sample(range(size // 3), 2)
            band = rng.randrange(3)
            adjacent = rng.choice([value for value in range(3) if abs(value - band) <= 1])
            clause = (-3 * left - band - 1, -3 * right - adjacent - 1)
        elif family == FAMILIES[1]:
            width = rng.choice((2, 3, 4))
            devices = rng.sample(range(1, size + 1), width)
            clause = tuple(devices) if width > 2 else tuple(-device for device in devices)
        elif family == FAMILIES[2]:
            members = rng.sample(range(1, size + 1), 3)
            # The last two coalition memberships determine whether the first can abstain.
            clause = (members[0], *(-member if rng.getrandbits(1) else member for member in members[1:]))
        else:
            left, right = rng.sample(range(1, size + 1), 2)
            clause = (left, -right) if rng.getrandbits(1) else (-left, -right)
        clause = normalize(clause)
        if clause not in existing and rule_satisfied(clause, plant) != adverse:
            existing.add(clause)
            rows.append(clause)
            count -= 1
    return rows


def generate(slot: CaseSlot, *, variables: int, density: int, pressure: int, nonce: int,
             purpose: str, coupling: int = 100) -> tuple[dict, bytes, bytes]:
    if (purpose not in {"tuning", "qualification"} or not 12 <= variables <= 260
            or not 10 <= density <= 350 or not 0 <= pressure <= 100 or not 0 <= coupling <= 600):
        raise ValueError("Invalid Gate 3 generator controls")
    size = domain_variables(slot.family, variables)
    if slot.tier == "frontier" and not 120 <= size <= 260:
        raise ValueError("Frontier cases require 120–260 variables")
    controls = {"variables": size, "density": density, "pressure": pressure,
                "coupling": coupling, "nonce": nonce, "purpose": purpose}
    seed = seed_for(purpose, slot.family, slot.tier, slot.slot, slot.ratio, size, density, pressure, coupling, nonce)
    rng = random.Random(seed)
    family = dict(zip(FAMILIES, (spectrum, sensor, coalition, separator), strict=True))[slot.family]
    hard, preferred, plant = family(rng, size, density)
    hard = list(dict.fromkeys(tuple(sorted(clause, key=abs)) for clause in hard))
    preferred = family_preferences(rng, slot.family, size, plant, hard, preferred, pressure, coupling)
    covered = {abs(literal) for row in hard + preferred for literal in row}
    preferred.extend((index,) for index in range(1, size + 1) if index not in covered)
    weights = [1, slot.ratio, *[rng.choice((1, slot.ratio)) for _ in preferred[2:]]]
    rng.shuffle(weights)
    soft = list(zip(weights, preferred, strict=True))
    planted_cost = score(hard, soft, plant)
    if planted_cost is None:
        raise ValueError(f"Planted reference failed the generated hard clauses: {slot.id}")
    rows = [f"c {slot.id} family={slot.family} ratio={slot.ratio} seed={seed} variables={size}"]
    rows += ["h " + " ".join(map(str, clause)) + " 0" for clause in hard]
    rows += [f"{weight} " + " ".join(map(str, clause)) + " 0" for weight, clause in soft]
    wcnf = ("\n".join(rows) + "\n").encode("ascii")
    bits = "".join("1" if value else "0" for value in plant)
    witness = f"o {planted_cost}\ns SATISFIABLE\nv {bits}\n".encode("ascii")
    counts = Counter(weight for weight, _ in soft)
    if max(counts) != slot.ratio * min(counts):
        raise ValueError("Generated weight ratio is wrong")
    return ({"id": slot.id, "family": slot.family, "tier": slot.tier, "ratio": slot.ratio,
             "instance_seed": str(seed), "seed": str(seed_for("solver", purpose, slot.id, seed)), "controls": controls,
             "variables": size, "clauses": len(hard) + len(soft), "hard_clauses": len(hard), "soft_weight_total": str(sum(weights)),
             "plant_cost": str(planted_cost), "sha256": hashlib.sha256(wcnf).hexdigest(), "bytes": len(wcnf)}, wcnf, witness)
