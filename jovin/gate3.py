"""Reconstruct the Gate 3 schedule, credited witness curves and statistical ledger."""

from collections import Counter, defaultdict
from pathlib import Path

from .evidence import (
    canonical,
    check_reference,
    digest,
    evidence_file,
    file_digest,
    strict_json,
)
from .gate1 import (
    U64_MAX,
    U128_MAX,
    decimal,
    hard_up_free,
    qpc_clock,
    read_witness,
    require,
    validate_guidance,
)
from .gate3_stats import summarize

FAMILIES = ("F1_SPECTRUM_KCOL", "F2_HAZARD_SENSOR", "F3_COALITION_HYPER", "F4_COUPLED_SEPARATOR")
TIERS = ("medium", "hard", "frontier")
DEADLINES = (10000, 30000)


def credit_energy(clock, first, last, start_signaled, end_signaled, measured):
    for field, snap, signaled in (
        ("origin", first, start_signaled),
        ("active_end", last, end_signaled),
    ):
        if (
            not signaled
            or field not in clock
            or max(abs(snap[k] - clock[field]) for k in ("qpc_before", "qpc_after")) > snap["qpc_hz"] // 8
        ):
            return None, "native_boundary_unavailable_or_over_125ms"
    if not measured["available"]:
        return None, measured["reason"]
    duration = (clock["active_end"] - clock["origin"]) / clock["frequency"]
    if duration <= 0 or not 0.8 <= measured["delta_meter_ms"] / (1000 * duration) <= 1.2:
        return None, "meter_interval_outside_80_to_120_percent_of_active_time"
    require(measured["energy_j"] > 0, "A covered trial needs a positive measured energy delta")
    return measured["energy_j"], None


def energy_evidence(clock, samples, start_signaled, end_signaled):
    from tools.gate3_windows import evaluate_direct_energy, evaluate_energy

    first, last = samples[1], samples[-1]
    pdh = evaluate_energy(first, last)
    direct = evaluate_direct_energy(first["direct_emi"], last["direct_emi"])
    sys_rails = [
        (device["index"], c)
        for device in direct["devices"]
        for c in device["channels"]
        if c["name"].upper() == "SYS" and c["available"]
    ]
    source = "PDH Energy Meter(SYS)"
    joules, reason = credit_energy(clock, first, last, start_signaled, end_signaled, pdh)
    if len(sys_rails) == 1:
        index, channel = sys_rails[0]
        boundaries = []
        for snapshot in (first, last):
            reading = next(device for device in snapshot["direct_emi"]["devices"] if device["index"] == index)
            boundaries.append({**reading, "qpc_hz": snapshot["direct_emi"]["qpc_hz"]})
        meter = {
            "available": True,
            "energy_j": channel["energy_j"],
            "delta_meter_ms": channel["delta_time_100ns"] / 10000,
        }
        direct_joules, direct_reason = credit_energy(clock, *boundaries, start_signaled, end_signaled, meter)
        if direct_joules is not None:
            source, joules, reason = "IOCTL_EMI_GET_MEASUREMENT SYS", direct_joules, direct_reason
    return {
        "measurement": pdh,
        "direct_measurement": direct,
        "energy_j": joules,
        "energy_reason": reason,
        "energy_source": source,
    }


def arm_assets(assets, arm):
    return {name: assets[name if arm == "A" else "accelerator_" + name] for name in ("coordinator", "kernel")}


def check_build(run, assets, source, *, accelerator=False):
    from .evidence import pe_machine

    prefix = "accelerator_" if accelerator else ""
    coordinator = assets[prefix + "coordinator"]
    executable = "hx1p_gate3_adreno.exe" if accelerator else "hx1p_gate3.exe"
    build = strict_json(check_reference(run, assets[prefix + "build"]).read_bytes())
    require(
        build["schema"] == ("hhx-edge-x1p.gate3-adreno-build.v1" if accelerator else "hhx-edge-x1p.gate3-build.v1")
        and build["artifacts"][executable] == {k: coordinator[k] for k in ("sha256", "bytes")}
        and check_reference(run, coordinator) == run / "bin" / executable
        and pe_machine(run / "bin" / executable) == 0xAA64
        and build["build_log"] == {k: assets[prefix + "build_log"][k] for k in ("sha256", "bytes")},
        "Gate 3 native build log or binary identity changed",
    )
    enrolled = {r["path"]: r for r in source["files"]}
    for path, value in build["native_inputs"].items():
        if not path.startswith("build/deps/"):
            require(
                all(value[k] == enrolled[path][k] for k in ("sha256", "bytes")),
                f"Native compilation input differs from enrolled source: {path}",
            )
    require(
        any(
            "/WX" in cmd and "/W4" in cmd and "/fp:strict" in cmd and "/std:c11" in cmd
            for cmd in build["commands"]
        ),
        "Missing strict ARM64 compiler invocation",
    )


def check_source_builds(run, plan, source):
    from .evidence import source_snapshot

    baseline = source_snapshot(run / "source-revisions" / plan["calibration_source_sha256"])
    require(baseline["source_sha256"] == plan["calibration_source_sha256"], "Wrong calibration revision")
    check_build(run, plan["assets"], baseline)
    check_build(run, plan["assets"], source, accelerator=True)
    old = strict_json(check_reference(run, plan["assets"]["build"]).read_bytes())
    new = strict_json(check_reference(run, plan["assets"]["accelerator_build"]).read_bytes())
    for name in ("toolchain", "compiler_version", "windows_sdk_version", "runtime"):
        require(old[name] == new[name], f"Accelerator correction changed {name}")
    for name in (
        "src/hx1p_oryon_cdcl_wmaxsat.c",
        "src/hx1p_gate1_htp.c",
        "src/hx1p_wcnf.c",
        "src/hx1p_types.c",
        "src/hx1p_oryon_neon_ir.c",
    ):
        require(
            old["native_inputs"][name] == new["native_inputs"][name], f"Unexpected solver input change: {name}"
        )


def schedule(cases):
    groups = defaultdict(list)
    for c in cases:
        groups[c["family"], c["tier"]].append(c)
    require(len(cases) == len({c["id"] for c in cases}) == 96, "Expected 96 distinct frozen cases")
    require(all(len(groups[f, t]) == 8 for f in FAMILIES for t in TIERS), "Family/tier counts differ")
    for family in FAMILIES:
        require(
            Counter(int(c["ratio"]) for c in cases if c["family"] == family) == {1: 8, 1000: 8, 1000000: 8},
            "Family weight-ratio counts differ",
        )
    for group in groups.values():
        group.sort(key=lambda c: c["id"])
    blocks = []
    for half in range(2):
        for rep in range(8):
            for t in range(3):
                for f in range(4):
                    family, tier = FAMILIES[(f + rep) % 4], TIERS[(t + f + rep) % 3]
                    case = groups[family, tier][rep]
                    deadline = (rep + t + f + half) % 2
                    blocks.append((case, DEADLINES[deadline], (f + rep + deadline) % 4))
    # Start the second half with a frontier trial at the longer deadline for the deliberate interruption.
    mid = len(blocks) // 2
    index = next(
        i
        for i in range(mid, len(blocks))
        if blocks[i][0]["tier"] == "frontier" and blocks[i][1] == 30000 and blocks[i][2] == 0
    )
    blocks[mid], blocks[index] = blocks[index], blocks[mid]
    jobs = []
    for case, budget, rotate in blocks:
        arms = "ABCD"
        for arm in arms[rotate:] + arms[:rotate]:
            jobs.append(
                {
                    "slot": 1 + len(jobs),
                    "case": case["id"],
                    "family": case["family"],
                    "tier": case["tier"],
                    "arm": arm,
                    "budget_ms": budget,
                    "seed": str(case["seed"]),
                }
            )
    require(len({(j["case"], j["arm"], j["budget_ms"]) for j in jobs}) == 768, "Schedule lost a paired trial")
    return jobs


def parse_case(fixture, case):
    clauses = []
    variables = case["variables"]
    require(0 < variables <= 100000, "Invalid fixture variable bound")
    for line in fixture.read_text(encoding="ascii").splitlines():
        tokens = line.split()
        if not tokens or tokens[0] == "c":
            continue
        require(tokens[0] != "p" and tokens[-1] == "0" and len(tokens) >= 2, "Malformed headerless study WCNF")
        weight = 0 if tokens[0] == "h" else decimal(tokens[0], U64_MAX)
        require(tokens[0] == "h" or weight > 0, "Invalid soft-clause weight")
        literals = set(map(int, tokens[1:-1]))
        require(all(1 <= abs(v) <= variables for v in literals), "Invalid WCNF literal")
        clauses.append(
            (weight, sum(1 << (v - 1) for v in literals if v > 0), sum(1 << (-v - 1) for v in literals if v < 0))
        )
    weights = [w for w, _, _ in clauses if w]
    require(weights and min(weights) * int(case["ratio"]) == max(weights), "Frozen WCNF weight ratio differs")
    return {**case, "clauses": tuple(clauses)}


def forced_soft_cost(case):
    known = values = 0
    while True:
        before = known
        for weight, pos, neg in case["clauses"]:
            if weight or values & pos or (known & ~values) & neg:
                continue
            live = (pos | neg) & ~known
            require(live != 0, "Hard clauses are inconsistent")
            if live.bit_count() == 1:
                known |= live
                values |= live & pos
        if before == known:
            return sum(
                w
                for w, pos, neg in case["clauses"]
                if w and not ((pos | neg) & ~known) and not (pos & values) and not (neg & known & ~values)
            )


def inspect_trial(directory: Path, native: dict, case: dict, job: dict, *, sharded=False):
    require(
        native.get("schema") == "hhx-edge-x1p.gate3-run.v1"
        and native.get("passed") is True
        and all(native[k] == job[k] for k in ("arm", "budget_ms", "seed")),
        "Native result differs from request",
    )
    arm = job["arm"]
    clock = qpc_clock(native["clock"], arm)
    frequency, origin = clock["frequency"], clock["origin"]
    end = clock["active_end"]
    limit = job["budget_ms"] * frequency
    require(
        origin <= end <= clock["finished"] and (end - origin) * 1000 <= limit + 1000,
        "Invalid native processing interval",
    )
    memory = native["memory"]
    require(
        memory["measured"]
        and 0 < memory["arena_bytes"] <= memory["unified_accounted_bytes"] <= 64 * 1024**2
        and memory["unified_accounted_bytes"]
        == sum(memory[k] for k in ("host_reserved_bytes", "adreno_page_charge_bytes", "verifier_charge_bytes"))
        and memory["verifier_high_water_bytes"] <= memory["verifier_charge_bytes"],
        "Solver-owned memory exceeded 64 MiB",
    )
    require(clock["deadline"] == origin + limit // 1000, "Wrong QPC deadline")
    curve, verified = [], {}
    last_cost, last_stamp = U128_MAX + 1, origin
    seen = set()
    for record in native["validations"]:
        stamp, amount = record["qpc"], decimal(record["cost"])
        log, verification = record["log"], record["verification_log"]
        require(
            log not in seen
            and log.startswith("witness-")
            and log.endswith(".log")
            and verification == log.replace("witness-", "verify-", 1)
            and "/" not in log
            and record["replay_exit"] == 0
            and last_stamp <= stamp <= clock["finished"],
            "Invalid independent verifier record",
        )
        require(
            record["source"] in ({"cpu"} if arm == "A" else {"adreno"} if arm == "B" else {"cpu", "adreno"}),
            "Witness source does not belong to arm",
        )
        seen.add(log)
        # The native verifier establishes assignment feasibility and cost. Closure evidence is checked separately.
        proof = native["closure"]
        proof_cost = str(proof.get("cost")) if proof.get("kind") != "none" else "0"
        bits = read_witness(
            evidence_file(directory / "incidents", log),
            evidence_file(directory / "incidents", verification),
            {**case, "optimum": proof_cost},
            amount,
        )
        verified[log] = (record["source"], stamp, bits)
        credit = amount < last_cost and (stamp - origin) * 1000 <= limit
        require(record["credited"] is credit, "Witness credit disagrees with exact cost or deadline")
        if credit:
            curve.append({"ticks": stamp - origin, "cost": str(amount)})
            last_cost = amount
        last_stamp = stamp
    require(
        native["witnesses"] == [r for r in native["validations"] if r["credited"]]
        and clock["first_verified"] == (origin + curve[0]["ticks"] if curve else 0),
        "Credited witnesses or TTFF differ from separate verification",
    )
    pg = native["pg"]
    validate_guidance(pg, verified, case, clock, job["budget_ms"], arm)
    require(
        pg["initial_flags"] == 0
        and pg["unverified_applied"] == 0
        and pg["domain_valid"]
        and pg["free_variables"] == len(hard_up_free(case))
        and pg["flags"] == int(bool(pg["events"]))
        and all(e["applied_qpc"] <= end for e in pg["events"])
        and all(v["confidence"] >= 0.80 for event in pg["events"] for v in event["selected"]),
        "Partial guidance exceeded its verified free-variable domain",
    )
    gpu, htp = native["adreno"], native["htp"]
    closed = native["closure"]["closed"]
    if arm in "CD" and gpu["setup_finished"] > 0:
        require(
            clock["cpu_search_entered"] <= gpu["setup_finished"],
            "CPU search entry followed accelerator initialization",
        )
    if arm == "A":
        require(not gpu["initialized"] and not gpu["dispatched"], "CPU-only arm accessed Adreno")
    elif not gpu["dispatched"]:
        require(
            closed and arm in "CD" and gpu["opencl_status"] == 0 and gpu["dispatches"] == 0,
            "Adreno did no work on an open trial",
        )
    else:
        require(
            "X1-45" in gpu["device"]
            and gpu["dispatches"] > 0
            and gpu["buffer_flags"] == 17
            and gpu["map_write_flag"] == 2
            and gpu["map_read_flag"] == 1
            and gpu["opencl_status"] == 0
            and gpu["finite"]
            and gpu["guards_intact"]
            and gpu["ordering_verified"]
            and gpu["strict_math"]
            and gpu["fp_contract_off"],
            "Adreno checks failed",
        )
    if sharded and arm != "A":
        require(
            0 < gpu["shard_width"] <= 8 and 0 < gpu["shard_steps"] <= 16, "Unexpected accelerator shard geometry"
        )
        if gpu["dispatches"]:
            profile = gpu["profile"]
            require(
                gpu["validated_shards"] == gpu["kernel_fences"] == gpu["map_reads"] == gpu["dispatches"]
                and gpu["completed_batches"] + gpu["partial_batches"] == gpu["batches"]
                and gpu["map_writes"] == gpu["batches"] + 1
                and gpu["unmap_fences"] == gpu["map_reads"] + gpu["map_writes"]
                and 0 < gpu["max_host_dispatch_ns"] < 1_000_000_000
                and gpu["max_host_dispatch_ns"]
                <= gpu["host_dispatch_ns"]
                <= gpu["max_host_dispatch_ns"] * gpu["dispatches"]
                and gpu["host_dispatch_ns"]
                <= (gpu["last_complete"] - gpu["first_dispatch"]) * 1_000_000_000 // frequency
                and gpu["partial_batches"] <= 1
                and gpu["completed_batches"] * 12
                <= gpu["dispatches"]
                <= gpu["completed_batches"] * 12 + gpu["partial_batches"] * 11
                and profile["valid"] + profile["invalid"] + profile["unavailable"] == gpu["dispatches"]
                and (profile["first_fault"] is None) == (profile["invalid"] + profile["unavailable"] == 0)
                and (profile["valid_kernel_ns"] == (gpu["kernel_ns"] if profile["valid"] else None)),
                "GPU submission, fence, readback or timing accounting disagrees",
            )
    require(htp["active"] is (arm == "D"), "Incorrect HTP arm")
    if arm == "D":
        require(
            htp["dcvs_voted"] == htp["dcvs_released"]
            and htp["qnn_status"] == 0
            and (closed or htp["executions"] > 0)
            and (htp["dcvs_voted"] or htp["executions"] == 0)
            and (
                not htp["dcvs_voted"]
                or htp["power_mode"] == "QNN_HTP_PERF_INFRASTRUCTURE_POWERMODE_PERFORMANCE_MODE"
            )
            and (htp["executions"] == 0 or all(side >= 16 and side % 16 == 0 for side in htp["padded_shape"]))
            and htp["executions"] == htp["refined"]
            and htp["finalizations"] == htp["buckets"]
            and htp["executions"] == htp["cache_hits"] + htp["finalizations"],
            "Missing HTP execution evidence",
        )
    closure = native["closure"]
    closed = closure["kind"] != "none"
    require(
        native["outcome"] == ("verified" if curve else "no_witness")
        and native["terminal_reason"] == ("proved_optimum" if closed else "deadline")
        and closure["closed"] is closed
        and native["final_witness"] == (native["witnesses"][-1] if curve else None),
        "Trial outcome disagrees with its verified evidence",
    )
    if closed:
        require(
            closure["kind"] in {"cpu_optimum", "cpu_partition_optimum", "fixed_soft_lower_bound"}
            and bool(curve)
            and str(closure["cost"]) == curve[-1]["cost"],
            "Optimal closure lacks matching verified cost",
        )
        require(arm != "B" or closure["kind"] == "fixed_soft_lower_bound", "Device-only proof lacks a lower bound")
        proof_witness = verified.get(closure["witness"])
        require(
            proof_witness
            and proof_witness[1] == closure["verified_qpc"]
            and max(closure["verified_qpc"], closure["claim_qpc"]) <= closure["qpc"] == end,
            "Proof does not bind a verified witness on the trial clock",
        )
        if case["tier"] != "frontier":
            require(str(closure["cost"]) == case["qualified_cost"], "Proof cost differs from native qualification")
        if closure["kind"] == "fixed_soft_lower_bound":
            require(int(closure["cost"]) == forced_soft_cost(case), "Device lower bound disagrees with Hard-UP")
        if closure["kind"] == "cpu_partition_optimum":
            require(
                type(closure["worker"]) is int and 0 <= closure["worker"] < len(native["cpu"]["workers"]),
                "Partition proof has no claiming worker",
            )
            worker = native["cpu"]["workers"][closure["worker"]]
            require(
                worker["partition_splits"] > 0
                and worker["partition_max_depth"] > 0
                and worker["partition_closed_leaves"] == worker["partition_splits"] + 1,
                "Partition proof did not cover both children at every split",
            )
    else:
        require(end == clock["deadline"], "An open trial stopped before its deadline")
    return {
        **job,
        "curve": curve,
        "frequency": frequency,
        "closure": closure,
        "closed": closed,
        "full_duration": end == clock["deadline"],
        "active_seconds": (end - origin) / frequency,
        "arena_bytes": memory["unified_accounted_bytes"],
        "gpu_dispatches": gpu["dispatches"],
        "htp_executions": htp["executions"],
        "pg_applications": pg["applied_events"],
    }


def check_accelerator_controls(run, plan, cases):
    controls = strict_json(check_reference(run, plan["accelerator_controls"]).read_bytes())
    assets = plan["assets"]
    require(
        controls["schema"] == "hhx-edge-x1p.gate3-accelerator-controls.v1"
        and controls["original_cpu_coordinator"] == assets["coordinator"]
        and all(
            controls[k] == assets[k]
            for k in ("accelerator_coordinator", "accelerator_build", "accelerator_build_log")
        )
        and check_reference(run, controls["accelerator_kernel"]).read_bytes()
        == check_reference(run, assets["accelerator_kernel"]).read_bytes(),
        "Accelerator controls used a different build",
    )
    for row in controls["live"]:
        files = [check_reference(run, ref) for ref in row["files"]]
        log = next(f for f in files if f.name == "stdout.log")
        raw = strict_json(log.read_bytes())
        result = inspect_trial(log.parent, raw, cases[row["case"]], row["request"], sharded=True)
        require(
            result["gpu_dispatches"] == row["physical_dispatches"]
            and (result["curve"][-1]["cost"] if result["curve"] else None) == row["final_cost"],
            "Corrected native recovery control did not replay",
        )
    for row in controls["equivalence"]["cases"]:
        results = [
            strict_json(check_reference(run, row[k]).read_bytes())
            for k in ("sealed_fused", "sealed_sliced", "segmented")
        ]
        require(
            all(r["passed"] for r in results)
            and all(
                results[0][k] == results[1][k] == results[2][k]
                for k in ("chains", "seed", "found", "cost", "chain_id", "eval_count", "trace")
            ),
            "Physical subdispatches changed a sealed chain trace",
        )
    watchdog = strict_json(check_reference(run, controls["watchdog_controls"]).read_bytes())
    require(
        len(watchdog["controls"]) == 5
        and all(not c["events"] and c["publication_grace_ms"] >= 15000 for c in watchdog["controls"]),
        "GPU recovery controls lack clean Windows event windows",
    )


def check_frozen_inputs(base, plan, key):
    from tools.calibrate_gate3 import verify_receipt
    from tools.gate3_history import verify_campaign_history
    from tools.gate3_solver_controls import verify_solver_controls
    from tools.gate3_watchdog import validate_slot_010_archive
    from tools.gate3_windows import evaluate_energy, validate_meter_controls

    run = base.parent
    manifest = check_reference(run, plan["manifest"])
    history = verify_campaign_history(
        run, check_reference(run, plan["previous_campaign"]), key, plan["calibration"]["sha256"]
    )
    check_reference(run, plan["watchdog_incident"])
    validate_slot_010_archive(run, key)
    require(
        history["manifest_sha256"] == plan["manifest"]["sha256"]
        and history["coordinator_sha256"] == plan["assets"]["coordinator"]["sha256"],
        "Corpus or CPU-only coordinator differs from the preserved study",
    )
    corpus = strict_json(manifest.read_bytes())
    require(corpus["gate2_receipt_sha256"] == plan["gate2_receipt_sha256"], "Calibration used another predecessor")
    qualification_set = strict_json(check_reference(run, plan["calibration"]).read_bytes())
    context = qualification_set["context"]
    require(
        context["platform"] == "win-arm64"
        and context["gate2_receipt_sha256"] == plan["gate2_receipt_sha256"]
        and context["gate2_report"] == plan["gate2_report"]
        and qualification_set["accepted"] == [c["calibration"] for c in corpus["cases"]]
        and all(
            context["assets"][name][k] == plan["assets"][name][k]
            for name in ("coordinator", "verifier", "kernel")
            for k in ("sha256", "bytes")
        ),
        "Production binary, kernel or roster differs from qualification",
    )
    cases = {}
    for row in corpus["cases"]:
        file = evidence_file(manifest.parent, row["file"])
        require(file_digest(file) == row["sha256"], "Frozen WCNF differs from case manifest")
        cases[row["id"]] = parse_case(file, row)
        qualification = check_reference(base / "calibration", row["calibration"])
        evidence = verify_receipt(
            base / "calibration",
            qualification,
            {k: row[k] for k in ("id", "sha256", "seed", "family", "tier", "ratio", "controls")},
        )
        require(
            evidence["qualified"]
            and evidence["fixture"]["sha256"] == row["sha256"]
            and evidence["fixture"]["seed"] == row["seed"]
            and evidence["final_verification"]["cost"] == row["qualified_cost"]
            and evidence["timing"] == row["qualification"],
            "Case does not match its native qualification",
        )
    jobs = schedule(corpus["cases"])
    check_accelerator_controls(run, plan, cases)
    require(jobs == plan["jobs"], "Frozen rotated schedule changed")
    preflight = strict_json(check_reference(run, plan["preflight"]).read_bytes())
    validate_meter_controls(check_reference(run, plan["preflight"]), check_reference(run, plan["meter_controls"]))
    check_reference(run, plan["direct_probe"])
    solver_index = check_reference(run, plan["solver_controls"])
    verify_solver_controls(
        solver_index.parent,
        plan["assets"]["coordinator"],
        strict_json(check_reference(run, plan["assets"]["build"]).read_bytes()),
    )
    require(
        preflight["passed"]
        and preflight["job"]["passed"]
        and preflight["execution_state"]["restored"]
        and evaluate_energy(preflight["start"], preflight["end"], require_power_agreement=True)
        == preflight["energy"]
        and preflight["energy"]["available"],
        "Power or Job Object preflight did not replay",
    )
    for asset in plan["assets"].values():
        check_reference(run, asset)
    return cases, jobs


def replay_study(base, plan, key):
    from tools.gate3_ledger import scan_events
    from tools.gate3_watchdog import (
        audit_watchdog_windows,
        parse_event,
        watchdog_trial_window,
    )
    from tools.gate3_windows import assess_windows_interval

    run = base.parent
    cases, jobs = check_frozen_inputs(base, plan, key)
    events, tip = scan_events((base / "trials.jsonl").read_bytes(), key, digest(canonical(plan)))
    started = None
    rows, interruptions, attempts = [], [], Counter()
    for event in events:
        slot = len(rows) + 1
        require(
            event["slot"] == slot and slot <= len(jobs), "A completed slot was relaunched or a trial was skipped"
        )
        job = jobs[slot - 1]
        if event["kind"] == "started":
            attempts[slot] += 1
            require(
                started is None and event["job"] == job and event["attempt"] == attempts[slot],
                "Invalid attempt start",
            )
            require(
                event["execution_request"] == 0x80000001,
                "System sleep request was not held in the trial supervisor",
            )
            if slot > 1 or attempts[slot] > 1:
                quiet = event["prior_settle"]
                require(
                    quiet["requested_s"] == 1.25
                    and (quiet["end_qpc"] - quiet["start_qpc"]) >= quiet["qpc_hz"] * 1.24,
                    "Missing inter-attempt quiet interval",
                )
            started = event
            continue
        require(started is not None and event["attempt"] == attempts[slot], "Unexpected trial termination")
        started = None
        if event["kind"] == "interrupted":
            interruptions.append(event)
            if "capture" in event:
                interrupted_capture = strict_json(check_reference(base, event["capture"]).read_bytes())
                for ref in interrupted_capture["files"]:
                    check_reference(base, ref)
            else:
                abandoned = base / "trials" / f"{slot:03d}-{attempts[slot]:02d}"
                require(
                    {check_reference(base, ref) for ref in event["partial_files"]}
                    == {f for f in abandoned.rglob("*") if f.is_file()},
                    "Interrupted native output changed",
                )
            continue
        require(event["kind"] == "committed", "Unknown trial event")
        path = check_reference(base, event["capture"])
        require(
            path.parent == base / "trials" / f"{slot:03d}-{attempts[slot]:02d}", "Unexpected attempt directory"
        )
        capture = strict_json(path.read_bytes())
        argv = capture["argv"]
        original = Path(argv[0]).parent.parent
        require(
            len(argv) == 9
            and original.name == run.name
            and Path(argv[0]) == original / arm_assets(plan["assets"], job["arm"])["coordinator"]["path"]
            and Path(argv[1]) == (original / plan["manifest"]["path"]).parent / cases[job["case"]]["file"]
            and argv[2:5] == [job["arm"], str(job["budget_ms"]), job["seed"]]
            and Path(argv[5]) == original / arm_assets(plan["assets"], job["arm"])["kernel"]["path"]
            and argv[6] == plan["qnn"]["QnnHtp.dll"]["path"]
            and Path(argv[7]) == original / plan["assets"]["verifier"]["path"]
            and Path(argv[8]) == original / "gate3" / path.parent.relative_to(base) / "incidents"
            and capture["exit_code"] == 0
            and not capture["recoverable"],
            "Trial operands or completion changed",
        )
        files = [check_reference(base, ref) for ref in capture["files"]]
        require(
            len(set(files)) == len(files)
            and set(files) == {f for f in path.parent.rglob("*") if f.is_file() and f != path},
            "Unbound or missing trial files",
        )
        require(
            capture["executables"]
            == {
                "coordinator": arm_assets(plan["assets"], job["arm"])["coordinator"]["sha256"],
                "verifier": plan["assets"]["verifier"]["sha256"],
            },
            "Captured binary identities differ from the frozen study",
        )
        raw = strict_json((path.parent / "stdout.log").read_bytes())
        row = inspect_trial(path.parent, raw, cases[job["case"]], job, sharded=True)
        tel = strict_json((path.parent / "telemetry.json").read_bytes())
        check = energy_evidence(raw["clock"], tel["samples"], tel["start_signaled"], tel["end_signaled"])
        require(
            all(tel[k] == v for k, v in check.items())
            and tel["window"]["valid"]
            and tel["qos"]["verified"]
            and tel["qos"]["execution_speed_controlled"]
            and not tel["qos"]["eco_qos_enabled"]
            and assess_windows_interval(tel["samples"][0], tel["after_exit"])["valid"]
            and all(s["system"]["ac_connected"] for s in [*tel["samples"], tel["after_exit"]]),
            "Windows telemetry or EcoQoS evidence differs",
        )
        row.update({k: check[k] for k in ("energy_j", "energy_reason", "energy_source")})
        row["watchdog_window"] = watchdog_trial_window(slot, raw["clock"], tel)
        require(row["watchdog_window"] == capture["watchdog_window"], "Watchdog trial interval differs")
        require(capture["result"] == row, "Archived trial score input differs from replay")
        rows.append(row)
    require(len(rows) == 768 and started is None, "The 768-trial study is incomplete")
    from tools.gate3_checkpoint import validate_resume

    validate_resume(base, key, digest(canonical(plan)), events)
    audit = strict_json((base / "watchdog-audit.json").read_bytes())
    rebuilt = audit_watchdog_windows(
        [r["watchdog_window"] for r in rows], [parse_event(event["raw_xml"]) for event in audit["events"]]
    )
    require(audit == rebuilt and audit["passed"], "Windows watchdog audit did not verify")
    return {
        "rows": rows,
        "summary": summarize(rows),
        "interruptions": interruptions,
        "ledger_tip": tip,
        "gpu_watchdog_audit": audit,
    }


def finish_study(run, trust, plan):
    from tools.gate3_ledger import scan_events
    from tools.gate3_watchdog import audit_watchdog_windows
    from tools.gate3_windows import settle
    from tools.run_gate0 import runtime_fingerprints
    from tools.run_gate3 import put

    from .__main__ import authenticate
    from .evidence import reference

    base = run / "gate3"
    key = (trust / "jovin.key").read_bytes()
    runtime_dir = Path(plan["qnn"]["QnnHtp.dll"]["path"]).parent
    require(
        runtime_fingerprints(runtime_dir) == plan["qnn"]
        and file_digest(runtime_dir / "QnnHtpPrepare.dll") == plan["qnn_prepare"]["sha256"],
        "QNN or OpenCL runtime identity changed during the campaign",
    )
    events, _ = scan_events((base / "trials.jsonl").read_bytes(), key, digest(canonical(plan)))
    windows = [
        strict_json(check_reference(base, e["capture"]).read_bytes())["watchdog_window"]
        for e in events
        if e["kind"] == "committed"
    ]
    settle(15)
    put(base / "watchdog-audit.json", audit_watchdog_windows(windows))
    study = replay_study(base, plan, key)
    head = authenticate(strict_json((trust / "gate3-ledger-head.json").read_bytes()), key)
    require(
        study["ledger_tip"] == head["tip"] and head["study"] == digest(canonical(plan)),
        "Final ledger differs from the independently stored head",
    )
    report = {
        "schema": "hhx-edge-x1p.gate3-report.v1",
        "status": "pass",
        **{k: plan[k] for k in ("source_sha256", "ast_sha256", "control_graph_sha256", "gate2_receipt_sha256")},
        "gate2_report_sha256": plan["gate2_report"]["sha256"],
        "plan": reference(base / "study.json", base),
        "ledger": reference(base / "trials.jsonl", base),
        "interrupt": reference(base / "interrupt-resume.json", base),
        **study,
    }
    put(base / "gate3.json", report)


def validate_gate3(path, source, predecessor, receipt_sha256, key):
    report = strict_json(path.read_bytes())
    require(
        report.get("schema") == "hhx-edge-x1p.gate3-report.v1"
        and report["status"] == "pass"
        and all(report[k] == source[k] for k in ("source_sha256", "ast_sha256", "control_graph_sha256"))
        and report["gate2_receipt_sha256"] == receipt_sha256
        and report["gate2_report_sha256"] == file_digest(predecessor),
        "Gate 3 receipt does not bind the enrolled source and Gate 2 predecessor",
    )
    base = path.parent
    plan = strict_json(check_reference(base, report["plan"]).read_bytes())
    check_source_builds(base.parent, plan, source)
    require(
        check_reference(base.parent, plan["gate2_report"]) == predecessor
        and plan["gate2_receipt_sha256"] == receipt_sha256
        and plan["source_sha256"] == source["source_sha256"],
        "Gate 3 plan does not bind the sealed predecessor",
    )
    require(
        check_reference(base, report["ledger"]) == base / "trials.jsonl"
        and check_reference(base, report["interrupt"]) == base / "interrupt-resume.json",
        "Study receipt paths changed",
    )
    replay = replay_study(base, plan, key)
    require(all(report[k] == v for k, v in replay.items()), "Gate 3 evidence or statistical report changed")
    return report
