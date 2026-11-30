"""Evaluate private, paired buyer trial receipts using the Python standard library."""
import argparse
from datetime import datetime, timedelta
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re

ARMS = ("incumbent", "candidate")
STATES = {"accepted", "timeout", "rejected", "error"}
EMPTY = {"technical_status": "unverified", "commercial_conclusion": "not_demonstrated",
         "payback_days_at_observed_rate": None}


class EvidenceError(ValueError):
    pass


def require(test, message):
    if not test:
        raise EvidenceError(message)


def number(value):
    require(type(value) is int and value >= 0, "Expected a nonnegative integer")
    return value


def label(value):
    require(isinstance(value, str) and value.strip(), "Missing identifier")
    return value


def digest(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "Invalid SHA-256")
    return value


def instant(value):
    require(isinstance(value, str) and value.endswith("Z"), "Expected UTC timestamp ending in Z")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def parse(data):
    def unique(pairs):
        item = {}
        for key, value in pairs:
            require(key not in item, "Duplicate JSON key")
            item[key] = value
        return item
    return json.loads(data, object_pairs_hook=unique)


class Bundle:
    def __init__(self, manifest):
        self.root = manifest.resolve().parent
        self.used = {}

    def artifact(self, ref, read=False):
        require(isinstance(ref, dict), "Required evidence reference is absent")
        relative = Path(label(ref["path"]))
        require(not relative.is_absolute() and ".." not in relative.parts, "Reference leaves the bundle")
        path = (self.root / relative).resolve()
        require(path.is_relative_to(self.root) and path.is_file(), "Evidence file unavailable")
        expected = digest(ref["sha256"])
        if read:
            data = path.read_bytes()
            actual = hashlib.sha256(data).hexdigest()
        else:
            with path.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            data = None
        require(actual == expected, "Evidence checksum mismatch")
        self.used[str(relative)] = actual
        return parse(data) if read else actual

    def record(self, ref, kind):
        raw = self.artifact(ref, read=True)
        require(raw["kind"] == kind and raw["evidence_kind"] == "buyer_observed",
                "Record is missing measured buyer provenance")
        return raw


def interval_wait_ms(intervals, makespan):
    require(isinstance(intervals, list), "Missing observed analyst intervals")
    total, previous = 0, 0
    for start, end in intervals:
        require(previous <= number(start) < number(end) <= makespan, "Invalid or overlapping wait intervals")
        total += end - start
        previous = end
    return total


def arm_result(bundle, ref, arm, batch_id, jobs, checker, quality, window):
    r = bundle.record(ref, "batch_receipt")
    require((r["arm"], r["batch_id"], r["quality_sha256"], r["checker_sha256"]) ==
            (arm, batch_id, quality, checker), "Batch or checker identity mismatch")
    started = instant(r["started_at"])
    duration = number(r["makespan_ms"])
    require(duration > 0, "Batch duration must be positive")
    end = started + timedelta(milliseconds=duration)
    require(window[0] <= started < end <= window[1], "Batch outside observation window")
    checks = bundle.record(r["original_checker_log"], "checker_log")
    observation = bundle.record(r["analyst_observation_log"], "analyst_observation")
    for source in (checks, observation):
        require((source["batch_id"], source["arm"]) == (batch_id, arm), "Observation belongs to another arm")
        bundle.artifact(source["original_export"])
    require((checks["checker_sha256"], checks["quality_sha256"]) == (checker, quality),
            "Original checker used a different contract")
    intervals = observation["blocked_intervals_ms"]
    wait = interval_wait_ms(intervals, duration)
    outcomes = {}
    for row in checks["outcomes"]:
        job = label(row["job"])
        require(job in jobs and job not in outcomes and row["input_sha256"] == jobs[job],
                "Unexpected, repeated or changed job")
        state = row["status"]
        require(state in STATES, "Unknown checker outcome")
        if state == "accepted":
            digest(row["checked_plan_sha256"])
        outcomes[job] = state
    require(outcomes.keys() == jobs.keys(), "Missing checker outcomes")
    return (started, end, duration, wait, outcomes,
            [(started + timedelta(milliseconds=a), started + timedelta(milliseconds=b)) for a,b in intervals])


def window_of(record):
    start, end = instant(record["window_start"]), instant(record["window_end"])
    require(start < end, "Invalid observation window")
    return start, end


def fraction_value(value):
    return float(round(value, 6))


def evaluate(manifest):
    path = Path(manifest)
    bundle = Bundle(path)
    report = dict(EMPTY)
    try:
        meta = parse(path.read_bytes())
        require(meta["schema"] == 1 and meta["evidence_kind"] == "buyer_observed",
                "Manifest is a template, illustration or lacks buyer-observed provenance")
        protocol = bundle.record(meta["protocol"], "protocol")
        roster = bundle.record(meta["roster"], "roster")
        checker = bundle.artifact(protocol["original_checker"])
        quality = bundle.artifact(protocol["quality_contract"])
        label(protocol["deployment_scope"])
        require(roster["protocol_sha256"] == meta["protocol"]["sha256"], "Roster cites a different protocol")
        bundle.artifact(roster["freeze_log"])
        window = window_of(roster)
        require(instant(protocol["frozen_at"]) <= instant(roster["frozen_at"]) <= window[0],
                "Protocol or roster frozen after observations began")
        criterion = protocol["technical_criterion"]
        require(criterion in ("candidate_meets_contract", "both_arms_meet_contract"),
                "Technical acceptance criterion was not frozen")
        deadline = number(protocol["batch_deadline_ms"])
        require(deadline > 0, "Missing technical deadline")
        schedule = {}
        for b in roster["batches"]:
            ident = label(b["batch_id"])
            order = tuple(b["order"])
            require(ident not in schedule and order in (ARMS, ARMS[::-1]), "Duplicate batch or bad order")
            jobs = {}
            for j in b["jobs"]:
                job = label(j["job"])
                require(job not in jobs, "Repeated job within one batch")
                jobs[job] = digest(j["input_sha256"])
            require(jobs, "Empty batch")
            schedule[ident] = (jobs, order)
        require(schedule, "Empty roster")
        totals = {a: {"makespan": 0, "wait": 0, **dict.fromkeys(STATES, 0), "late_batches": 0}
                  for a in ARMS}
        paired, blocked = set(), []
        for pair in meta["batches"]:
            ident = pair["batch_id"]
            require(ident in schedule and ident not in paired, "Unscheduled or duplicate batch")
            paired.add(ident)
            jobs, order = schedule[ident]
            results = {a: arm_result(bundle, pair[a], a, ident, jobs, checker, quality, window) for a in ARMS}
            require(results[order[0]][1] <= results[order[1]][0], "Arms overlapped or ran out of order")
            for a, (_, _, span, wait, states, intervals) in results.items():
                blocked.extend(intervals)
                t = totals[a]
                t["makespan"] += span
                t["wait"] += wait
                t["late_batches"] += int(span > deadline)
                for state in states.values():
                    t[state] += 1
        require(paired == schedule.keys(), "Incomplete frozen batch roster")
        blocked.sort()
        require(all(left[1] <= right[0] for left, right in zip(blocked, blocked[1:])),
                "An observed analyst interval was attributed to overlapping sessions")
        batches = len(schedule)
        jobs = sum(len(v[0]) for v in schedule.values())
        met = {a: t["accepted"] == jobs and not t["late_batches"] for a, t in totals.items()}
        equivalent = all(met.values())
        technical = met["candidate"] if criterion == "candidate_meets_contract" else equivalent
        without = [a for a in ARMS if not met[a]]
        wait_comparison = ("equivalent_timely_batches" if equivalent else
                           "_and_".join(without) + "_coverage_or_deadline_shortfall")
        wait_saved = totals["incumbent"]["wait"] - totals["candidate"]["wait"]
        report.update(technical_status="passed" if technical else "failed", technical_criterion=criterion,
                      wait_comparison=wait_comparison,
                      accepted_job_gain=totals["candidate"]["accepted"] - totals["incumbent"]["accepted"],
                      paired_batches=batches,
                      jobs_per_arm=jobs, coverage={a: totals[a]["accepted"] / jobs for a in ARMS},
                      outcomes={a: {s: t[s] for s in sorted(STATES)} for a, t in totals.items()},
                      late_batches={a:t["late_batches"] for a,t in totals.items()},
                      mean_batch_makespan_ms={a:t["makespan"] / batches for a,t in totals.items()},
                      mean_observed_blocked_ms={a:t["wait"] / batches for a,t in totals.items()},
                      mean_equivalent_batch_wait_displaced_ms=(wait_saved / batches if equivalent else None))
        volume = bundle.record(meta["volume"], "volume")
        bundle.artifact(volume["volume_log"])
        rows = [(batch, job, h) for batch, (members, _) in schedule.items() for job, h in members.items()]
        require(volume["observed_workload_sha256"] == rows_digest(rows), "Production log identifies different jobs")
        require(window_of(volume) == window and number(volume["observed_batches"]) == batches and
                number(volume["observed_jobs"]) == jobs, "Volume disagrees with paired roster")
        ledger = bundle.record(meta["cost"], "cost")
        require(window_of(ledger) == window, "Cost period differs from volume period")
        require(ledger["volume_sha256"] == meta["volume"]["sha256"] and
                ledger["protocol_sha256"] == meta["protocol"]["sha256"], "Cost ledger cites another trial")
        currency = ledger["currency"]
        require(isinstance(currency, str) and re.fullmatch("[A-Z]{3}", currency), "Invalid currency code")
        fixed, recurring, released = (number(ledger[k]) for k in (
            "deployment_cost_minor", "incremental_operating_cost_minor", "realized_savings_minor"))
        for field in ("deployment_log", "operating_cost_log", "realized_savings_log"):
            bundle.artifact(ledger[field])
        signed = False
        if meta.get("acceptance") is not None:
            acceptance = bundle.record(meta["acceptance"], "acceptance")
            require(acceptance["protocol_sha256"] == meta["protocol"]["sha256"]
                    and acceptance["roster_sha256"] == meta["roster"]["sha256"]
                    and acceptance["volume_sha256"] == meta["volume"]["sha256"]
                    and acceptance["cost_sha256"] == meta["cost"]["sha256"]
                    and acceptance["paired_receipts_sha256"] == pairs_digest(meta["batches"])
                    and instant(acceptance["decided_at"]) >= window[1],
                    "Buyer decision is not linked to this completed trial")
            require(acceptance["decision"] in ("accepted", "declined"), "Unsupported buyer decision")
            bundle.artifact(acceptance["decision_log"])
            signed = acceptance["decision"] == "accepted"
            report["buyer_decision"] = acceptance["decision"]
        cash_delta = released - recurring
        report.update(currency=currency, deployment_cost_minor=fixed, realized_savings_minor=released,
                      incremental_operating_cost_minor=recurring, period_operating_gain_minor=cash_delta,
                      period_gain_after_deployment_minor=cash_delta-fixed)
        if technical and cash_delta > 0:
            delta = window[1] - window[0]
            days = Fraction(delta.days) + Fraction(delta.seconds*1_000_000 + delta.microseconds, 86_400_000_000)
            report["payback_days_at_observed_rate"] = fraction_value(days * fixed / cash_delta)
        if technical and signed:
            report["commercial_conclusion"] = "buyer_accepted_scoped_trial"
        elif technical and cash_delta > 0 and cash_delta >= fixed:
            report["commercial_conclusion"] = "measured_cost_recovery_in_observation_window"
        report["paired_receipts_sha256"] = pairs_digest(meta["batches"])
    except (EvidenceError, KeyError, TypeError, ValueError, OSError, OverflowError) as exc:
        report["evidence_issue"] = str(exc)
    report["evidence_file_sha256"] = bundle.used
    return report


def pairs_digest(pairs):
    return rows_digest((r["batch_id"], r["incumbent"]["sha256"], r["candidate"]["sha256"]) for r in pairs)


def rows_digest(rows):
    return hashlib.sha256(json.dumps(sorted(rows), ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def public_receipt(report):
    # Explicit scalar/aggregate whitelist keeps names, dates, files, digests and exceptions private.
    keys = ("technical_status", "technical_criterion", "commercial_conclusion", "wait_comparison",
            "accepted_job_gain", "paired_batches", "jobs_per_arm", "coverage",
            "outcomes", "late_batches", "mean_batch_makespan_ms", "mean_observed_blocked_ms",
            "mean_equivalent_batch_wait_displaced_ms", "buyer_decision")
    result = {key:report[key] for key in keys if key in report}
    result["evidence_complete"] = "evidence_issue" not in report
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--public", action="store_true", help="Write only deidentified operational aggregates")
    args = parser.parse_args()
    result = evaluate(args.manifest)
    payload = public_receipt(result) if args.public else result
    with os.fdopen(os.open(args.output, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600), "w") as out:
        json.dump(payload, out, indent=2, sort_keys=True, allow_nan=False)
        out.write("\n")
    return int("evidence_issue" in result)


if __name__ == "__main__":
    raise SystemExit(main())
