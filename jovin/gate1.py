"""Replay the frozen native pilot design, witness costs, and hardware controls."""

from __future__ import annotations

import math
import re
from fractions import Fraction
from pathlib import Path

from .evidence import (
    DISK_LIMIT_BYTES,
    MAX_OUTPUT_BYTES,
    EvidenceError,
    check_reference,
    file_digest,
    pe_machine,
    strict_json,
)

REPORT_SCHEMA = "hhx-edge-x1p.gate1-report.v1"
RUN_SCHEMA = "hhx-edge-x1p.gate1-run.v1"
PILOT_SCHEMA = "hhx-edge-x1p-pilot.v1"
CASE_ROOT = "fixtures/gate1"
ARM_NAMES = ("A", "B", "C", "D")
DEADLINES = (1000, 5000, 15000)
CASE_COUNT = 20
U64_MAX = (1 << 64) - 1
U128_MAX = (1 << 128) - 1
COORDINATOR = "hx1p_gate1.exe"
VERIFIER = "hhx_wcnf_verify.exe"
KERNEL = "kernels/hx1p_adreno_swarm_soa.cl"
BUILD_MANIFEST = "gate1_manifest.json"


def natural(value: object, *, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def decimal(value: object, upper: int = U128_MAX) -> int:
    if not isinstance(value, str) or re.fullmatch(r"0|[1-9][0-9]{0,38}", value) is None:
        raise EvidenceError("Expected a canonical decimal integer string")
    integer = int(value)
    if integer > upper:
        raise EvidenceError("Decimal integer exceeds its declared precision")
    return integer


def require(check: bool, detail: str) -> None:
    if not check:
        raise EvidenceError(detail)


def parse_wcnf(raw: bytes, variables: int) -> tuple[tuple[int, int, int], ...]:
    require(type(variables) is int and 1 <= variables <= 16, "Invalid pilot variable count")
    clauses = []
    for line in raw.decode("ascii").splitlines():
        fields = line.split()
        if not fields or fields[0] == "c":
            continue
        weight = 0 if fields[0] == "h" else decimal(fields[0], U64_MAX)
        require(fields[0] == "h" or weight > 0, "Invalid WCNF weight")
        require(len(fields) >= 3 and fields[-1] == "0", "Missing WCNF terminator")
        literals = tuple(int(token) for token in fields[1:-1])
        require(all(1 <= abs(literal) <= variables for literal in literals), "WCNF literal is out of range")
        positive = sum(1 << (literal - 1) for literal in set(literals) if literal > 0)
        negative = sum(1 << (-literal - 1) for literal in set(literals) if literal < 0)
        clauses.append((weight, positive, negative))
    require(1 <= len(clauses) <= 64 and any(row[0] == 0 for row in clauses), "Invalid pilot clause count")
    return tuple(clauses)


def score(assignment: int, clauses: tuple[tuple[int, int, int], ...]) -> int | None:
    cost = 0
    for weight, positive, negative in clauses:
        if assignment & positive or ~assignment & negative:
            continue
        if weight == 0:
            return None
        cost += weight
    return cost


def hard_up_free(case: dict) -> set[int]:
    known, positive_values = 0, 0
    while True:
        before = known
        for weight, positive, negative in case["clauses"]:
            if weight != 0 or positive_values & positive or (known & ~positive_values) & negative:
                continue
            live = (positive | negative) & ~known
            require(bool(live), "Independent hard propagation contradicted a frozen feasible fixture")
            if live.bit_count() == 1:
                known |= live
                positive_values |= live & positive
        if known == before:
            return {var for var in range(1, case["variables"] + 1) if not known & (1 << (var - 1))}


def source_identity(source: dict, path: str, reference: dict) -> None:
    enrolled = next((row for row in source["files"] if row["path"] == path), None)
    require(enrolled is not None and all(enrolled[field] == reference[field] for field in ("bytes", "sha256")),
            f"Archived input differs from enrollment: {path}")


def read_corpus(base: Path, manifest_ref: dict, fixture_refs: dict, source: dict) -> list[dict]:
    manifest_path = check_reference(base, manifest_ref)
    source_identity(source, f"{CASE_ROOT}/manifest.json", manifest_ref)
    manifest = strict_json(manifest_path.read_bytes())
    require(isinstance(manifest, dict) and manifest.get("schema") == PILOT_SCHEMA,
            "Invalid pilot corpus schema")
    cases = manifest.get("cases")
    require(isinstance(cases, list) and len(cases) == CASE_COUNT and isinstance(fixture_refs, dict)
            and len(fixture_refs) == CASE_COUNT, "Pilot must preserve all twenty frozen cases")
    result = []
    for index, case in enumerate(cases, start=1):
        case_id = f"case-{index:02d}"
        filename = f"{case_id}.wcnf"
        require(isinstance(case, dict) and case.get("id") == case_id and case.get("file") == filename,
                "Pilot manifest case identities or order changed")
        decimal(case.get("seed"), U64_MAX)
        optimum = decimal(case.get("optimum"))
        require(optimum > U64_MAX, "A pilot fixture did not exercise a full-width cost")
        artifact = fixture_refs.get(case_id)
        path = check_reference(base, artifact)
        source_identity(source, f"{CASE_ROOT}/{filename}", artifact)
        require(artifact["sha256"] == case.get("sha256") and artifact["bytes"] == case.get("bytes"),
                f"Pilot manifest does not match {case_id}")
        clauses = parse_wcnf(path.read_bytes(), case.get("variables"))
        costs = [cost for assignment in range(1 << case["variables"])
                 if (cost := score(assignment, clauses)) is not None]
        require(bool(costs) and min(costs) == optimum and len(costs) == case.get("feasible_assignments"),
                f"Independent optimum or feasible count differs for {case_id}")
        result.append({**case, "clauses": clauses})
    return result


def schedule(cases: list[dict]) -> list[tuple[dict, int, str]]:
    jobs = []
    for case_index, case in enumerate(cases):
        for deadline_index, budget in enumerate(DEADLINES):
            rotation = (case_index + deadline_index) % len(ARM_NAMES)
            jobs.extend((case, budget, arm) for arm in ARM_NAMES[rotation:] + ARM_NAMES[:rotation])
    return jobs


def read_witness(log: Path, verification: Path, case: dict, claimed: int) -> bytes:
    rows = log.read_bytes().splitlines()
    require(len(rows) == 3 and rows[0] == f"o {claimed}".encode("ascii")
            and rows[1] in {b"s OPTIMUM FOUND", b"s SATISFIABLE"} and rows[2].startswith(b"v "),
            "Credited witness did not contain one objective, status, and assignment")
    bits = rows[2][2:]
    require(len(bits) == case["variables"] and set(bits) <= {ord("0"), ord("1")},
            "Credited witness assignment length or characters are invalid")
    model = sum(1 << i for i, bit in enumerate(bits) if bit == ord("1"))
    require(score(model, case["clauses"]) == claimed, "Independent exact witness replay failed")
    require(rows[1] != b"s OPTIMUM FOUND" or claimed == decimal(case["optimum"]),
            "Witness claimed an optimum above independent enumeration")
    pattern = (rb"\[VERIFY PASS\] hard_violations=0 soft_cost=" + str(claimed).encode("ascii")
               + rb" arena_high_water_bytes=([0-9]+)\r?\n")
    verdict = re.fullmatch(pattern, verification.read_bytes())
    require(verdict is not None and 0 < int(verdict[1]) <= 64 * 1024 * 1024,
            "Separate native witness verifier did not confirm the same full-width cost")
    return bits


def qpc_clock(value: object, arm: str) -> dict:
    fields = ("frequency", "origin", "cpu_start", "cpu_search_entered", "cpu_workers", "accelerator_start",
              "htp_start", "verification_start", "first_verified", "finished", "cpu_affinity_mask",
              "accelerator_affinity_mask", "verifier_affinity_mask")
    require(isinstance(value, dict) and all(natural(value.get(key)) for key in fields), "Invalid QPC observation")
    cpu, accelerator = arm != "B", arm != "A"
    require(value["frequency"] > 0 and 0 < value["origin"] <= value["finished"], "Invalid QPC duration")
    require(value["cpu_start"] == (value["origin"] if cpu else 0)
            and value["cpu_start_waited_for_accelerator"] is False, "CPU startup depended on accelerator startup")
    require(value["cpu_workers"] == (4 if cpu else 0)
            and (value["origin"] <= value["cpu_search_entered"] <= value["finished"] if cpu
                 else value["cpu_search_entered"] == 0), "Actual CPU search entry or worker count differs from the arm")
    require(value["cpu_affinity_mask"] == (15 if cpu else 0)
            and value["accelerator_affinity_mask"] == (240 if accelerator else 0)
            and value["verifier_affinity_mask"] == 240, "Wave placement did not match the enrolled cluster masks")
    require(all(natural(value.get(field), minimum=1) for field in ("cpu_l2_bytes", "accelerator_l2_bytes")),
            "Windows did not report separate L2 cache entries for the two affinity masks")
    require(value["origin"] <= value["accelerator_start"] <= value["finished"] if accelerator
            else value["accelerator_start"] == 0, "Accelerator timestamps disagree with the selected arm")
    require(value["origin"] <= value["verification_start"] <= value["finished"]
            and (value["origin"] <= value["htp_start"] <= value["finished"] if arm == "D" else value["htp_start"] == 0),
            "Verifier or HTP startup timestamps disagree with the selected arm")
    return value


def control_observations(value: dict, arm: str, case: dict, clock: dict) -> None:
    adreno, htp, pg = (value.get(name) for name in ("adreno", "htp", "pg"))
    require(all(isinstance(row, dict) for row in (adreno, htp, pg)), "Hardware control observations were omitted")
    accelerator, hybrid, guided = arm != "A", arm in "CD", arm == "D"
    require(adreno.get("initialized") is accelerator and adreno.get("dispatched") is accelerator,
            "Adreno execution disagrees with the selected arm")
    if accelerator:
        require(isinstance(adreno.get("device"), str) and "X1-45" in adreno["device"]
                and adreno.get("buffer_flags") == 17 and natural(adreno.get("kernel_ns"), minimum=1)
                and adreno.get("opencl_status") == 0 and natural(adreno.get("dispatches"), minimum=1)
                and natural(adreno.get("verified_candidates")) and natural(adreno.get("gpu_buffer_bytes"), minimum=1)
                and adreno.get("map_write_flag") == 2 and adreno.get("map_read_flag") == 1
                and all(adreno.get(field) is True for field in ("finite", "ordering_verified", "guards_intact")),
                "Missing live Adreno map/write/read control or verified output")
        stamps = [adreno.get(field) for field in ("setup_finished", "first_dispatch", "last_complete")]
        require(all(natural(tick, minimum=1) for tick in stamps)
                and clock["accelerator_start"] <= stamps[0] <= stamps[1] <= stamps[2] <= clock["finished"],
                "Adreno timestamps did not track an ordered native dispatch")
        if hybrid:
            require(clock["cpu_search_entered"] <= stamps[0], "Hybrid CPU search entered after Adreno setup")
    require(natural(adreno.get("reverse_observed")) and bool(adreno["reverse_observed"]) is hybrid,
            "Reverse publication observation mismatches the arm")
    require(htp.get("active") is guided and htp.get("dcvs_voted") is guided,
            "HTP/DCVS control observed in the wrong arm or absent in D")
    if guided:
        finalized, shape = htp.get("first_finalized_qpc"), htp.get("padded_shape")
        require(htp.get("executions") == htp.get("refined") == 8
                and htp.get("buckets") == htp.get("finalizations") == 1 and htp.get("cache_hits") == 7
                and htp.get("qnn_status") == 0 and htp.get("dcvs_released") is True
                and htp.get("power_mode") == "QNN_HTP_PERF_INFRASTRUCTURE_POWERMODE_PERFORMANCE_MODE"
                and natural(finalized, minimum=1) and clock["htp_start"] <= finalized <= clock["finished"]
                and isinstance(shape, list) and len(shape) == 3
                and all(natural(side, minimum=16) and side % 16 == 0 for side in shape)
                and decimal(htp.get("output_fingerprint"), U64_MAX) > 0,
                "D lacks HTP graph and refinement telemetry")
    fields = ("free_variables", "eligible_events", "applied_events", "variables_applied", "max_selected",
              "abstentions", "unverified_applied")
    require(all(natural(pg.get(key)) for key in fields) and pg.get("unverified_applied") == 0,
            "Invalid PG counts or unverified guidance application")
    require(pg["applied_events"] <= pg["eligible_events"] and pg["variables_applied"] <= pg["applied_events"] * pg["max_selected"]
            and pg["free_variables"] == len(hard_up_free(case)) and pg["max_selected"] <= pg["free_variables"] // 10
            and pg.get("domain_valid") is True and pg.get("initial_flags") == 0
            and pg.get("flags") == int(pg["applied_events"] > 0),
            "PG guidance exceeded its independent domain")
    if not guided:
        require(pg["applied_events"] == pg["variables_applied"] == 0, "PG was applied in a non-guided arm")
    memory = value.get("memory")
    require(isinstance(memory, dict) and memory.get("measured") is True and natural(memory.get("arena_bytes"), minimum=1)
            and memory["arena_bytes"] <= 64 * 1024 * 1024 and natural(memory.get("peak_working_set_bytes"), minimum=1),
            "Native arena cap or process peak working set measurement is unavailable")


def validate_guidance(pg: dict, observations: dict, case: dict, clock: dict, budget: int, arm: str) -> None:
    events = pg.get("events")
    require(isinstance(events, list) and len(events) == pg["applied_events"], "Missing PG application observations")
    free = hard_up_free(case)
    selected_counts = []
    for event in events:
        require(isinstance(event, dict), "PG event is malformed")
        witness = observations.get(event.get("witness"))
        require(arm == "D" and witness is not None and witness[0] == "adreno" and event.get("verified_qpc") == witness[1],
                "PG did not bind to an independently verified Adreno witness")
        applied = event.get("applied_qpc")
        require(natural(applied) and witness[1] <= applied <= clock["finished"]
                and (applied - clock["origin"]) * 1000 <= budget * clock["frequency"],
                "PG application was not subsequent to verification within the deadline")
        selected = event.get("selected")
        require(isinstance(selected, list) and 0 < len(selected) <= len(free) // 10,
                "PG event exceeds its free-variable budget")
        seen = set()
        for item in selected:
            require(isinstance(item, dict) and type(item.get("variable")) is int and item["variable"] in free
                    and item["variable"] not in seen, "PG selected a fixed, repeated, or unknown variable")
            variable = item["variable"]
            seen.add(variable)
            require(item.get("sign") == (1 if witness[2][variable - 1] == ord("1") else -1),
                    "PG variable sign did not match its validated assignment")
            confidence = item.get("confidence")
            require(type(confidence) in (float, int) and math.isfinite(confidence) and 0 <= confidence <= 1,
                    "PG confidence is outside its numerical range")
        selected_counts.append(len(selected))
    require(sum(selected_counts) == pg["variables_applied"] and max(selected_counts, default=0) == pg["max_selected"],
            "PG selected-variable totals disagree with individual events")


def inspect_incidents(base: Path, row: dict) -> dict[str, Path]:
    values = row.get("incidents")
    prefix = row["stdout"]["path"].rsplit("/", 1)[0] + "/incidents/"
    require(isinstance(values, list), "Run incident manifest is absent")
    artifacts = {}
    for value in values:
        path = check_reference(base, value)
        portable = value["path"]
        require(portable.startswith(prefix) and portable[len(prefix):] not in artifacts,
                "Incident artifact escaped its attempt or was duplicated")
        artifacts[portable[len(prefix):]] = path
    incident = base.joinpath(*prefix.rstrip("/").split("/"))
    if incident.is_dir():
        actual = {p.relative_to(incident).as_posix() for p in incident.rglob("*") if p.is_file()}
        require(actual == set(artifacts), "Unrecorded or missing files in a pilot incident directory")
    return artifacts


def inspect_attempt(base: Path, row: object, job: tuple[dict, int, str], index: int) -> dict:
    case, budget, arm = job
    request = {"case": case["id"], "budget_ms": budget, "arm": arm, "seed": case["seed"]}
    require(isinstance(row, dict) and row.get("request") == request, "Frozen paired execution order or inputs changed")
    stdout = check_reference(base, row.get("stdout"))
    stderr = check_reference(base, row.get("stderr"))
    require(row["stdout"]["path"] == f"runs/{index:03d}/stdout.log"
            and row["stderr"]["path"] == f"runs/{index:03d}/stderr.log", "Attempt output paths changed")
    require(max(stdout.stat().st_size, stderr.stat().st_size) <= MAX_OUTPUT_BYTES, "Pilot output exceeded bounds")
    require(natural(row.get("elapsed_ns"), minimum=1), "Attempt lacks measured supervisor elapsed time")
    incident = inspect_incidents(base, row)
    result = {"status": "fail", **request, "cost": None, "ttff_ns": None, "witness_count": 0}
    if type(row.get("exit_code")) is not int or row["exit_code"] != 0:
        return result
    try:
        value = strict_json(stdout.read_bytes())
        require(isinstance(value, dict) and value.get("schema") == RUN_SCHEMA and value.get("passed") is True
                and all(value.get(key) == request[key] for key in ("arm", "budget_ms", "seed")),
                "Native result did not pass or mismatched the request")
        clock = qpc_clock(value.get("clock"), arm)
        control_observations(value, arm, case, clock)
        witnesses, validations = value.get("witnesses"), value.get("validations")
        require(isinstance(witnesses, list) and witnesses and all(isinstance(witness, dict) for witness in witnesses)
                and isinstance(validations, list)
                and len(witnesses) <= len(validations), "Attempt has no credited verified witness or independent validations")
        previous_cost, previous_tick = U128_MAX + 1, clock["origin"]
        credited = []
        verified = {}
        for number, witness in enumerate(validations):
            log_name, verification_name = f"witness-{number:04d}.log", f"verify-{number:04d}.log"
            require(isinstance(witness, dict) and witness.get("log") == log_name
                    and witness.get("verification_log") == verification_name and witness.get("replay_exit") == 0
                    and type(witness.get("credited")) is bool
                    and log_name in incident and verification_name in incident, "Unverified or absent witness logs")
            source = witness.get("source")
            sources = {"A": {"cpu"}, "B": {"adreno"}, "C": {"cpu", "adreno"}, "D": {"cpu", "adreno"}}
            require(source in sources[arm], "Credited witness originated in the wrong arm")
            cost = decimal(witness.get("cost"))
            tick = witness.get("qpc")
            require(natural(tick) and previous_tick <= tick <= clock["finished"] and decimal(case["optimum"]) <= cost,
                    "Verified witness ordering, timing, or cost is invalid")
            bits = read_witness(incident[log_name], incident[verification_name], case, cost)
            verified[log_name] = (source, tick, bits)
            credit = (tick - clock["origin"]) * 1000 <= budget * clock["frequency"] and cost < previous_cost
            require(witness["credited"] is credit, "Witness credit does not follow improvement and deadline policy")
            if credit:
                previous_cost = cost
                credited.append({key: value for key, value in witness.items() if key != "credited"})
            previous_tick = tick
        require(credited == [{key: value for key, value in row.items() if key != "credited"} for row in witnesses],
                "Credited witness list differs from independent validation outcomes")
        require(clock["first_verified"] == witnesses[0]["qpc"], "TTFF does not match the first credited witness")
        validate_guidance(value["pg"], verified, case, clock, budget, arm)
        gpu_count = sum(source == "adreno" for source, _, _ in verified.values())
        pi_reads = value["pg"].get("pi_reads")
        require(value["adreno"].get("verified_candidates") == gpu_count and natural(pi_reads)
                and (pi_reads == 0 if arm in "AB" or gpu_count == 0 else pi_reads > 0),
                "PI use and verified Adreno candidate counts disagree with the observed path")
        if arm == "A":
            require(previous_cost == decimal(case["optimum"]), "CPU-only arm did not reach the independent optimum")
        first = clock["first_verified"] - clock["origin"]
        ttff = (first * 1_000_000_000) // clock["frequency"]
        cpu_lag = (clock["cpu_search_entered"] - clock["origin"]) if arm != "B" else None
        return {**result, "status": "pass", "cost": str(previous_cost), "ttff_ns": ttff,
                "ttff_ticks": first, "qpc_frequency": clock["frequency"], "witness_count": len(witnesses),
                "validated_count": len(validations), "pg_applied_events": value["pg"]["applied_events"],
                "pi_reads": pi_reads, "verified_adreno_count": gpu_count,
                "cpu_start_lag_ns": (cpu_lag * 1_000_000_000) // clock["frequency"] if cpu_lag is not None else None}
    except (ValueError, UnicodeError) as error:
        return {**result, "reason": str(error)}


def paired_summary(results: list[dict]) -> dict:
    groups = {}
    for item in results:
        groups.setdefault((item["case"], item["budget_ms"]), {})[item["arm"]] = item
    comparisons = []
    for (case, budget), arms in groups.items():
        cpu = arms["A"]
        for arm in ("B", "C", "D"):
            other = arms[arm]
            cost_winner, ttff_winner = "unmeasured", "unmeasured"
            if cpu["status"] == other["status"] == "pass":
                left_cost, right_cost = decimal(cpu["cost"]), decimal(other["cost"])
                left_time = Fraction(cpu["ttff_ticks"], cpu["qpc_frequency"])
                right_time = Fraction(other["ttff_ticks"], other["qpc_frequency"])
                cost_winner = "tie" if left_cost == right_cost else "A" if left_cost < right_cost else arm
                ttff_winner = "tie" if left_time == right_time else "A" if left_time < right_time else arm
            comparisons.append({"case": case, "budget_ms": budget, "against": arm, "cost_winner": cost_winner,
                                "ttff_winner": ttff_winner, "cpu_cost": cpu["cost"], "other_cost": other["cost"],
                                "cpu_ttff_ns": cpu["ttff_ns"], "other_ttff_ns": other["ttff_ns"]})
    return {"passed_runs": sum(row["status"] == "pass" for row in results), "run_count": len(results),
            "guided_applications": sum(row.get("pg_applied_events", 0) for row in results),
            "pi_reads": sum(row.get("pi_reads", 0) for row in results),
            "comparisons": comparisons,
            "cpu_only_cost_wins": [row for row in comparisons if row["cost_winner"] == "A"],
            "cpu_only_ttff_wins": [row for row in comparisons if row["ttff_winner"] == "A"]}


def pilot_status(summary: dict, disk: int) -> str:
    return ("pass" if summary["passed_runs"] == summary["run_count"] == CASE_COUNT * len(ARM_NAMES) * len(DEADLINES)
            and summary["guided_applications"] > 0 and summary["pi_reads"] > 0 and disk < DISK_LIMIT_BYTES else "fail")


def build_rows(base: Path, report: dict, source: dict, gate0_report: Path) -> None:
    require(report.get("gate0_sha256") == file_digest(gate0_report), "Pilot does not bind its passing Gate 0 report")
    gate0 = strict_json(gate0_report.read_bytes())
    require(isinstance(gate0, dict) and gate0.get("status") == "pass", "Pilot requires a current passing Gate 0 report")
    assets = report.get("assets")
    require(isinstance(assets, dict) and set(assets) == {"coordinator", "verifier", "kernel", "build_manifest"},
            "Gate 1 assets are missing")
    build_path = check_reference(base, assets["build_manifest"])
    build = strict_json(build_path.read_bytes())
    require(isinstance(build, dict) and build.get("schema") == "hhx-edge-x1p.gate1-build.v1"
            and build.get("source_sha256") == source["source_sha256"]
            and isinstance(build.get("artifacts"), dict), "Gate 1 build is not bound to the enrollment")
    for name, filename in (("coordinator", COORDINATOR), ("verifier", VERIFIER)):
        path = check_reference(base.parent, assets.get(name))
        require(assets[name]["path"] == f"bin/{filename}" and pe_machine(path) == 0xAA64,
                f"Asset was not in the shared native run bin: {filename}")
        built = build["artifacts"].get(filename)
        require(isinstance(built, dict) and all(assets[name][field] == built.get(field) for field in ("sha256", "bytes")),
                f"Run executable differs from the enrolled build: {filename}")
    verifier = gate0["checks"]["wcnf"]["executable"]
    require(all(assets["verifier"][field] == verifier[field] for field in ("sha256", "bytes")),
            "Gate 1 verifier differs from passing Gate 0")
    kernel = assets.get("kernel")
    check_reference(base, kernel)
    kernel_source = report.get("kernel_source")
    require(isinstance(kernel_source, str) and kernel_source.endswith(".cl"), "Missing enrolled OpenCL kernel identity")
    source_identity(source, kernel_source, kernel)
    qnn = report.get("qnn_runtime")
    require(isinstance(qnn, dict) and isinstance(qnn.get("before"), dict) and qnn["before"] == qnn.get("after")
            and qnn["before"] == gate0["runtime_observations"]["after"], "Gate 1 runtime changed from the passing Gate 0")


def validate_command_rows(base: Path, rows: list[dict], report: dict, jobs: list[tuple[dict, int, str]]) -> None:
    bin_dir = None
    qnn_path = report["qnn_runtime"]["before"]["QnnHtp.dll"]["path"]
    assets = report["assets"]
    executable_hashes = {name: assets[name]["sha256"] for name in ("coordinator", "verifier")}
    for index, (row, (case, budget, arm)) in enumerate(zip(rows, jobs, strict=True)):
        argv = row.get("argv") if isinstance(row, dict) else None
        require(isinstance(argv, list) and len(argv) == 9 and all(isinstance(arg, str) for arg in argv)
                and Path(argv[0]).is_absolute() and Path(argv[0]).name == COORDINATOR, "Invalid Gate 1 process arguments")
        original_bin = Path(argv[0]).parent
        bin_dir = original_bin if bin_dir is None else bin_dir
        require(original_bin == bin_dir and bin_dir.name == "bin" and row.get("executables") == executable_hashes,
                "A pilot trial was not tied to the same shared executable identities")
        original_run = bin_dir.parent / base.name
        case_ref = report["cases"][case["id"]]["path"]
        expected = [str(original_run / case_ref), arm, str(budget), case["seed"],
                    str(original_run / assets["kernel"]["path"]), qnn_path, str(bin_dir / VERIFIER),
                    str(original_run / "runs" / f"{index:03d}" / "incidents")]
        require(argv[1:] == expected, "A captured command differed from its paired pilot inputs")


def validate_gate1(report_path: Path, source: dict, gate0_report: Path) -> dict:
    base = report_path.parent
    report = strict_json(report_path.read_bytes())
    require(isinstance(report, dict) and report.get("schema") == REPORT_SCHEMA and report.get("python_platform") == "win-arm64",
            "Invalid Gate 1 report schema or platform")
    for field in ("source_sha256", "ast_sha256", "control_graph_sha256"):
        require(report.get(field) == source[field], f"Gate 1 does not match enrolled {field}")
    build_rows(base, report, source, gate0_report)
    cases = read_corpus(base, report.get("corpus"), report.get("cases"), source)
    jobs = schedule(cases)
    rows = report.get("attempts")
    require(isinstance(rows, list) and len(rows) == len(jobs), "Gate 1 did not preserve all 240 paired invocations")
    capture_path = check_reference(base, report.get("attempts_capture"))
    raw_capture = capture_path.read_bytes()
    require(raw_capture.endswith(b"\n") and [strict_json(line) for line in raw_capture.split(b"\n")[:-1]] == rows,
            "Crash-safe trial capture differs from the final manifest")
    validate_command_rows(base, rows, report, jobs)
    results = [inspect_attempt(base, row, job, index) for index, (row, job) in enumerate(zip(rows, jobs, strict=True))]
    summary = paired_summary(results)
    require(report.get("results") == results and report.get("summary") == summary,
            "Stored Gate 1 analysis differs from offline replay")
    disk = report.get("disk_bytes")
    require(natural(disk, minimum=1) and report.get("disk_limit_bytes") == DISK_LIMIT_BYTES,
            "Storage budget evidence is invalid")
    wanted = pilot_status(summary, disk)
    require(report.get("status") == wanted, "Stored Gate 1 verdict differs from offline replay")
    return report
