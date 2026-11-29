"""Paired, deadline-censored summaries from independently verified improvements."""

import math
from collections import Counter, defaultdict
from fractions import Fraction
from statistics import NormalDist, median


def wilson(successes, count):
    z = NormalDist().inv_cdf(0.975)
    p = successes / count
    den = 1 + z * z / count
    center = (p + z * z / (2 * count)) / den
    radius = z * math.sqrt(p * (1 - p) / count + z * z / (4 * count**2)) / den
    return [max(0.0, center - radius), min(1.0, center + radius)]


def performance(row, best):
    # Fractions keep u128 objectives and QPC areas exact until display.
    duration = Fraction(row["budget_ms"], 1000)
    previous = value = area = Fraction(0)
    for witness in row["curve"]:
        when = Fraction(witness["ticks"], row["frequency"])
        area += (when - previous) * value
        value = Fraction(best + 1, int(witness["cost"]) + 1)
        previous = when
    return value, (area + (duration - previous) * value) / duration


def energy(rows):
    covered = [row for row in rows if row["energy_j"] is not None]
    joules = math.fsum(row["energy_j"] for row in covered)
    witnesses = sum(len(row["curve"]) for row in covered)
    return {
        "trials": len(rows),
        "covered": len(covered),
        "credited_witnesses_covered": witnesses,
        "joules": joules if covered else None,
        "joules_per_verified_witness": joules / witnesses if witnesses else None,
        "unmeasured_reasons": dict(Counter(row["energy_reason"] for row in rows if row["energy_j"] is None)),
    }


def first(row):
    return Fraction(row["curve"][0]["ticks"], row["frequency"]) if row["curve"] else None


def winner(left, right, other):
    if left is None:
        return other if right is not None else "both_censored"
    if right is None or left < right:
        return "A"
    return "tie" if left == right else other


def summarize(rows):
    best = {}
    for row in rows:
        if row["curve"]:
            case = row["case"]
            cost = int(row["curve"][-1]["cost"])
            best[case] = min(cost, best.get(case, cost))
    cohorts = defaultdict(list)
    strata = defaultdict(list)
    pairs = defaultdict(dict)
    for row in rows:
        arm, budget = row["arm"], row["budget_ms"]
        for family in (row["family"], "all"):
            cohorts[(family, arm, budget)].append(row)
        for arm_label in (arm, "all"):
            strata[(row["tier"], budget, arm_label)].append(row)
            if row["tier"] == "frontier" and row["full_duration"]:
                strata[("frontier_full_duration", budget, arm_label)].append(row)
        pairs[(row["case"], budget)][arm] = row
    groups = []
    for (family, arm, budget), group in sorted(cohorts.items()):
        times = sorted(first(row) for row in group if row["curve"])
        count, successes = len(group), len(times)
        censor = Fraction(budget, 1000)
        # Each row in a cohort has the same deadline. The remaining mass is right-censored there.
        restricted_mean = (sum(times) + (count - successes) * censor) / count
        km_index = (count + 1) // 2 - 1
        metrics = [performance(row, best.get(row["case"])) for row in group]
        groups.append(
            {
                "family": family,
                "arm": arm,
                "budget_ms": budget,
                "trials": count,
                "verified_feasible": successes,
                "feasibility": successes / count,
                "wilson_95": wilson(successes, count),
                "censored": count - successes,
                "km_median_ttff_s": float(times[km_index]) if successes > km_index else None,
                "observed_median_ttff_s": float(median(times)) if times else None,
                "restricted_mean_ttff_s": float(restricted_mean),
                "mean_score": float(sum(s for s, _ in metrics) / count),
                "mean_normalized_auc": float(sum(a for _, a in metrics) / count),
                **energy(group),
            }
        )
    comparisons = []
    for (case, budget), arms in sorted(pairs.items()):
        cpu = arms["A"]
        left = int(cpu["curve"][-1]["cost"]) if cpu["curve"] else None
        for arm in "BCD":
            other = arms[arm]
            right = int(other["curve"][-1]["cost"]) if other["curve"] else None
            comparisons.append(
                {
                    "case": case,
                    "family": cpu["family"],
                    "tier": cpu["tier"],
                    "budget_ms": budget,
                    "against": arm,
                    "cpu_cost": str(left) if left is not None else None,
                    "other_cost": str(right) if right is not None else None,
                    "cpu_ttff_s": float(first(cpu)) if cpu["curve"] else None,
                    "other_ttff_s": float(first(other)) if other["curve"] else None,
                    "cost_winner": winner(left, right, arm),
                    "ttff_winner": winner(first(cpu), first(other), arm),
                }
            )
    return {
        "best_verified_cost": {k: str(v) for k, v in sorted(best.items())},
        "groups": groups,
        "energy_overall": energy(rows),
        "energy_strata": [
            {"tier": tier, "budget_ms": budget, "arm": arm, **energy(group)}
            for (tier, budget, arm), group in sorted(strata.items())
        ],
        "comparisons": comparisons,
        "cpu_only_cost_wins": sum(r["cost_winner"] == "A" for r in comparisons),
        "cpu_only_ttff_wins": sum(r["ttff_winner"] == "A" for r in comparisons),
    }
