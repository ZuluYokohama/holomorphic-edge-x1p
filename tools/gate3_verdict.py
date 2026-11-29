"""Render Gate 3 statistics and observability from replayed study evidence."""

from __future__ import annotations

import csv
import json
import math
import os
from collections import Counter
from itertools import pairwise
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

from jovin.evidence import canonical, check_reference, digest, strict_json
from tools.gate3_history import verify_campaign_history
from tools.gate3_ledger import scan_events

COHORTS = "gate3-cohorts.csv"
ENERGY = "gate3-energy-coverage.csv"
COMPARISONS = "gate3-comparisons.csv"
CPU_WINS = "gate3-cpu-only-wins.csv"
TELEMETRY = "gate3-telemetry.csv"


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def cell(value, digits=4):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(headers, rows):
    return ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |",
            *("| " + " | ".join(cell(value) for value in row) + " |" for row in rows), ""]


def energy_columns(row):
    return {"trials": row["trials"], "covered": row["covered"],
            "coverage_fraction": row["covered"] / row["trials"] if row["trials"] else None,
            "credited_witnesses_covered": row["credited_witnesses_covered"],
            "joules": row["joules"], "joules_per_verified_witness": row["joules_per_verified_witness"],
            "unmeasured_reasons": json.dumps(row["unmeasured_reasons"], ensure_ascii=True, sort_keys=True)}


def comparison_state(row, criterion):
    if row["cpu_cost"] is None:
        return "both_no_witness" if row["other_cost"] is None else "peer_witness_cpu_none"
    if row["other_cost"] is None:
        return "cpu_witness_peer_none"
    winner = row[f"{criterion}_winner"]
    return "tie" if winner == "tie" else "cpu_ahead" if winner == "A" else "peer_ahead"


def read_counter(row, formatted=False):
    if not row or row["read_status"] != 0 or row["status"] not in (0, 1):
        return None
    if formatted and (row["formatted_read_status"] != 0 or row["formatted_status"] not in (0, 1)):
        return None
    value = row["formatted_value" if formatted else "first_value"]
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def stats(values):
    return (min(values), median(values), max(values)) if values else (None, None, None)


def telemetry_row(row, native, telemetry, relative):
    frequency = native["clock"]["frequency"]
    origin, finish = native["clock"]["origin"], native["clock"]["active_end"]
    samples = [sample for sample in telemetry["samples"][1:]
               if 2 * origin <= sample["qpc_before"] + sample["qpc_after"] <= 2 * finish]
    actual = [[], []]
    performance = []
    temperature = []
    throttle_reasons = set()
    passive_limits = []
    rail_ticks = Counter()
    clock_flags = []
    for sample in samples:
        for core, metrics in sample["clocks"].items():
            if core == "_Total":
                value = read_counter(metrics.get("processor_performance_percent"), formatted=True)
                if value is not None and value >= 0:
                    performance.append(value)
                continue
            value = read_counter(metrics.get("performance_limit_flags"))
            if value is not None:
                clock_flags.append(value)
            if core not in {f"0,{i}" for i in range(8)}:
                continue
            value = read_counter(metrics.get("actual_frequency_mhz"), formatted=True)
            if value is not None and value > 0:
                actual[int(core.split(",")[1]) // 4].append(value)
        for metrics in sample["thermal"].values():
            value = read_counter(metrics.get("temperature_deci_kelvin"))
            if value is not None and value > 0:
                temperature.append(value / 10 - 273.15)
            value = read_counter(metrics.get("throttle_reasons"))
            if value is not None and value != 0:
                throttle_reasons.add(value)
            value = read_counter(metrics.get("passive_limit_percent"))
            if value is not None and 0 <= value <= 100:
                passive_limits.append(value)
    for a, b in pairwise(samples):
        for rail, last in b["emi_rails"].items():
            initial = a["emi_rails"].get(rail)
            if initial is None:
                continue
            e0, e1, t0, t1 = (read_counter(snapshot.get(metric)) for metric in ("energy", "time")
                              for snapshot in (initial, last))
            if None not in (e0, e1, t0, t1) and 0 <= e0 < e1 and 0 <= t0 < t1:
                rail_ticks[rail] += 1
    left_min, left_median, left_max = stats(actual[0])
    right_min, right_median, right_max = stats(actual[1])
    perf_min, perf_median, perf_max = stats(performance)
    return {"slot": row["slot"], "case": row["case"], "family": row["family"], "tier": row["tier"],
            "arm": row["arm"], "budget_ms": row["budget_ms"], "full_duration": row["full_duration"],
            "active_seconds": (finish - origin) / frequency, "active_samples": len(samples),
            "energy_j": row["energy_j"], "energy_reason": row["energy_reason"],
            "meter_qpc_coverage_ratio": telemetry["measurement"]["meter_qpc_coverage_ratio"],
            "cluster0_actual_mhz_min": left_min, "cluster0_actual_mhz_median": left_median,
            "cluster0_actual_mhz_max": left_max, "cluster1_actual_mhz_min": right_min,
            "cluster1_actual_mhz_median": right_median, "cluster1_actual_mhz_max": right_max,
            "processor_performance_percent_min": perf_min, "processor_performance_percent_median": perf_median,
            "processor_performance_percent_max": perf_max, "processor_limit_flags_samples": len(clock_flags),
            "clock_limit_nonzero_samples": sum(bool(value) for value in clock_flags),
            "thermal_samples": len(temperature), "thermal_peak_c": max(temperature, default=None),
            "minimum_passive_limit_percent": min(passive_limits, default=None),
            "thermal_throttle_reasons": ",".join(map(str, sorted(throttle_reasons))),
            "observed_fresh_meter_intervals": json.dumps(dict(rail_ticks), sort_keys=True), "raw_telemetry": relative}


def collect_telemetry(base, root, report, plan, key):
    ledger = check_reference(base, report["ledger"])
    events, _ = scan_events(ledger.read_bytes(), key, digest(canonical(plan)))
    captures = {event["slot"]: event["capture"] for event in events if event["kind"] == "committed"}
    details = []
    for row in report["rows"]:
        capture_path = check_reference(base, captures[row["slot"]])
        capture = strict_json(capture_path.read_bytes())
        bound = {ref["path"]: ref for ref in capture["files"]}
        raw = {}
        for name in ("stdout.log", "telemetry.json"):
            relative = (capture_path.parent / name).relative_to(base).as_posix()
            path = check_reference(base, bound[relative])
            raw[name] = strict_json(path.read_bytes())
        telemetry_path = (capture_path.parent / "telemetry.json").relative_to(root).as_posix()
        details.append(telemetry_row(row, raw["stdout.log"], raw["telemetry.json"], telemetry_path))
    return details


def export_csvs(run, summary, telemetry):
    groups = [{**{key: value for key, value in row.items() if key not in ("wilson_95", "unmeasured_reasons")},
               "wilson_95_low": row["wilson_95"][0], "wilson_95_high": row["wilson_95"][1],
               **energy_columns(row)} for row in summary["groups"]]
    strata = [{"tier": "all", "budget_ms": None, "arm": "all", **energy_columns(summary["energy_overall"])}]
    by_stratum = {(r["tier"], r["budget_ms"], r["arm"]): r for r in summary["energy_strata"]}
    empty_energy = {"trials": 0, "covered": 0, "credited_witnesses_covered": 0, "joules": None,
                    "joules_per_verified_witness": None, "unmeasured_reasons": {}}
    for tier in ("medium", "hard", "frontier", "frontier_full_duration"):
        for budget in (10000, 30000):
            for arm in ("A", "B", "C", "D", "all"):
                strata.append({"tier": tier, "budget_ms": budget, "arm": arm,
                               **energy_columns(by_stratum.get((tier, budget, arm), empty_energy))})
    comparisons = [{**row, "cost_outcome": comparison_state(row, "cost"),
                    "ttff_outcome": comparison_state(row, "ttff")} for row in summary["comparisons"]]
    cpu = [row for row in comparisons if row["cost_winner"] == "A" or row["ttff_winner"] == "A"]
    for name, rows, columns in ((COHORTS, groups, list(groups[0])), (ENERGY, strata, list(strata[0])),
                                (COMPARISONS, comparisons, list(comparisons[0])),
                                (CPU_WINS, cpu, list(comparisons[0])), (TELEMETRY, telemetry, list(telemetry[0]))):
        write_csv(run / name, columns, rows)
    return groups, strata, cpu


def outcome(value):
    return {"cpu_ahead": "CPU ahead", "cpu_witness_peer_none": "CPU verified, peer no witness",
            "peer_witness_cpu_none": "Peer verified, CPU no witness", "both_no_witness": "Both censored",
            "peer_ahead": "Peer ahead", "tie": "Tie"}[value]


def campaign_lines(root, run, plan, key):
    if "previous_campaign" not in plan:
        return []
    receipt = check_reference(run, plan["previous_campaign"])
    incident = check_reference(run, plan["watchdog_incident"])
    history = verify_campaign_history(run, receipt, key, plan["calibration"]["sha256"])
    baseline, accelerator = (plan["assets"][name] for name in ("coordinator", "accelerator_coordinator"))
    if (history["coordinator_sha256"] != baseline["sha256"]
            or history["manifest_sha256"] != plan["manifest"]["sha256"]):
        raise ValueError("Gate 3 verdict campaign differs from its authenticated calibration baseline")
    calibration = check_reference(run, plan["calibration"])
    return [
        "### Campaign provenance", "",
        (f"The original campaign committed {len(history['committed_slots'])} trials before the Adreno watchdog "
         f"failure at slot {history['failed_slot']:03d}, attempt {history['failed_attempt']:02d}. "
         "The restarted campaign reran the full paired schedule from slot 1. The original commits and the failed "
         "attempt are excluded from all study statistics. "
         f"[Signed campaign history]({receipt.relative_to(root).as_posix()}) · "
         f"[Watchdog evidence]({incident.relative_to(root).as_posix()})"), "",
        (f"Arm A used the original calibrated coordinator, SHA-256 `{baseline['sha256']}`. "
         f"Arms B, C, and D used the corrected accelerator coordinator, SHA-256 `{accelerator['sha256']}`, "
         "with the corrected Adreno kernel. The 96 frozen fixtures, paired seeds, and calibration were retained. "
         f"[Original calibration]({calibration.relative_to(root).as_posix()})"), "",
    ]


def interruption_lines(report):
    events = report["interruptions"]
    qnn_retries = sum("QNN graph creation returned 4000 before first execution" == event["reason"] for event in events)
    lines = ["### Interrupted study attempts", "",
             (f"The scored campaign retained {len(events)} interrupted attempts, including {qnn_retries} QNN "
              "graph-creation retries for status 4000 before first execution."), ""]
    if events:
        lines += table(["Slot", "Attempt", "Recorded reason"],
                       ((event["slot"], event["attempt"], event["reason"]) for event in events))
    return lines


def render(root, report_path, preflight_path, interrupt_path, report, preflight, interruption, telemetry, campaign):
    run = report_path.parent.parent
    summary = report["summary"]
    if (len(report["rows"]), len(summary["groups"]), len(summary["comparisons"]), len(telemetry)) != (768, 40, 576, 768):
        raise ValueError("Gate 3 report does not contain the full paired study")
    groups, strata, cpu = export_csvs(run, summary, telemetry)
    prefix = run.relative_to(root).as_posix()
    energy = preflight["energy"]
    rails = preflight["rail_availability"]
    direct_codes = ", ".join(str(interface["open_status"]) for interface in preflight["direct_emi"]["interfaces"])
    fresh = Counter(rail for row in telemetry for rail, count in json.loads(row["observed_fresh_meter_intervals"]).items()
                    if count > 0)
    lines = [
        "## Resumable native study", "",
        "Gate 3 passed with 768 committed trials across 96 frozen cases, four arms, and 10 s and 30 s deadlines.",
        (f"The controller retained {interruption['completed_before']} completed slots, interrupted slot "
         f"{interruption['slot']}, waited for {len(interruption['signaled'])} observed Job members to signal, "
         f"and settled for {interruption['settle_s']:.2f} s before resuming the pending slot."),
        (f"The two-second preflight measured {energy['energy_j']:.5g} J on SYS. Meter-derived and cooked PDH power "
         f"were {energy['derived_power_mw'] / 1000:.5g} W and {energy['cooked_power_mw'] / 1000:.5g} W. "
         f"All {len(preflight['job']['memberships'])} live test Job members exited on close."), "",
        (f"Native EMI device open returned Windows status {direct_codes}. PDH supplied the SYS measurements."
         if direct_codes else "The preflight retained the native EMI enumeration and PDH window."), "",
        (f"[Authenticated Gate 3 report]({report_path.relative_to(root).as_posix()}) · "
         f"[Raw Windows preflight]({preflight_path.relative_to(root).as_posix()}) · "
         f"[Interrupt and resume evidence]({interrupt_path.relative_to(root).as_posix()})"), "",
        *campaign, *interruption_lines(report),
        "### Feasibility, timing, and objective quality", "",
        ("TTFF is the time to the first independently verified feasible witness. A trial without an on-time witness "
         "is right-censored at its deadline. The score uses the best verified study cost for the same case. "
         "The normalized AUC integrates the verified score through the scheduled deadline."), "",
        f"[All 40 cohorts with unrounded values]({prefix}/{COHORTS})", "",
    ]
    lines += table(["Family", "Arm", "Budget s", "Feasible / N", "Wilson 95%", "Censored", "KM median TTFF s",
                    "Observed median TTFF s", "Restricted mean TTFF s", "Mean score", "Mean normalized AUC"],
                   ((r["family"], r["arm"], r["budget_ms"] // 1000, f"{r['verified_feasible']}/{r['trials']}",
                     f"{r['wilson_95_low']:.3f}–{r['wilson_95_high']:.3f}", r["censored"], r["km_median_ttff_s"],
                     r["observed_median_ttff_s"], r["restricted_mean_ttff_s"], r["mean_score"], r["mean_normalized_auc"])
                    for r in groups))
    lines += [
        "### Measured energy coverage", "",
        ("Energy comes from the cumulative SYS rail over retained meter windows that meet the study's boundary checks. "
         "Joules per verified witness uses only the credited witnesses in covered trials. The CSV retains counts for "
         "unmeasured trials and their reasons."), "", f"[Energy coverage and exclusions]({prefix}/{ENERGY})", "",
    ]
    lines += table(["Tier", "Budget s", "Arm", "Covered / trials", "Credited witnesses", "Total J", "J / verified witness"],
                   ((r["tier"], r["budget_ms"] // 1000 if r["budget_ms"] else None, r["arm"], f"{r['covered']}/{r['trials']}",
                     r["credited_witnesses_covered"], r["joules"], r["joules_per_verified_witness"]) for r in strata))
    lines += [
        "### Clock, thermal, and rail observations", "",
        (f"Per-core PDH clock observations were available in {sum(r['cluster0_actual_mhz_median'] is not None for r in telemetry)} "
         f"trials for cluster 0 and {sum(r['cluster1_actual_mhz_median'] is not None for r in telemetry)} for cluster 1. "
         f"ACPI zone temperatures were observed in {sum(bool(r['thermal_samples']) for r in telemetry)} trials. "
         f"{sum(bool(r['thermal_throttle_reasons']) for r in telemetry)} trials reported nonzero zone throttle reasons."),
        ("The per-trial table retains frequency ranges and medians, processor performance, thermal limits, and rail "
         "refresh counts from snapshots observed within the native work interval."), "",
        f"[Per-trial clock, thermal, and rail observations]({prefix}/{TELEMETRY})", "",
    ]
    ranges = []
    for label, field in (("Cluster 0 actual MHz", "cluster0_actual_mhz"), ("Cluster 1 actual MHz", "cluster1_actual_mhz"),
                         ("Processor performance %", "processor_performance_percent")):
        lows = [r[f"{field}_min"] for r in telemetry if r[f"{field}_min"] is not None]
        highs = [r[f"{field}_max"] for r in telemetry if r[f"{field}_max"] is not None]
        ranges.append((label, min(lows, default=None), max(highs, default=None)))
    peaks = [r["thermal_peak_c"] for r in telemetry if r["thermal_peak_c"] is not None]
    ranges.append(("Per-trial ACPI zone peak °C", min(peaks, default=None), max(peaks, default=None)))
    lines += table(["Active-window observation", "Minimum", "Maximum"], ranges)
    lines += table(["Preflight rail", "Availability", "Δ pWh", "Δ meter ms", "Active trials with fresh intervals",
                    "Used in energy totals"],
                   ((rail, "available" if info["available"] else info["reason"], info["delta_energy_pwh"],
                     info["delta_time_ms"], fresh[rail], "yes" if info["used_for_gate_energy"] else "no")
                    for rail, info in sorted(rails.items())))
    lines += [
        "### Paired CPU-only wins", "",
        (f"CPU-only won {summary['cpu_only_cost_wins']} final-cost comparisons and "
         f"{summary['cpu_only_ttff_wins']} TTFF comparisons. Each row below records a CPU win on at least one measure."),
        "", f"[All 576 comparisons]({prefix}/{COMPARISONS}) · [CPU-only wins]({prefix}/{CPU_WINS})", "",
    ]
    lines += table(["Case", "Tier", "Budget s", "Peer", "CPU cost", "Peer cost", "Cost result", "CPU TTFF s",
                    "Peer TTFF s", "TTFF result"],
                   ((r["case"], r["tier"], r["budget_ms"] // 1000, r["against"], r["cpu_cost"], r["other_cost"],
                     outcome(r["cost_outcome"]), r["cpu_ttff_s"], r["other_ttff_s"], outcome(r["ttff_outcome"])) for r in cpu))
    return lines


def gate3_lines(root, run, key):
    """Call only after the signed replay passes Gate 3."""
    records = [strict_json(line)["body"] for line in (run / "jovin.jsonl").read_bytes().splitlines()]
    latest = next((body for body in reversed(records) if body.get("gate") == 3), None)
    if latest is None:
        raise ValueError("No authenticated report for passing Gate 3")
    path = check_reference(run, latest["report"])
    report = strict_json(path.read_bytes())
    if report["schema"] != "hhx-edge-x1p.gate3-report.v1" or report["status"] != "pass":
        raise ValueError("Gate 3 report does not record a pass")
    base = path.parent
    plan = strict_json(check_reference(base, report["plan"]).read_bytes())
    preflight_path = check_reference(run, plan["preflight"])
    interrupt_path = check_reference(base, report["interrupt"])
    preflight = strict_json(preflight_path.read_bytes())
    interruption = strict_json(interrupt_path.read_bytes())
    telemetry = collect_telemetry(base, root, report, plan, key)
    return render(root, path, preflight_path, interrupt_path, report, preflight, interruption, telemetry,
                  campaign_lines(root, run, plan, key))
