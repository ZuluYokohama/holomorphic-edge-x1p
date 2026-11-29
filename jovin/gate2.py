"""Independently replay the live Adreno Gate 2 evidence."""

from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path

from .evidence import (
    ARENA_LIMIT_BYTES,
    DISK_LIMIT_BYTES,
    MAX_OUTPUT_BYTES,
    canonical,
    check_reference,
    digest,
    file_digest,
    pe_machine,
    strict_json,
)
from .gate1 import (
    KERNEL,
    U128_MAX,
    VERIFIER,
    decimal,
    hard_up_free,
    natural,
    read_witness,
    require,
    score,
    source_identity,
)

COORDINATOR = "hx1p_gate2.exe"
BUILD_MANIFEST = "gate2_manifest.json"
REPORT_SCHEMA = "hhx-edge-x1p.gate2-report.v1"
NATIVE_SCHEMA = "hhx.gate2.native.v1"
BUILD_SCHEMA = "hhx-edge-x1p.gate2-build.v1"
FIXTURES = "fixtures/gate2"
SEED = "20261129"
STALL_SEED = str(0x0123456789ABCDEF)
FINGERPRINT = re.compile(r"[0-9a-f]{16}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
HAS_CANDIDATE, NONFINITE, STAGNATED, REVERSED = 1, 2, 4, 8
BASELINE32, CHECK40, CHECK48, STRIKE40, STRIKE48 = 1, 2, 4, 8, 16
U64_MASK = (1 << 64) - 1


@dataclass(frozen=True)
class Profile:
    id: str
    case: str
    chains: int
    steps: int = 64
    seed: str = SEED
    reverse: bool = False


PROFILES = (
    Profile("standard-192", "standard", 192),
    Profile("partial-tail-229", "partial-tail", 229),
    Profile("stall-baseline-32", "stall", 229, 32, STALL_SEED),
    Profile("stall-first-strike-40", "stall", 229, 40, STALL_SEED),
    Profile("stall-second-strike-48", "stall", 229, 48, STALL_SEED),
    Profile("stall-all-zero-64", "stall", 229, 64, STALL_SEED),
    Profile("wide-cost", "wide", 229),
    Profile("weight-ratio", "ratio", 192),
    Profile("reverse-standard", "standard", 229, reverse=True),
    Profile("reverse-small", "small", 192, reverse=True),
)


def wanted_cases() -> tuple[str, ...]:
    return tuple(dict.fromkeys(profile.case for profile in PROFILES))


def wanted_reverse() -> tuple[str, ...]:
    return tuple(dict.fromkeys(profile.case for profile in PROFILES if profile.reverse))


def trials() -> tuple[tuple[Profile, int], ...]:
    return tuple((profile, stride) for profile in PROFILES for stride in (profile.chains, 64))


def trial_id(profile: Profile, stride: int) -> str:
    return f"{profile.id}-{'fused' if stride == profile.chains else 'sliced'}"


def case_detail(path: Path) -> dict:
    clauses = []
    for line in path.read_bytes().decode("ascii").splitlines():
        fields = line.split()
        if not fields or fields[0] == "c":
            continue
        require(len(fields) >= 3 and fields[-1] == "0", "Invalid Gate 2 WCNF terminator")
        weight = 0 if fields[0] == "h" else decimal(fields[0], U64_MASK)
        require(fields[0] == "h" or weight > 0, "Invalid Gate 2 WCNF weight")
        literals = {int(token) for token in fields[1:-1]}
        require(all(1 <= abs(literal) <= 16 for literal in literals), "Gate 2 fixture exceeds bounded oracle scope")
        positive = sum(1 << (literal - 1) for literal in literals if literal > 0)
        negative = sum(1 << (-literal - 1) for literal in literals if literal < 0)
        clauses.append((weight, positive, negative))
    require(1 <= len(clauses) <= 64, "Invalid Gate 2 WCNF clause count")
    variables = max((positive | negative).bit_length() for _, positive, negative in clauses)
    costs = [cost for model in range(1 << variables) if (cost := score(model, clauses)) is not None]
    return {"variables": variables, "clauses": clauses, "feasible_assignments": len(costs),
            "optimum": min(costs) if costs else None}


def scan_cases(base: Path, values: object, source: dict) -> dict:
    require(isinstance(values, dict) and set(values) == set(wanted_cases()), "Gate 2 corpus changed")
    cases = {}
    for name, artifact in values.items():
        path = check_reference(base, artifact)
        require(artifact["path"] == f"inputs/{name}.wcnf", "Gate 2 fixture identity changed")
        source_identity(source, f"{FIXTURES}/{name}.wcnf", artifact)
        details = case_detail(path)
        require((details["optimum"] is None) == (name == "stall"), "Frozen fixture does not satisfy its oracle premise")
        if name == "wide":
            require(details["optimum"] >= 1 << 44, "Wide fixture did not cross the legacy 44-bit cut")
        if name == "ratio":
            weights = {weight for weight, _, _ in details["clauses"] if weight > 0}
            require(any(1_000_000 * weight in weights for weight in weights), "Fixture lacks an exact weight ratio of 1e6")
        cases[name] = details
    return cases


def exact_witness_cost(path: Path) -> int:
    rows = path.read_bytes().splitlines()
    require(bool(rows) and rows[0].startswith(b"o "), "Exact witness cost line is missing")
    return decimal(rows[0][2:].decode("ascii"), U128_MAX)


def replay_process(base: Path, observation: object, case: dict, witness: Path, argv: list[str]) -> int:
    require(isinstance(observation, dict) and observation.get("argv") == argv
            and type(observation.get("exit_code")) is int and observation["exit_code"] == 0,
            "Standalone verifier did not validate the exact staged witness command")
    stdout = check_reference(base, observation.get("stdout"))
    stderr = check_reference(base, observation.get("stderr"))
    require(max(stdout.stat().st_size, stderr.stat().st_size) <= MAX_OUTPUT_BYTES, "Verifier output exceeded its cap")
    cost = exact_witness_cost(witness)
    read_witness(witness, stdout, case, cost)
    return cost


def same_bytes(left: object, right: object) -> bool:
    return (isinstance(left, dict) and isinstance(right, dict) and natural(left.get("bytes"), minimum=1)
            and isinstance(left.get("sha256"), str) and SHA256.fullmatch(left["sha256"]) is not None
            and all(left[key] == right.get(key) for key in ("bytes", "sha256")))


def validate_assets(base: Path, report: dict, source: dict, gate1_path: Path) -> dict:
    require(report.get("gate1_sha256") == file_digest(gate1_path), "Gate 2 did not bind the passing Gate 1 report")
    seal = report.get("gate1_receipt_sha256")
    require(isinstance(seal, str) and SHA256.fullmatch(seal) is not None, "Gate 2 must bind the exact Gate 1 receipt")
    gate1 = strict_json(gate1_path.read_bytes())
    require(isinstance(gate1, dict) and gate1.get("schema") == "hhx-edge-x1p.gate1-report.v1" and gate1.get("status") == "pass"
            and gate1.get("summary", {}).get("passed_runs") == 240, "Missing passing Gate 1 pilot")
    assets = report.get("assets")
    require(isinstance(assets, dict) and set(assets) == {"coordinator", "verifier", "kernel", "build_manifest", "build_log"},
            "Gate 2 asset set changed")
    build = strict_json(check_reference(base, assets["build_manifest"]).read_bytes())
    require(isinstance(build, dict) and build.get("schema") == BUILD_SCHEMA and build.get("source_sha256") == source["source_sha256"],
            "Gate 2 coordinator build is not bound to active enrollment")
    check_reference(base, assets["build_log"])
    require(same_bytes(assets["build_log"], build.get("build_log")), "Gate 2 build log differs from the manifest")
    built = build.get("artifacts")
    require(isinstance(built, dict) and same_bytes(assets["coordinator"], built.get(COORDINATOR)), "Gate 2 coordinator differs from build")
    for name, filename in (("coordinator", COORDINATOR), ("verifier", VERIFIER)):
        path = check_reference(base.parent, assets[name])
        require(assets[name]["path"] == f"bin/{filename}" and pe_machine(path) == 0xAA64,
                f"Gate 2 did not use the shared native ARM64 binary: {filename}")
    require(assets["verifier"] == gate1["assets"]["verifier"], "Gate 2 did not reuse the sealed Gate 1 verifier")
    check_reference(base, assets["kernel"])
    require(report.get("kernel_source") == KERNEL, "Gate 2 did not use the enrolled Adreno kernel")
    source_identity(source, KERNEL, assets["kernel"])
    runtime = report.get("opencl_runtime")
    expected = gate1["qnn_runtime"]["after"]["OpenCL.dll"]
    require(isinstance(runtime, dict) and runtime.get("before") == runtime.get("after") == expected
            and build.get("runtime", {}).get("OpenCL.dll") == expected, "Native OpenCL identity changed from sealed Gate 1")
    return assets


def verify_reverse_inputs(base: Path, report: dict, source: dict, cases: dict, original_bin: Path) -> dict:
    inputs = report.get("reverse_inputs")
    require(isinstance(inputs, dict) and set(inputs) == set(wanted_reverse()), "Reverse seed controls are incomplete")
    costs = {}
    for name, row in inputs.items():
        require(isinstance(row, dict), "Invalid reverse witness identity")
        artifact = row.get("witness")
        witness = check_reference(base, artifact)
        require(artifact["path"] == f"inputs/{name}.reverse.witness", "Reverse witness staging path changed")
        source_identity(source, f"{FIXTURES}/{name}.reverse.witness", artifact)
        original_gate = original_bin.parent / base.name
        args = [str(original_bin / VERIFIER), str(original_gate / f"inputs/{name}.wcnf"), str(original_gate / artifact["path"])]
        costs[name] = replay_process(base, row.get("verification"), cases[name], witness, args)
    return costs


def seed_bits(seed: int, chain_id: int) -> int:
    z = (seed + 0x9E3779B97F4A7C15 * (chain_id + 1) + 0xBF58476D1CE4E5B9 * 10) & U64_MASK
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & U64_MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & U64_MASK
    return z ^ (z >> 31)


def fp32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def milestone_bits(steps: int, bits: tuple[int, ...]) -> int:
    levels = (32, 40, 48)
    require(all(natural(bit) and bit <= 0xFFFFFFFF and (steps >= step or bit == 0)
                for bit, step in zip(bits, levels, strict=True)), "Residual checkpoint did not match its step")
    r32, r40, r48 = (struct.unpack("<f", struct.pack("<I", bit))[0] for bit in bits)
    require(all(math.isfinite(value) and value >= 0 for value in (r32, r40, r48)), "Nonfinite or negative hard residual")
    strike40 = steps >= 40 and r40 > fp32(0.0001) and r40 > fp32(fp32(0.95) * r32)
    strike48 = steps >= 48 and strike40 and r48 > fp32(0.0001) and r48 > fp32(fp32(0.95) * r40)
    return (int(steps >= 32) * BASELINE32 | int(steps >= 40) * CHECK40 | int(steps >= 48) * CHECK48
            | int(strike40) * STRIKE40 | int(strike48) * STRIKE48)


def trace_chain(row: object, index: int, profile: Profile, case: dict) -> tuple[tuple, int | None]:
    require(isinstance(row, dict) and row.get("chain_id") == index, "Global chain IDs were duplicated or reordered")
    computed_seed = seed_bits(int(profile.seed), index)
    require(row.get("seed_bits") == f"{computed_seed:016x}", "Independent SplitMix global-chain seed mismatch")
    steps, evaluations, flags = (row.get(key) for key in ("steps", "eval_count", "flags"))
    require(natural(flags) and flags <= 15 and not flags & NONFINITE, "Invalid or nonfinite per-chain flags")
    residuals = tuple(row.get(f"residual_{step}_bits") for step in (32, 40, 48))
    require(natural(steps, minimum=1) and steps == (48 if flags & STAGNATED else profile.steps)
            and steps <= profile.steps and evaluations == (steps + 7) // 8, "Invalid per-chain steps or evaluations")
    observed = milestone_bits(steps, residuals)
    require(row.get("milestones") == observed and bool(observed & STRIKE48) == bool(flags & STAGNATED),
            "Raw residual checkpoints do not reproduce the recorded stagnation strikes")
    require(bool(flags & REVERSED) == (profile.reverse and index % 4 == 0), "Reverse assignment did not match its verified cohort")
    if profile.case == "stall":
        expected = {32: BASELINE32, 40: BASELINE32 | CHECK40 | STRIKE40, 48: 31, 64: 31}[profile.steps]
        require(observed == expected and not flags & HAS_CANDIDATE, "Hard-stalled control missed its baseline or strike")
    if flags & HAS_CANDIDATE:
        assignment = row.get("assignment")
        require(isinstance(assignment, str) and len(assignment) == case["variables"] and set(assignment) <= {"0", "1"}
                and row.get("assignment_zero") is False, "Candidate assignment did not survive device readback")
        mask = sum(1 << n for n, bit in enumerate(assignment) if bit == "1")
        cost = decimal(row.get("cost"))
        require(score(mask, case["clauses"]) == cost, "Per-chain assignment and full-width cost failed independent replay")
    else:
        require(row.get("cost") is None and row.get("assignment") is None and row.get("assignment_zero") is True,
                "No-candidate lane did not retain zero device assignments")
        cost = None
    parts = tuple((number >> shift) & 0xFFFFFFFF for number, width in ((cost or 0, 128), (computed_seed, 64))
                  for shift in range(0, width, 32))
    return (steps, evaluations, flags, *parts, observed, *residuals), cost


def verify_trace(value: dict, profile: Profile, case: dict) -> tuple[str, dict | None]:
    rows = value.get("trace")
    require(isinstance(rows, list) and len(rows) == profile.chains, "Native trace omitted global chain rows")
    fingerprint = 0xCBF29CE484222325
    totals = {key: 0 for key in ("eval_count", "stagnated_at_48", "host_verified", "zero_device_assignments",
                                "abstentions_no_witness", "baseline_at_32", "checked_at_40", "checked_at_48",
                                "strikes_at_40", "strikes_at_48", "reverse_used", "wide_candidates_above_2p44")}
    candidates, high = [], []
    for index, row in enumerate(rows):
        words, cost = trace_chain(row, index, profile, case)
        for word in words:
            fingerprint = ((fingerprint ^ word) * 0x100000001B3) & U64_MASK
        stalled, reversed_chain = bool(words[2] & STAGNATED), bool(words[2] & REVERSED)
        totals["stagnated_at_48"] += stalled
        totals["reverse_used"] += reversed_chain
        totals["eval_count"] += words[1]
        totals["host_verified"] += cost is not None
        totals["zero_device_assignments"] += cost is None
        totals["abstentions_no_witness"] += stalled and cost is None
        for field, bit in (("baseline_at_32", BASELINE32), ("checked_at_40", CHECK40), ("checked_at_48", CHECK48),
                           ("strikes_at_40", STRIKE40), ("strikes_at_48", STRIKE48)):
            totals[field] += bool(words[9] & bit)
        if cost is not None:
            candidates.append((cost, index))
            if cost >= 1 << 44:
                high.append((cost, index))
    totals["wide_candidates_above_2p44"] = len(high)
    require(all(value.get(field) == total for field, total in totals.items()), "Per-chain counters do not match aggregate telemetry")
    require(value.get("chain_trace_fingerprint") == f"{fingerprint:016x}", "Raw 13-plane fingerprint differs from independent replay")
    best = min(candidates, default=None)
    first_wide = high[0][1] if high else None
    distinct = len({cost for cost, _ in high}) > 1
    counterexample = bool(best and distinct and best[0] >= 1 << 44 and best[1] != first_wide)
    require(value.get("wide_distinct_above_2p44") is distinct and value.get("wide_first_chain") == first_wide
            and value.get("wide_clamp_counterexample") is counterexample, "Wide-cost counterexample does not match raw candidate order")
    if profile.case == "wide":
        require(counterexample and len(high) == profile.chains, "Wide election did not distinguish candidates a 44-bit clamp ties")
    return digest(canonical(rows)), rows[best[1]] if best else None


def dispatch_observations(value: dict, profile: Profile, stride: int, case: dict, reverse_cost: int | None) -> None:
    require(value.get("schema") == NATIVE_SCHEMA and value.get("passed") is True
            and value.get("native_arm64") is True and value.get("stage") == "passed"
            and value.get("device_stage") == "completed", "Native Adreno trial did not pass")
    expected = (profile.chains, stride, profile.seed, profile.steps, profile.reverse)
    fields = ("chains", "batch_stride", "seed", "max_steps", "reverse_requested")
    require(tuple(value.get(key) for key in fields) == expected and value.get("reverse_requested") is profile.reverse,
            "Native Adreno request changed")
    dispatches = (profile.chains + stride - 1) // stride
    padding = stride * dispatches - profile.chains
    require(value.get("chains_completed") == profile.chains and value.get("dispatches") == dispatches
            and value.get("padded_lanes_clean") == value.get("padded_lanes_checked") == padding,
            "Native dispatch totals or clean tail padding disagree with the frozen grid")
    flags = ("ordering_verified", "finite", "unified_memory", "gpu_guards_intact", "host_canaries_intact", "head_guard_page",
             "tail_guard_page", "head_canary_falsified", "tail_canary_falsified", "canary_restored", "canary_falsification",
             "process_peak_measured", "trace_valid", "trace_winner_matches", "strict_math", "fp_contract_off", "synthetic_wide_selection")
    require(all(value.get(key) is True for key in flags), "Guard, trace, FP or map-order control failed")
    require(value.get("canary_hex") == "C0DEC0FFEE74D37F", "Unexpected native canary value")
    for side in ("head", "tail"):
        require(all(value.get(f"{side}_guard_{key}") == expected for key, expected in
                    (("state", 8192), ("allocation_protect", 1), ("protect", 0), ("bytes", 4096))),
                "The native guard page was not a reserved no-access page")
    require(value.get("mem_flags") == 17 and value.get("map_write_flag") == 2 and value.get("map_read_flag") == 1
            and value.get("map_writes") == dispatches + 1 and value.get("map_reads") == dispatches
            and value.get("unmap_fences") == 2 * dispatches + 1 and value.get("kernel_fences") == dispatches,
            "Adreno map/fence counters did not track dispatches")
    require(natural(value.get("kernel_ns"), minimum=1) and natural(value.get("gpu_buffer_bytes"), minimum=1)
            and natural(value.get("process_peak_working_set_bytes"), minimum=1)
            and natural(value.get("arena_high_water_bytes"), minimum=1) and value.get("arena_reserved_bytes") == ARENA_LIMIT_BYTES
            and natural(value.get("accounted_bytes"), minimum=value["gpu_buffer_bytes"] + value["arena_high_water_bytes"])
            and value["accounted_bytes"] <= ARENA_LIMIT_BYTES, "Native memory or GPU profiling evidence is invalid")
    require(isinstance(value.get("device_name"), str) and "X1-45" in value["device_name"]
            and isinstance(value.get("driver"), str) and bool(value["driver"]) and value.get("opencl_status") == 0
            and value.get("build_options") == value.get("observed_build_options") == "-cl-std=CL1.2",
            "Actual Adreno X1-45 driver and stable build options are missing")
    require(value.get("free_variables") == len(hard_up_free(case)), "Device free-variable domain differs from independent Hard-UP")
    require(value.get("reverse_file_verified") is profile.reverse
            and all(value.get(field) == int(profile.reverse) for field in ("reverse_reads", "reverse_received", "reverse_accepted")),
            "Reverse publication did not use exactly one independently verified input")
    if profile.reverse:
        require(decimal(value.get("reverse_cost")) == reverse_cost, "Reverse publication cost changed")
    else:
        require(value.get("reverse_cost") is None, "Baseline silently used a reverse publication")


def inspect_attempt(base: Path, row: dict, profile: Profile, stride: int, report: dict,
                    case: dict, reverse_cost: int | None, original_bin: Path) -> dict:
    identity = trial_id(profile, stride)
    trial_path = f"trials/{identity}"
    require(isinstance(row, dict) and row.get("id") == identity, "Gate 2 trial order or identity changed")
    assets = report["assets"]
    original_base = original_bin.parent / base.name
    original_witness = original_base / trial_path / "output.witness"
    original_fixture = original_base / f"inputs/{profile.case}.wcnf"
    reverse = str(original_base / f"inputs/{profile.case}.reverse.witness") if profile.reverse else "-"
    argv = [str(original_bin / COORDINATOR), str(original_fixture), str(original_base / assets["kernel"]["path"]),
            str(profile.chains), str(stride), profile.seed, str(profile.steps), reverse, str(original_witness)]
    require(row.get("argv") == argv and row.get("coordinator_sha256") == assets["coordinator"]["sha256"]
            and row.get("verifier_sha256") == assets["verifier"]["sha256"], "Gate 2 trial arguments or binaries changed")
    stdout = check_reference(base, row.get("stdout"))
    stderr = check_reference(base, row.get("stderr"))
    require(row["stdout"]["path"] == f"{trial_path}/stdout.log" and row["stderr"]["path"] == f"{trial_path}/stderr.log"
            and max(stdout.stat().st_size, stderr.stat().st_size) <= MAX_OUTPUT_BYTES,
            "Gate 2 process log path or size changed")
    require(natural(row.get("elapsed_ns"), minimum=1) and type(row.get("exit_code")) is int, "Gate 2 process outcome is absent")
    result = {"id": identity, "status": "fail"}
    try:
        require(row["exit_code"] == 0, f"Native trial exited {row['exit_code']}")
        value = strict_json(stdout.read_bytes())
        require(isinstance(value, dict), "Invalid native trial result")
        dispatch_observations(value, profile, stride, case, reverse_cost)
        trace_digest, winner = verify_trace(value, profile, case)
        found = profile.case != "stall"
        require(value.get("found") is found and value.get("witness_written") is found and (winner is not None) == found,
                "Unexpected native candidate disposition")
        if found:
            path = check_reference(base, row.get("witness"))
            require(row["witness"]["path"] == f"{trial_path}/output.witness", "Output witness path changed")
            exact = replay_process(base, row.get("verification"), case, path,
                                   [str(original_bin / VERIFIER), str(original_fixture), str(original_witness)])
            require(exact == decimal(value.get("cost")) == decimal(winner["cost"]) and case["optimum"] <= exact
                    and value.get("chain_id") == winner["chain_id"]
                    and path.read_bytes().splitlines()[2][2:] == winner["assignment"].encode("ascii"),
                    "Winning native chain, assignment, or objective differs from independent reduction")
            if profile.case in {"wide", "ratio"}:
                require(exact == case["optimum"], "Full-width or weight-ratio control missed its independent optimum")
        else:
            require(row.get("witness") is None and row.get("verification") is None and value.get("cost") is None
                    and value.get("chain_id") is None and not (base / trial_path / "output.witness").exists(),
                    "Hard-stalled zero-output branch produced a candidate")
        comparable = {key: value[key] for key in ("found", "cost", "chain_id", "chain_trace_fingerprint", "eval_count",
                                                  "stagnated_at_48", "chains_completed", "host_verified", "device_name", "driver")}
        return {"id": identity, "status": "pass", "comparable": {**comparable, "trace_sha256": trace_digest}}
    except (ValueError, UnicodeError, KeyError) as error:
        return {**result, "reason": str(error)}


def evaluate_pairs(results: list[dict]) -> dict:
    pairs = []
    for profile, (left, right) in zip(PROFILES, zip(results[::2], results[1::2], strict=True), strict=True):
        concordant = left["status"] == right["status"] == "pass" and left["comparable"] == right["comparable"]
        pairs.append({"profile": profile.id, "chains": profile.chains, "fused_stride": profile.chains,
                      "sliced_stride": 64, "equal_trace": concordant})
    return {"pairs": pairs, "passed_pairs": sum(row["equal_trace"] for row in pairs),
            "trial_count": len(results), "passed_trials": sum(row["status"] == "pass" for row in results)}


def analyze_gate2(base: Path, report: dict, active_source: dict, gate1_report_path: Path) -> dict:
    require(isinstance(report, dict) and report.get("schema") == REPORT_SCHEMA and report.get("python_platform") == "win-arm64",
            "Invalid Gate 2 native report schema or platform")
    for field in ("source_sha256", "ast_sha256", "control_graph_sha256"):
        require(report.get(field) == active_source[field], f"Gate 2 differs from active enrollment {field}")
    validate_assets(base, report, active_source, gate1_report_path)
    cases = scan_cases(base, report.get("cases"), active_source)
    attempts = report.get("attempts")
    jobs = trials()
    require(isinstance(attempts, list) and len(attempts) == len(jobs), "Not all fused and sliced trials were captured")
    if report.get("attempts_capture") is not None:
        captured = check_reference(base, report["attempts_capture"]).read_bytes()
        require(captured.endswith(b"\n") and [strict_json(line) for line in captured.split(b"\n")[:-1]] == attempts,
                "Trial capture differs from the report manifest")
    first = attempts[0]
    require(isinstance(first, dict) and isinstance(first.get("argv"), list) and first["argv"]
            and isinstance(first["argv"][0], str), "Invalid Gate 2 command observations")
    bin_path = Path(first["argv"][0]).parent
    require(bin_path.is_absolute() and bin_path.name == "bin", "Gate 2 commands lack shared bin identity")
    reverse_costs = verify_reverse_inputs(base, report, active_source, cases, bin_path)
    results = [inspect_attempt(base, row, profile, stride, report, cases[profile.case], reverse_costs.get(profile.case), bin_path)
               for row, (profile, stride) in zip(attempts, jobs, strict=True)]
    summary = evaluate_pairs(results)
    size = report.get("disk_bytes")
    require(natural(size, minimum=1) and report.get("disk_limit_bytes") == DISK_LIMIT_BYTES, "Gate 2 storage evidence is invalid")
    status = "pass" if summary["passed_pairs"] == len(PROFILES) and size < DISK_LIMIT_BYTES else "fail"
    return {"results": results, "summary": summary, "status": status}


def validate_gate2(report_path: Path, active_source: dict, gate1_report_path: Path) -> dict:
    report = strict_json(report_path.read_bytes())
    analysis = analyze_gate2(report_path.parent, report, active_source, gate1_report_path)
    require(all(report.get(key) == value for key, value in analysis.items()), "Gate 2 report differs from offline replay")
    return report
