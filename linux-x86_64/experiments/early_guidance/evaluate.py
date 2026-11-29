"""Frozen paired schedule, exact witness replay, and case-level inference."""
from collections import Counter, defaultdict
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
from math import comb
from pathlib import Path
from statistics import median

from jovin.oversight import ROOT
from jovin.qualification import read, require, verify_curve

MODES = ("baseline", "compute-only", "diagonal", "rational")
CASE_NUMBERS = {"instrumentation": (2,), "confirmation": tuple(range(3, 9))}
BUDGET_MS = 2000
MASK64 = (1 << 64) - 1
SEED_XOR = 0x9e3779b97f4a7c15


def schedule(cases, cohort):
    """Return runs in execution order. Each slot has one stable, unique identity."""
    numbers = CASE_NUMBERS[cohort]
    values = cases.values() if isinstance(cases, dict) else cases
    selected = sorted((c for c in values if int(c["id"].rsplit("-", 1)[1]) in numbers),
                      key=lambda c: c["id"])
    strata = defaultdict(list)
    for c in selected:
        strata[c["family"], c["tier"]].append(int(c["id"].rsplit("-", 1)[1]))
    require(len(strata) == 12 and all(sorted(items) == list(numbers) for items in strata.values()),
            "Incomplete family and tier grid")
    jobs = []
    for seed_index in range(2):
        for index, case in enumerate(selected):
            offset = index % len(MODES)
            order = MODES[offset:] + MODES[:offset]
            seed = int(case["seed"]) ^ (SEED_XOR if seed_index else 0)
            require(0 <= seed <= MASK64, "Seed outside uint64")
            for mode in order[::-1] if seed_index else order:
                jobs.append({"slot": f'{case["id"]}-s{seed_index}-{mode}', "case_id": case["id"],
                             "case_path": case["path"], "mode": mode, "seed": str(seed),
                             "seed_index": seed_index, "budget_ms": BUDGET_MS})
    require(len({j["slot"] for j in jobs}) == len(jobs), "Duplicate schedule slot")
    return jobs


def seeded_sign(seed, variable):
    """Reproduce the uint64 seed mixing used for a one-based native variable."""
    mixed = (seed + variable * SEED_XOR) & MASK64
    mixed = ((mixed ^ (mixed >> 30)) * 0xbf58476d1ce4e5b9) & MASK64
    mixed = ((mixed ^ (mixed >> 27)) * 0x94d049bb133111eb) & MASK64
    return 1 if mixed >> 63 else -1


@lru_cache(maxsize=96)
def hard_fixed(contents):
    """Independent unit propagation on the hard clauses of a frozen headerless fixture."""
    clauses = []
    for line in contents.splitlines():
        fields = line.split()
        if fields and fields[0] == b"h":
            require(fields[-1] == b"0", "Missing hard-clause terminator")
            clauses.append(set(map(int, fields[1:-1])))
    fixed = set()
    while True:
        before = len(fixed)
        for clause in clauses:
            if not clause.isdisjoint(fixed):
                continue
            free = [literal for literal in clause if -literal not in fixed]
            require(free, "Contradiction in the planted corpus")
            if len(free) == 1:
                fixed.add(free[0])
        if len(fixed) == before:
            return frozenset(map(abs, fixed))


def check_startup(raw, job, variables, fixed):
    startup = raw["startup"]
    mode = job["mode"]
    t = raw["monotonic_raw_ns"]
    require(startup["mode"] == mode and startup["prepared"] is True and startup["failed"] is False,
            "Startup preparation did not complete")
    begin, end, duration = (startup[k] for k in ("prep_start_ns", "prep_end_ns", "prep_ns"))
    require(0 < t["origin"] <= t["cpu_entry"] <= t["verification_start"] <= t["verification_end"] and
            t["cpu_entry"] - t["origin"] <= begin <= end <= t["verification_start"] - t["origin"] and
            duration == end - begin, "Startup timing is outside the native search interval")
    free = variables - len(fixed)
    require(startup["free_variables"] == free, "Hard propagation disagrees with recorded free count")
    selected = startup["selected"]
    require(isinstance(selected, list) and len(selected) <= free // 10, "Too many selected variables")
    proposals = {}
    for item in selected:
        v = item["variable"]
        seed_sign, proposal = item["seed_sign"], item["proposal_sign"]
        require(type(v) is int and 1 <= v <= variables and v not in fixed and v not in proposals and
                seed_sign == seeded_sign(int(job["seed"]), v) and proposal in (-1, 1),
                "Invalid selected startup coordinate")
        proposals[v] = (seed_sign, proposal)
    require(mode != "baseline" or not selected, "Baseline selected startup hints")
    changed = {v: signs for v, signs in proposals.items() if signs[0] != signs[1]}
    applied = changed if mode in ("rational", "diagonal") else {}
    require(startup["changed_signs"] == len(applied), "Incorrect number of phase changes")
    first = startup["first_changed_branch"]
    if first is not None:
        v = first["variable"]
        require(v in applied and applied[v] == (first["seed_sign"], first["sign"]) and
                1 <= first["decision"] <= raw["cpu"]["decisions"] and
                end <= first["ticks"] <= t["verification_start"] - t["origin"],
                "Invalid first branch with startup phase provenance")
    return startup


def check_trial(folder, job, case):
    """Check one captured slot, including each actual on-disk credited assignment."""
    record = read(folder / "run.json")
    r = record["native"]
    require(record["job"] == job and case["id"] == job["case_id"] and case["path"] == job["case_path"] and
            record["exit_code"] == 0 and type(record["wall_ns"]) is int and record["wall_ns"] > 0 and
            r["passed"] is True and r["arm"] == "D" and r["seed"] == job["seed"] and
            r["budget_ms"] == job["budget_ms"] == BUDGET_MS and r["frequency"] == 1_000_000_000,
            "Trial identity, clock or time budget mismatch")
    require(r["gpu"]["active"] and r["gpu"]["guard_intact"] and r["gpu"]["ordering_verified"] and
            r["gpu"]["finite"] and (r["gpu"]["dispatches"] > 0 or r["closed"]) and
            r["schur"]["active"] and r["schur"]["backend"] == "f16c_fp32_avx2_ir" and
            r["memory"]["arena_bytes"] <= 64 * 1024 * 1024, "Arm D configuration mismatch")
    fixture = ROOT / job["case_path"]
    contents = fixture.read_bytes()
    require(sha256(contents).hexdigest() == case["sha256"], "Frozen formula digest mismatch")
    startup = check_startup(r, job, case["variables"], hard_fixed(contents))
    verify_curve(r, folder / "witnesses", fixture)
    curve = r["curve"]
    require(r["cpu"]["status"] in (0, 10, 30) and r["closed"] == (r["cpu"]["status"] == 30),
            "Inconsistent proof closure on a planted feasible formula")
    return {**job, "final_cost": int(curve[-1]["cost"]) if curve else None,
            "first_witness_ns": curve[0]["ticks"] if curve else None,
            "verified_points": len(curve), "closed": r["closed"], "process_ns": record["wall_ns"],
            "decisions": r["cpu"]["decisions"], "cpu_pg_updates": r["cpu_pg_updates"], "startup": startup}


def vote(left, right):
    """Return the final-cost vote for the candidate, with missing feasibility ranked last."""
    if left is None or right is None:
        return int(right is None) - int(left is None)
    return int(left < right) - int(left > right)


def exact_sign_p(wins, losses):
    """Right-tail probability with ties removed. All ties give p=1 by convention."""
    n = wins + losses
    return Fraction(sum(comb(n, i) for i in range(wins, n + 1)), 2**n)


def totals(votes):
    counts = Counter(votes)
    return {"wins": counts[1], "ties": counts[0], "losses": counts[-1]}


def compare(index, candidate, reference):
    case_votes = {}
    missed = []
    for case_id in sorted({case for case, _, _ in index}):
        votes = []
        for s in range(2):
            left = index[case_id, s, candidate]
            right = index[case_id, s, reference]
            a, b = left["final_cost"], right["final_cost"]
            votes.append(vote(a, b))
            if a is None and b is not None:
                missed.append(left["slot"])
        case_votes[case_id] = votes
    case_counts = totals((sum(v) > 0) - (sum(v) < 0) for v in case_votes.values())
    seed_counts = totals(vote for votes in case_votes.values() for vote in votes)
    p = exact_sign_p(case_counts["wins"], case_counts["losses"])
    return {"candidate": candidate, "reference": reference, "paired_seeds": seed_counts,
            "case_votes_by_seed": case_votes, "paired_cases": case_counts,
            "non_tied_cases": case_counts["wins"] + case_counts["losses"],
            "one_sided_p_exact": str(p), "one_sided_p_nominal": float(p),
            "feasibility_lost_slots": missed, "preserved_feasibility": not missed,
            "passes_nominal_criterion": not missed and case_counts["wins"] > case_counts["losses"]
            and p <= Fraction(1, 20)}


def median_ms(values):
    samples = list(values)
    return median(samples) / 1_000_000 if samples else None


def variant_summary(rows):
    witnessed = [r["first_witness_ns"] for r in rows if r["first_witness_ns"] is not None]
    affected = [(r, r["startup"]["first_changed_branch"]) for r in rows
                if r["startup"]["first_changed_branch"] is not None]
    restricted = sum(t if t is not None else BUDGET_MS * 1_000_000 for t in
                     (r["first_witness_ns"] for r in rows)) / (len(rows) * 1_000_000)
    return {"trials": len(rows), "feasible": len(witnessed), "proof_closures": sum(r["closed"] for r in rows),
            "verified_curve_points": sum(r["verified_points"] for r in rows),
            "median_ttff_ms_among_feasible": median_ms(witnessed), "restricted_mean_ttff_ms": restricted,
            "median_preparation_ms": median_ms(r["startup"]["prep_ns"] for r in rows),
            "median_preparation_end_ms_from_origin": median_ms(r["startup"]["prep_end_ns"] for r in rows),
            "median_process_ms": median_ms(r["process_ns"] for r in rows),
            "median_selected_variables": median(len(r["startup"]["selected"]) for r in rows),
            "median_changed_signs": median(r["startup"]["changed_signs"] for r in rows),
            "trials_with_changed_branch": len(affected),
            "trials_with_changed_branch_before_first_witness": sum(
                r["first_witness_ns"] is not None and b["ticks"] < r["first_witness_ns"] for r, b in affected),
            "trials_with_changed_branch_after_deadline": sum(b["ticks"] > BUDGET_MS * 1_000_000 for _, b in affected),
            "median_first_changed_branch_ms": median_ms(b["ticks"] for _, b in affected),
            "median_first_changed_decision_number": median(b["decision"] for _, b in affected) if affected else None,
            "median_decisions": median(r["decisions"] for r in rows),
            "trials_with_later_guidance_consumed": sum(r["cpu_pg_updates"] > 0 for r in rows)}


def decision(comparisons):
    primary = comparisons["rational_vs_baseline"]["passes_nominal_criterion"]
    secondary = comparisons["rational_vs_diagonal"]["passes_nominal_criterion"]
    diagonal = comparisons["diagonal_vs_baseline"]["passes_nominal_criterion"]
    if primary and secondary:
        selected = "rational"
    elif diagonal:
        selected = "diagonal"
    else:
        selected = "baseline"
    return {"selected_mode": selected, "rational_vs_baseline_passed": primary,
            "rational_vs_diagonal_tested": primary, "rational_vs_diagonal_passed": secondary if primary else None,
            "diagonal_vs_baseline_nominal_passed": diagonal,
            "alpha": "1/20", "unit_of_inference": "formula",
            "p_values": "one-sided nominal; rational vs diagonal is descriptive when its gate is closed"}


def summarize(trials, cohort):
    numbers = CASE_NUMBERS[cohort]
    index = {(r["case_id"], r["seed_index"], r["mode"]): r for r in trials}
    case_ids = {r["case_id"] for r in trials}
    expected = {(c, s, v) for c in case_ids for s in range(2) for v in MODES}
    require(len(index) == len(trials) and set(index) == expected and len(case_ids) == 12 * len(numbers)
            and all(int(c.rsplit("-", 1)[1]) in numbers for c in case_ids), "Incomplete or duplicated paired grid")
    for c in case_ids:
        for seed in range(2):
            shadow = index[c,seed,"compute-only"]["startup"]["selected"]
            rational = index[c,seed,"rational"]["startup"]["selected"]
            require(shadow == rational, "Compute-only selection differs from rational")
    profiles = {v: variant_summary([r for r in trials if r["mode"] == v]) for v in MODES}
    contrasts = [(m, "baseline") for m in MODES[1:]] + [("rational", "diagonal")]
    comparisons = {f"{a}_vs_{b}": compare(index, a, b) for a,b in contrasts}
    return {"cohort": cohort, "cases": len(case_ids), "trials": len(trials),
            "verified_curve_points": sum(r["verified_points"] for r in trials),
            "variants": profiles, "comparisons": comparisons,
            "decision": decision(comparisons) if cohort == "confirmation" else None}


def check_cohort(directory, cases, cohort):
    by_id = cases if isinstance(cases, dict) else {c["id"]: c for c in cases}
    jobs = schedule(by_id, cohort)
    require({p.name for p in directory.iterdir() if p.is_dir()} == {j["slot"] for j in jobs},
            "Missing or unexpected slot directory")
    return summarize([check_trial(directory / j["slot"], j, by_id[j["case_id"]]) for j in jobs], cohort)
