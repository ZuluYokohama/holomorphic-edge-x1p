"""Qualify a deterministic Gate 3 WCNF corpus on the native CPU-only arm."""

from __future__ import annotations

import argparse
import os
import sys
import sysconfig
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fixtures.gate3.generator import FAMILIES, RATIOS, SCHEMA, TIERS, CaseSlot, case_slots, generate, score
from jovin.evidence import ARENA_LIMIT_BYTES, DISK_LIMIT_BYTES, canonical, check_reference, disk_footprint, file_digest, pe_machine, reference, regular_file, strict_json
from jovin.gate1 import KERNEL, VERIFIER, decimal, require


CALIBRATION_SCHEMA = "hhx-edge-x1p.gate3-calibration.v1"
NATIVE_SCHEMA = "hhx-edge-x1p.gate3-run.v1"
COORDINATOR = "hx1p_gate3.exe"
RANGES_MS = {"medium": (200, 2000), "hard": (3000, 15_000)}
CAPTURE_LIMIT = 2 * 1024 * 1024


def controls(slot: CaseSlot, step: int) -> dict:
    family = FAMILIES.index(slot.family)
    ratio = RATIOS.index(slot.ratio)
    if slot.tier == "frontier":
        variables = 135 + (slot.slot * 11 + step * 23 + family * 7 + ratio * 13) % 126
        density = (139, 115, 104, 38)[family]
        pressure = 17
        coupling = 90
    else:
        bases = (72, 44, 45, 46) if slot.tier == "medium" else (81, 54, 52, 55)
        variables = bases[family] + (ratio - 1) * 3
        density = (144, 144, 116, 50)[family]
        pressure = 13
        coupling = 100 + ratio * 25
    return {"variables": variables, "density": density, "pressure": pressure, "coupling": coupling, "nonce": step}


def budget_for(tier: str, *, tuning: bool) -> int:
    return {"medium": 2500, "hard": 16_000, "frontier": 3000 if tuning else 30_000}[tier]


def write_new(path: Path, raw: bytes) -> Path:
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return path


def exact_cost(wcnf: bytes, witness: bytes, variables: int) -> int:
    rows = witness.decode("ascii").splitlines()
    require(len(rows) == 3 and rows[0].startswith("o ") and rows[1] in {"s SATISFIABLE", "s OPTIMUM FOUND"}
            and rows[2].startswith("v "), "Standalone verifier witness is malformed")
    bits = rows[2][2:]
    require(len(bits) == variables and set(bits) <= {"0", "1"}, "Standalone verifier witness did not cover every variable")
    hard, soft = [], []
    for line in wcnf.decode("ascii").splitlines():
        fields = line.split()
        if fields and fields[0] != "c":
            row = tuple(map(int, fields[1:-1]))
            if fields[0] == "h":
                hard.append(row)
            else:
                soft.append((int(fields[0]), row))
    answer = score(hard, soft, tuple(bit == "1" for bit in bits))
    claimed = decimal(rows[0][2:])
    require(answer == claimed, "Independent WCNF replay disagrees with the witness")
    return claimed


def captured_process(launch_trial, argv: list[str], directory: Path, base: Path, deadline_s: float, prefix: str) -> dict:
    from tools.gate3_windows import assess_windows_interval, qpc, qpc_frequency, system_sample

    frequency = qpc_frequency()

    def sample():
        before = qpc()
        state = system_sample()
        return {"qpc_before": before, "qpc_after": qpc(), "qpc_hz": frequency, "system": state}

    stdout = directory / f"{prefix}.stdout.log"
    stderr = directory / f"{prefix}.stderr.log"
    start = sample()
    require(start["system"]["ac_connected"] is True, "Calibration requires observed AC power before launch")
    samples = []
    with launch_trial(argv, cwd=directory, stdout_path=stdout, stderr_path=stderr) as trial:
        deadline = time.monotonic() + deadline_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                trial.terminate()
                code = -1
                break
            try:
                code = trial.wait(timeout_s=min(1.0, remaining))
                break
            except TimeoutError:
                observed = sample()
                samples.append(observed)
                if assess_windows_interval(start, observed, require_ac=True)["valid"] is not True:
                    trial.terminate()
                    code = -2
                    break
        process_qos = trial.qos
    end = sample()
    interval = assess_windows_interval(start, end, require_ac=True)
    all_valid = all(assess_windows_interval(start, observed, require_ac=True)["valid"] for observed in samples)
    require(max(stdout.stat().st_size, stderr.stat().st_size) <= CAPTURE_LIMIT, "Calibration output exceeded its cap")
    return {"argv": argv, "exit_code": code, "stdout": reference(stdout, base), "stderr": reference(stderr, base),
            "power_start": start, "power_end": end, "power_samples": samples, "power_interval": interval,
            "power_valid": all_valid and interval["valid"], "process_qos": process_qos}


def run_verifier(launch_trial, verifier: Path, formula: Path, witness: Path, attempt: Path, base: Path, prefix: str, variables: int) -> dict:
    expected = exact_cost(formula.read_bytes(), witness.read_bytes(), variables)
    record = captured_process(launch_trial, [str(verifier), str(formula), str(witness)], attempt, base, 10, prefix)
    raw = (base / record["stdout"]["path"]).read_text(encoding="ascii")
    begin = f"[VERIFY PASS] hard_violations=0 soft_cost={expected} arena_high_water_bytes="
    require(record["exit_code"] == 0 and record["power_valid"] is True
            and raw.startswith(begin) and raw[len(begin):].strip().isdecimal()
            and int(raw[len(begin):].strip()) <= ARENA_LIMIT_BYTES, "Separate native verifier rejected the calibrated witness")
    return {**record, "cost": str(expected), "witness": reference(witness, base)}


def stage_candidate(base: Path, slot: CaseSlot, profile: dict, purpose: str) -> tuple[Path, dict]:
    row, raw, witness = generate(slot, **profile, purpose=purpose)
    identity = f"{slot.id}-{row['instance_seed']}"
    attempt = base / purpose / identity
    retry = 0
    while attempt.exists():
        retry += 1
        attempt = base / purpose / f"{identity}-retry{retry:02d}"
    attempt.mkdir(parents=True, exist_ok=False)
    formula = write_new(attempt / "instance.wcnf", raw)
    plant = write_new(attempt / "plant.witness", witness)
    require(exact_cost(raw, witness, row["variables"]) == decimal(row["plant_cost"]), "Prepared plant did not replay")
    return attempt, {**row, "instance": reference(formula, base), "plant": reference(plant, base)}


def classify_native(value: dict, row: dict, budget_ms: int) -> tuple[bool, str, dict]:
    require(isinstance(value, dict) and value.get("schema") == NATIVE_SCHEMA and value.get("arm") == "A"
            and value.get("budget_ms") == budget_ms and value.get("seed") == row["seed"] and value.get("passed") is True,
            "Calibration did not run the exact CPU-only request")
    clock, proof, cpu, memory = (value.get(name) for name in ("clock", "closure", "cpu", "memory"))
    require(all(isinstance(item, dict) for item in (clock, proof, cpu, memory)) and isinstance(proof.get("closed"), bool),
            "Calibration omitted native timing, proof, or resource state")
    gpu, htp = value["adreno"], value["htp"]
    frequency, origin = clock.get("frequency"), clock.get("origin")
    require(type(frequency) is int and frequency > 0 and type(origin) is int and origin > 0
            and clock.get("cpu_affinity_mask") == 15 and clock.get("verifier_affinity_mask") == 240
            and clock.get("accelerator_affinity_mask") == 0 and clock.get("cpu_start") == origin
            and clock.get("cpu_workers") == 4 and clock.get("cpu_start_waited_for_accelerator") is False
            and clock.get("accelerator_start") == clock.get("htp_start") == gpu.get("dispatches") == htp.get("executions") == 0
            and gpu.get("initialized") is False and htp.get("active") is False,
            "Calibration timing or native CPU placement was invalid")
    require(type(clock.get("deadline")) is int and clock["deadline"] == origin + budget_ms * frequency // 1000
            and type(clock.get("active_end")) is int and clock["active_end"] >= origin,
            "Calibration did not use the frozen native deadline")
    arena_bytes = memory.get("unified_accounted_bytes")
    require(type(arena_bytes) is int and memory.get("measured") is True
            and 0 < memory.get("arena_bytes", 0) <= arena_bytes <= ARENA_LIMIT_BYTES
            # r2 accounts committed host bytes (one planned pool); r1 accounted the fixed 32 MiB reservation.
            and arena_bytes == sum(memory[key] for key in (
                "host_committed_bytes" if "host_committed_bytes" in memory else "host_reserved_bytes",
                "adreno_page_charge_bytes", "verifier_charge_bytes")),
            "Calibration exceeded the native arena cap")
    elapsed = (clock["active_end"] - origin) * 1_000_000 // frequency
    reason = value.get("terminal_reason")
    detail = {"active_microseconds": elapsed, "closure_microseconds": None, "terminal_reason": reason,
              "resource_stops": cpu.get("resource_stops"), "restarts": cpu.get("restarts"), "arena_bytes": arena_bytes}
    if value.get("outcome") != "verified":
        return False, "No independently credited feasible witness", detail
    witnesses = value.get("witnesses")
    require(isinstance(witnesses, list) and witnesses and all(
        witness["source"] == "cpu" and witness["replay_exit"] == 0 and witness["credited"] is True
        and origin <= witness["qpc"] <= clock["deadline"] for witness in witnesses
    ) and clock.get("first_verified") == witnesses[0]["qpc"], "Calibration credit is outside native CPU search")
    if row["tier"] == "frontier":
        if not proof["closed"] and reason == "deadline" and clock["active_end"] == clock["deadline"]:
            return True, "Feasible with native proof still open at the deadline", detail
        return False, "Frontier trial closed early or exhausted resources before reaching its deadline", detail
    if not proof["closed"] or reason != "proved_optimum":
        return False, "CPU did not close its proof", detail
    tick = proof.get("qpc")
    require(type(tick) is int and origin <= tick == clock["active_end"] <= clock["deadline"]
            and proof["kind"] in {"cpu_optimum", "cpu_partition_optimum", "fixed_soft_lower_bound"}
            and proof["source"] == "cpu" and proof["witness"] == witnesses[-1]["log"]
            and proof["cost"] == witnesses[-1]["cost"]
            and origin <= proof["claim_qpc"] <= tick and proof["verified_qpc"] == witnesses[-1]["qpc"] <= tick,
            "CPU proof clock or exact verified closure was invalid")
    if proof["kind"] == "cpu_partition_optimum":
        worker = proof["worker"]
        require(type(worker) is int and 0 <= worker < 4, "Partitioned CPU proof did not name a claiming worker")
        completed = cpu["workers"][worker]
        require(completed["index"] == worker and completed["partition_splits"] > 0
                and completed["partition_closed_leaves"] == completed["partition_splits"] + 1
                and completed["partition_max_depth"] > 0 and completed["learned_capacity"] > 0,
                "Partitioned CPU proof did not cover a complete decision tree")
    elapsed_ticks = tick - origin
    detail["closure_microseconds"] = elapsed_ticks * 1_000_000 // frequency
    low, high = RANGES_MS[row["tier"]]
    grade = low * frequency <= elapsed_ticks * 1000 <= high * frequency
    return grade, "CPU closure satisfied its tier" if grade else "CPU closure was outside its tier timing window", detail


def run_case(launch_trial, args: argparse.Namespace, base: Path, coordinator: Path, verifier: Path,
             slot: CaseSlot, profile: dict, purpose: str) -> dict:
    from tools.gate3_windows import settle

    attempt, row = stage_candidate(base, slot, profile, purpose)
    formula, plant = attempt / "instance.wcnf", attempt / "plant.witness"
    require(all(file_digest(path) == args.context["assets"][name]["sha256"]
                for name, path in (("coordinator", coordinator), ("verifier", verifier), ("kernel", args.kernel))),
            "Staged native calibration assets changed before launch")
    calibration = {"fixture": row, "context": reference(base / "context.json", base),
                   "sleep_request": dict(args.sleep_request), "plant_verification": run_verifier(
                       launch_trial, verifier, formula, plant, attempt, base, "plant-verifier", row["variables"])}
    budget_ms = budget_for(slot.tier, tuning=purpose == "tuning")
    argv = [str(coordinator), str(formula), "A", str(budget_ms), row["seed"], str(args.kernel),
            str(args.qnn_runtime / "QnnHtp.dll"), str(verifier), str(attempt / "incidents")]
    try:
        native = captured_process(launch_trial, argv, attempt, base, budget_ms / 1000 + 15, "cpu")
        calibration["cpu"] = native
        if native["power_valid"] is not True:
            calibration.update(qualified=False, detail="AC power or system suspend interrupted the timed trial")
        elif native["exit_code"] != 0:
            calibration.update(qualified=False, detail=f"Native calibration exited {native['exit_code']}")
        else:
            value = strict_json((base / native["stdout"]["path"]).read_bytes())
            qualified, detail, timing = classify_native(value, row, budget_ms)
            calibration.update(qualified=qualified, detail=detail, timing=timing)
            witnesses = value.get("witnesses")
            if value.get("outcome") == "verified":
                require(isinstance(witnesses, list) and witnesses and isinstance(witnesses[-1], dict), "Calibration witness was absent")
                credited = witnesses[-1]
                witness_name = credited.get("log")
                require(isinstance(witness_name, str) and Path(witness_name).name == witness_name, "Unsafe calibration witness path")
                witness = regular_file(attempt / "incidents" / witness_name)
                final = run_verifier(launch_trial, verifier, formula, witness, attempt, base, "final-verifier", row["variables"])
                require(final["cost"] == credited.get("cost"), "Replayed exact final objective differs from native credit")
                calibration["final_verification"] = final
    finally:
        calibration["quiet"] = settle(1.25)
    record = write_new(attempt / "qualification.json", canonical(calibration) + b"\n")
    return {**calibration, "record": reference(record, base)}


def verify_receipt(base: Path, path: Path, expected: dict) -> dict:
    from tools.gate3_windows import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, assess_windows_interval

    row = strict_json(regular_file(path).read_bytes())
    fixture = row["fixture"]
    context = strict_json(check_reference(base, row["context"]).read_bytes())
    require(context["schema"] == CALIBRATION_SCHEMA and context["platform"] == "win-arm64",
            "Calibration context did not identify native Windows ARM64")
    require(all(fixture[key] == value for key, value in expected.items()), "Retained calibration input changed")
    formula = check_reference(base, fixture["instance"])
    plant = check_reference(base, fixture["plant"])
    require(exact_cost(formula.read_bytes(), plant.read_bytes(), fixture["variables"]) == decimal(fixture["plant_cost"]),
            "Retained plant witness failed replay")
    sleep = row.get("sleep_request")
    require(isinstance(sleep, dict) and type(sleep.get("previous_flags")) is int and sleep["previous_flags"] != 0
            and sleep.get("requested_flags") == ES_CONTINUOUS | ES_SYSTEM_REQUIRED,
            "Calibration sleep protection was not acquired")
    quiet = row.get("quiet", {})
    require(quiet.get("requested_s") == 1.25 and quiet.get("elapsed_s", 0) >= 1.25,
            "A calibration attempt did not retain its measured quiet gap")
    for name in ("cpu", "plant_verification", "final_verification"):
        evidence = row.get(name)
        if evidence is None:
            continue
        stdout = check_reference(base, evidence["stdout"])
        check_reference(base, evidence["stderr"])
        argv = evidence["argv"]
        require(len(argv) == (9 if name == "cpu" else 3)
                and Path(argv[0]).name == (COORDINATOR if name == "cpu" else VERIFIER)
                and Path(argv[1]).parts[-3:] == formula.parts[-3:],
                "Retained calibration invoked a different native program or WCNF")
        start, end = evidence["power_start"], evidence["power_end"]
        interval = assess_windows_interval(start, end, require_ac=True)
        valid = interval["valid"] and all(assess_windows_interval(start, sample, require_ac=True)["valid"]
                                          for sample in evidence["power_samples"])
        qos = evidence["process_qos"]
        require(interval == evidence["power_interval"] and valid is evidence["power_valid"]
                and qos.get("verified") is True and qos.get("eco_qos_enabled") is False,
                "Calibration AC, suspend or QoS evidence failed replay")
        if name != "cpu":
            witness = check_reference(base, evidence["witness"])
            require(Path(argv[2]).parts[-3:] == witness.parts[-3:], "Retained command used a different witness")
            exact = exact_cost(formula.read_bytes(), witness.read_bytes(), fixture["variables"])
            expected_prefix = f"[VERIFY PASS] hard_violations=0 soft_cost={exact} arena_high_water_bytes="
            raw = stdout.read_text(encoding="ascii")
            require(evidence["exit_code"] == 0 and valid and evidence["cost"] == str(exact)
                    and raw.startswith(expected_prefix) and raw[len(expected_prefix):].strip().isdecimal()
                    and int(raw[len(expected_prefix):].strip()) <= ARENA_LIMIT_BYTES, "Retained verifier receipt changed")
        else:
            budget = budget_for(fixture["tier"], tuning=fixture["controls"]["purpose"] == "tuning")
            require(argv[2:5] == ["A", str(budget), fixture["seed"]] and Path(argv[5]).parts[-2:] == Path(KERNEL).parts
                    and Path(argv[6]).name == "QnnHtp.dll" and Path(argv[7]).name == VERIFIER
                    and Path(argv[8]).parts[-3:] == (*formula.parent.parts[-2:], "incidents"),
                    "Retained native control arguments changed")
    if row["cpu"]["exit_code"] == 0 and row["cpu"]["power_valid"] is True:
        value = strict_json(check_reference(base, row["cpu"]["stdout"]).read_bytes())
        grade, detail, timing = classify_native(value, fixture, budget_for(fixture["tier"], tuning=fixture["controls"]["purpose"] == "tuning"))
        require((grade, detail, timing) == (row["qualified"], row["detail"], row["timing"]), "Retained timing verdict failed replay")
        require(not grade or row.get("final_verification", {}).get("cost") == value["witnesses"][-1]["cost"],
                "Retained final witness differs from native credit")
    else:
        require(row["qualified"] is False, "A failed native calibration was credited")
    return {**row, "record": reference(path, base)}


def calibration_trial(launch_trial, args, base: Path, coordinator: Path, verifier: Path,
                      slot: CaseSlot, profile: dict, purpose: str) -> dict:
    generated, _, _ = generate(slot, **profile, purpose=purpose)
    name = f"{slot.id}-{generated['instance_seed']}"
    matches = sorted((base / purpose).glob(f"{name}*/qualification.json"))
    require(len(matches) <= 1, "A calibration fingerprint has multiple completed observations")
    return (verify_receipt(base, matches[0], generated) if matches else
            run_case(launch_trial, args, base, coordinator, verifier, slot, profile, purpose))


def fit_profile(launch_trial, args, base, coordinator, verifier, slot, profile, purpose):
    rows = []
    minimum, maximum = (120, 260) if slot.tier == "frontier" else (12, 260)
    if slot.family == FAMILIES[0]:
        maximum -= maximum % 3
    unit = 3 if slot.family == FAMILIES[0] else 1
    portfolio = profile.copy()
    fast, slow = None, None
    for index in range(args.max_attempts):
        if disk_footprint(ROOT) >= DISK_LIMIT_BYTES - 8 * 1024 * 1024:
            raise ValueError("Calibration does not fit the remaining project disk budget")
        row = calibration_trial(launch_trial, args, base, coordinator, verifier, slot, profile, purpose)
        rows.append(row)
        elapsed = row.get("timing", {}).get("closure_microseconds")
        print(f"{purpose} {slot.id} ratio={slot.ratio} vars={row['fixture']['variables']} density={profile['density']} "
              f"coupling={profile['coupling']} "
              f"closure_us={elapsed} qualified={row['qualified']} ({row['detail']})", flush=True)
        require(row["cpu"]["power_valid"] is True, "Calibration stopped after losing verified AC power or observing system suspend")
        require(row["cpu"]["exit_code"] == 0, "Calibration stopped after a nonzero native run exit")
        if row["qualified"]:
            return row, rows
        size = row["fixture"]["variables"]
        if slot.tier == "frontier":
            # A closed proof is useful feedback even when the requested tier requires it open.
            if row["timing"]["terminal_reason"] == "proved_optimum":
                size = min(maximum, size + 12 + index * 3)
            else:
                size = min(maximum, size + 11) if size < maximum - 11 and index % 2 == 0 else max(minimum, size - 13)
                profile = {**profile, "density": max(20, profile["density"] - 9)}
        else:
            lower, upper = RANGES_MS[slot.tier]
            if elapsed is not None and elapsed < lower * 1000:
                fast = size if fast is None else max(fast, size)
                size = (fast + slow) // 2 if slow is not None and slow > fast + unit else int(size * 1.20) + unit
            elif elapsed is None or elapsed > upper * 1000:
                slow = size if slow is None else min(slow, size)
                size = (fast + slow) // 2 if fast is not None and slow > fast + unit else int(size * 0.85)
            if slow is not None and fast is not None and slow <= fast + 2 * unit:
                size = (fast + slow) // 2 + (0, unit, -unit, 2 * unit, -2 * unit)[index % 5]
            if index % 5 == 4:
                # Question a narrow bracket with a distinct density and weighted relationship profile.
                cycle = index // 5 % 4
                profile = {**profile, "density": min(350, max(20, portfolio["density"] + (12, -15, 25, -28)[cycle])),
                           "coupling": min(600, max(0, portfolio["coupling"] + (40, 100, -40, 150)[cycle]))}
                fast, slow = None, None
        clamped = max(minimum, min(maximum, size))
        profile = {**profile, "variables": clamped, "nonce": profile["nonce"] + 1}
    return None, rows


def preserve_bytes(path: Path, payload: bytes) -> None:
    if path.exists():
        require(regular_file(path).read_bytes() == payload, f"Existing calibration artifact changed: {path.name}")
    else:
        write_new(path, payload)


def freeze(base: Path, results: list[dict], context: dict) -> Path:
    slots = case_slots()
    require(len(results) == len(slots) == 96 and all(report["qualified"] is True for report in results),
            "Every frozen case must have a passing native qualification")
    fixture_dir = ROOT / "fixtures" / "gate3"
    manifest = {"schema": SCHEMA, "calibration_schema": CALIBRATION_SCHEMA,
                "gate2_receipt_sha256": context["gate2_receipt_sha256"], "cases": []}
    for slot, report in zip(slots, results, strict=True):
        fixture = report["fixture"]
        require((fixture["id"], fixture["tier"], fixture["family"], fixture["ratio"]) == (slot.id, slot.tier, slot.family, slot.ratio),
                "Qualification rows are incomplete or reordered")
        formula = check_reference(base, fixture["instance"])
        plant = check_reference(base, fixture["plant"])
        qualified = check_reference(base, report["record"])
        file, plant_file = f"{slot.id}.wcnf", f"{slot.id}.plant.witness"
        preserve_bytes(fixture_dir / file, formula.read_bytes())
        preserve_bytes(fixture_dir / plant_file, plant.read_bytes())
        manifest["cases"].append({key: value for key, value in fixture.items() if key not in {"instance", "plant"}} | {
            "file": file, "path": f"fixtures/gate3/{file}", "plant_file": plant_file,
            "plant_sha256": file_digest(plant), "calibration": reference(qualified, base),
            "qualified_cost": report["final_verification"]["cost"], "qualification": report["timing"],
        })
    target = fixture_dir / "manifest.json"
    preserve_bytes(target, canonical(manifest) + b"\n")
    return target


def context_for(args: argparse.Namespace, run: Path, coordinator: Path, verifier: Path) -> dict:
    from jovin.__main__ import passing_gate, read_chain
    from jovin.evidence import digest, source_snapshot

    trust = args.trust.resolve(strict=True)
    require(not trust.is_relative_to(ROOT), "Calibration trust must live outside the project")
    key = regular_file(trust / "jovin.key").read_bytes()
    entries, states = read_chain(run / "jovin.jsonl", trust / "trusted-head.json", key, source_snapshot(ROOT),
                                 require_current=False)
    require(states[:3] == ["pass", "pass", "pass"] and states[3] != "pass", "Gate 2 must pass before calibration")
    gate2 = passing_gate(entries, 2)
    original_verifier = strict_json((run / "gate1/gate1.json").read_bytes())["assets"]["verifier"]
    require(original_verifier["sha256"] == file_digest(verifier), "Calibration must use the sealed standalone verifier")
    runtime_dll = regular_file(args.qnn_runtime / "QnnHtp.dll")
    original_runtime = strict_json((run / "gate0/gate0.json").read_bytes())["runtime_observations"]["after"]["QnnHtp.dll"]
    require(runtime_dll == Path(original_runtime["path"]) and file_digest(runtime_dll) == original_runtime["sha256"],
            "Calibration runtime differs from the sealed hardware runtime")
    return {"schema": CALIBRATION_SCHEMA, "platform": sysconfig.get_platform(),
            "gate2_receipt_sha256": digest(canonical(gate2)), "gate2_report": gate2["body"]["report"],
            "assets": {name: {"sha256": file_digest(path), "bytes": path.stat().st_size}
                       for name, path in (("coordinator", coordinator), ("verifier", verifier), ("kernel", args.kernel),
                                          ("generator", ROOT / "fixtures/gate3/generator.py"), ("calibrator", Path(__file__)),
                                          ("htp_runtime", runtime_dll))}}


def calibrate(args: argparse.Namespace) -> int:
    from tools.gate3_ledger import writer_mutex
    from tools.gate3_windows import evaluate_energy, execution_state, launch_trial

    require(sysconfig.get_platform() == "win-arm64" and sys.version_info[:2] == (3, 12),
            "Gate 3 calibration requires native Windows ARM64 Python 3.12")
    require(1 <= args.max_attempts <= 64, "Calibration attempts must be in 1..64 per group or slot")
    require(args.qnn_runtime.is_absolute(), "Calibration requires an absolute QAIRT runtime path")
    run = args.run.resolve(strict=True)
    require(run.parent == ROOT / "mission_lab" / "runs", "Use the sealed study run directory")
    coordinator = regular_file((args.coordinator or run / "bin" / COORDINATOR).absolute())
    verifier = regular_file(run / "bin" / VERIFIER)
    require(all(pe_machine(path) == 0xAA64 for path in (coordinator, verifier)), "Calibration needs both native ARM64 binaries")
    args.kernel = regular_file(ROOT / KERNEL)
    base = run / "gate3" / "calibration"
    preflight = regular_file(base.parent / "preflight" / "preflight.json")
    preflight_payload = strict_json(preflight.read_bytes())
    require(preflight_payload.get("passed") is True and preflight_payload["job"]["passed"] is True
            and preflight_payload["execution_state"]["restored"] is True
            and preflight_payload["energy"]["available"] is True
            and evaluate_energy(preflight_payload["start"], preflight_payload["end"], require_power_agreement=True)
            == preflight_payload["energy"], "Hardware and Windows preflight must replay before calibration")
    args.context = context_for(args, run, coordinator, verifier)
    args.context["preflight"] = reference(preflight, base.parent)
    with writer_mutex(str(base.parent)), execution_state() as sleep_request:
        args.sleep_request = sleep_request
        preserve_bytes(base / "context.json", canonical(args.context) + b"\n")
        profiles, incomplete = {}, []
        for family in FAMILIES:
            for tier in TIERS:
                for ratio in RATIOS:
                    seed_slot = CaseSlot(family, tier, 0, ratio)
                    result, attempts = fit_profile(launch_trial, args, base, coordinator, verifier, seed_slot, controls(seed_slot, 0), "tuning")
                    if result is None:
                        incomplete.append((family, tier, ratio))
                        print(f"No tuned profile for {family} {tier} ratio {ratio} after {len(attempts)} attempts.", flush=True)
                        continue
                    profiles[(family, tier, ratio)] = {key: result["fixture"]["controls"][key]
                                                       for key in ("variables", "density", "pressure", "coupling", "nonce")}
        tuned = [{"family": family, "tier": tier, "ratio": ratio, "controls": row}
                 for (family, tier, ratio), row in profiles.items()]
        if not incomplete:
            preserve_bytes(base / "tuning-results.json", canonical(tuned) + b"\n")
        if args.tune_only:
            print(f"Selected {len(tuned)} disjoint tuning profiles")
            return 1 if incomplete else 0
        results = []
        missing_cases = []
        for slot in case_slots():
            group = (slot.family, slot.tier, slot.ratio)
            profile = dict(profiles.get(group, controls(slot, 0)))
            result, attempts = fit_profile(launch_trial, args, base, coordinator, verifier, slot, profile, "qualification")
            if result is None:
                missing_cases.append(slot.id)
                print(f"No qualification for {slot.id}. All {len(attempts)} attempts retained.", flush=True)
                continue
            results.append(result)
        require(not incomplete and not missing_cases,
                f"Retained {len(profiles)}/36 tuned profiles and {len(results)}/96 qualifications. "
                f"Incomplete tuning groups: {incomplete}. Missing qualifications: {', '.join(missing_cases)}.")
        capture = {"schema": CALIBRATION_SCHEMA, "context": args.context, "accepted": [row["record"] for row in results]}
        preserve_bytes(base / "calibration.json", canonical(capture) + b"\n")
        print(f"Frozen {len(results)} cases in {freeze(base, results, args.context)}")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--trust", type=Path, required=True)
    parser.add_argument("--qnn-runtime", type=Path, required=True)
    parser.add_argument("--coordinator", type=Path, help="Existing native build if it is not already staged in the shared bin")
    parser.add_argument("--max-attempts", type=int, default=16)
    parser.add_argument("--tune-only", action="store_true")
    try:
        return calibrate(parser.parse_args())
    except (OSError, ValueError, KeyError, TimeoutError) as error:
        print(f"Gate 3 calibration: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
