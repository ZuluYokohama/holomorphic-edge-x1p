"""Run or resume the serial Gate 3 study against a frozen native source revision."""

import argparse
import ctypes
import os
import secrets
import sys
import sysconfig
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jovin.__main__ import passing_gate, read_chain, write_exclusive
from jovin.evidence import (
    canonical,
    check_reference,
    digest,
    disk_footprint,
    file_digest,
    reference,
    source_snapshot,
    strict_json,
)
from jovin.gate1 import KERNEL, require
from jovin.gate3 import (
    arm_assets,
    check_source_builds,
    energy_evidence,
    inspect_trial,
    parse_case,
    schedule,
)
from tools.gate3_ledger import Ledger, writer_mutex


def put(path, obj):
    raw = canonical(obj) + b"\n"
    if path.exists():
        require(path.read_bytes() == raw, f"Frozen artifact differs: {path}")
    else:
        write_exclusive(path, raw)
    return path


def durable_files(directory, base):
    files = []
    for file in sorted(directory.rglob("*")):
        if file.is_file():
            with file.open("rb+") as stream:
                os.fsync(stream.fileno())
            files.append(reference(file, base))
    return files


def provision(run, trust):
    source = source_snapshot(ROOT)
    entries, states = read_chain(
        run / "jovin.jsonl", trust / "trusted-head.json", (trust / "jovin.key").read_bytes(), source
    )
    require(
        states[:3] == ["pass"] * 3 and states[3] == "pending" and entries[-1]["body"].get("for_gate") == 3,
        "Enroll the Gate 3 revision against the Gate 2 seal first",
    )
    base = run / "gate3"
    revision = run / "source-revisions" / source["source_sha256"]
    calibration_source = next(
        e["body"]["source"]["source_sha256"] for e in entries if e["body"].get("for_gate") == 3
    )
    baseline = run / "source-revisions" / calibration_source
    manifest = revision / "fixtures/gate3/manifest.json"
    cases = strict_json(manifest.read_bytes())["cases"]
    jobs = schedule(cases)
    gate2 = passing_gate(entries, 2)
    predecessor_file = check_reference(run, gate2["body"]["report"])
    preflight_file = base / "preflight/preflight.json"
    preflight = strict_json(preflight_file.read_bytes())
    require(preflight["passed"] is True, "Windows preflight did not pass")
    from tools.run_gate0 import runtime_fingerprints

    prior = strict_json((run / "gate0/gate0.json").read_bytes())["runtime_observations"]["after"]
    qnn = Path(prior["QnnHtp.dll"]["path"])
    require(runtime_fingerprints(qnn.parent) == prior, "The live hardware runtime differs from Gate 0")
    prepare = qnn.with_name("QnnHtpPrepare.dll")
    assets = {
        "coordinator": reference(run / "bin/hx1p_gate3.exe", run),
        "verifier": reference(run / "bin/hhx_wcnf_verify.exe", run),
        "kernel": reference(baseline / KERNEL, run),
        "build": reference(base / "build/gate3_manifest.json", run),
        "build_log": reference(base / "build/gate3-build.log", run),
        "accelerator_coordinator": reference(run / "bin/hx1p_gate3_adreno.exe", run),
        "accelerator_kernel": reference(revision / "kernels/hx1p_gate3_adreno.cl", run),
        "accelerator_build": reference(base / "build/gate3_adreno_manifest.json", run),
        "accelerator_build_log": reference(base / "build/gate3-adreno-build.log", run),
    }
    history = next((base / "campaign-history").glob("*/history-receipt.json"))
    require(
        assets["verifier"]["sha256"]
        == strict_json((run / "gate1/gate1.json").read_bytes())["assets"]["verifier"]["sha256"],
        "Separate verifier differs from Gate 1",
    )
    plan = {
        "schema": "hhx-edge-x1p.gate3-study.v2",
        "calibration_source_sha256": calibration_source,
        "source_sha256": source["source_sha256"],
        "ast_sha256": source["ast_sha256"],
        "control_graph_sha256": source["control_graph_sha256"],
        "gate2_receipt_sha256": digest(canonical(gate2)),
        "gate2_report": reference(predecessor_file, run),
        "manifest": reference(manifest, run),
        "calibration": reference(base / "calibration/calibration.json", run),
        "previous_campaign": reference(history, run),
        "watchdog_incident": reference(base / "hardware-recovery/slot-010-01-watchdog.json", run),
        "accelerator_controls": reference(base / "hardware-recovery/accelerator-controls.json", run),
        "preflight": reference(preflight_file, run),
        "meter_controls": reference(base / "preflight/meter-controls.json", run),
        "direct_probe": reference(base / "preflight/direct-emi-probe.json", run),
        "solver_controls": reference(base / "solver-controls/solver-controls.json", run),
        "assets": assets,
        "qnn": prior,
        "qnn_prepare": {"path": str(prepare), "sha256": file_digest(prepare), "bytes": prepare.stat().st_size},
        "jobs": jobs,
        "settle_s": 1.25,
    }
    check_source_builds(run, plan, source)
    return plan


class Signal:
    """A per-attempt optional native notification, never a barrier for the Oryon workers."""

    def __init__(self, name):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel.CreateEventW.restype = wintypes.HANDLE
        self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.name = name
        self.handle = self.kernel.CreateEventW(None, True, False, name)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def wait(self, milliseconds):
        state = self.kernel.WaitForSingleObject(self.handle, milliseconds)
        if state not in (0, 258):
            raise ctypes.WinError(ctypes.get_last_error())
        return state == 0

    def close(self):
        self.kernel.CloseHandle(self.handle)


def run_one(base, plan, job, case, folder, attempt, meter, mark_interrupt):
    from tools.gate3_windows import (
        assess_windows_interval,
        launch_trial,
    )

    run = base.parent
    assets = plan["assets"]
    selected = arm_assets(assets, job["arm"])
    kernel = run / selected["kernel"]["path"]
    fixture = (run / plan["manifest"]["path"]).parent / case["file"]
    require(file_digest(fixture) == case["sha256"], "Frozen instance changed before launch")
    argv = [
        str(run / selected["coordinator"]["path"]),
        str(fixture),
        job["arm"],
        str(job["budget_ms"]),
        job["seed"],
        str(kernel),
        plan["qnn"]["QnnHtp.dll"]["path"],
        str(run / assets["verifier"]["path"]),
        str(folder / "incidents"),
    ]
    stdout, stderr = folder / "stdout.log", folder / "stderr.log"
    name = f"Local\\HX1PG3-{os.getpid()}-{job['slot']}-{attempt}"
    start, end = Signal(name + "-start"), Signal(name + "-end")
    environment = dict(os.environ, HX1P_GATE3_ACTIVE_START=start.name, HX1P_GATE3_ACTIVE_END=end.name)
    samples = []
    try:
        samples.append(meter.sample())
        with launch_trial(argv, cwd=folder, stdout_path=stdout, stderr_path=stderr, env=environment) as trial:
            qos = trial.qos
            require(
                qos["verified"] and qos["execution_speed_controlled"] and not qos["eco_qos_enabled"],
                "Native coordinator EcoQoS opt-out did not read back",
            )
            limit = time.monotonic() + job["budget_ms"] / 1000 + 45
            start_observed = start.wait(3000)
            samples.append(meter.sample())
            end_observed = False
            while trial.poll() is None and time.monotonic() < limit:
                end_observed = end.wait(950)
                samples.append(meter.sample())
                if end_observed:
                    break
                if mark_interrupt and start_observed and not end.wait(0):
                    from tools.gate3_checkpoint import note_active

                    key, study = mark_interrupt
                    if note_active(base, key, study, trial, attempt):
                        mark_interrupt = None
            if not end_observed and end.wait(0):
                end_observed = True
                samples.append(meter.sample())
            try:
                code = trial.wait(timeout_s=max(0.0, limit - time.monotonic()))
            except TimeoutError:
                trial.terminate()
                raise ValueError("Native coordinator exceeded its cleanup budget")
            final_sample = meter.sample()
    finally:
        start.close()
        end.close()
    power = assess_windows_interval(samples[0], final_sample)
    all_samples = [*samples, final_sample]
    power["all_sampled_ac"] = all(s["system"]["ac_connected"] is True for s in all_samples)
    power["valid"] &= power["all_sampled_ac"]
    raw = strict_json(stdout.read_bytes())
    clock = raw.get("clock", {})
    energy = energy_evidence(clock, samples, start_observed, end_observed)
    telemetry = {
        "samples": samples,
        "after_exit": final_sample,
        "start_signaled": start_observed,
        "end_signaled": end_observed,
        "qos": qos,
        "window": power,
        **energy,
    }
    put(folder / "telemetry.json", telemetry)
    from tools.gate3_watchdog import watchdog_trial_window

    window = watchdog_trial_window(job["slot"], clock, telemetry)
    htp = raw.get("htp", {})
    prepare_timeout = (
        code == 1
        and job["arm"] == "D"
        and raw.get("passed") is False
        and htp.get("stage") == "create_htp_bucket_graph"
        and htp.get("qnn_status") == 4000
        and htp.get("executions") == 0
    )
    require(code == 0 or prepare_timeout, f"Native trial exited {code}: {stderr}")
    result = None
    if code == 0:
        result = inspect_trial(folder, raw, parse_case(fixture, case), job, sharded=True)
        result.update({k: energy[k] for k in ("energy_j", "energy_reason", "energy_source")})
        result["watchdog_window"] = window
    files = durable_files(folder, base)
    return {
        "result": result,
        "files": files,
        "argv": argv,
        "exit_code": code,
        "recoverable": "QNN graph creation returned 4000 before first execution" if prepare_timeout else None,
        "executables": {
            "coordinator": selected["coordinator"]["sha256"],
            "verifier": assets["verifier"]["sha256"],
        },
        "interval": power,
        "watchdog_window": window,
    }


def drive(run, trust, plan):
    from tools.gate3_checkpoint import SLOT, read_resume, supervisor_token
    from tools.gate3_watchdog import audit_watchdog_windows
    from tools.gate3_windows import WindowsTelemetry, execution_state, settle

    supervisor_token()
    base = run / "gate3"
    manifest = check_reference(run, plan["manifest"])
    cases = {r["id"]: r for r in strict_json(manifest.read_bytes())["cases"]}
    key = (trust / "jovin.key").read_bytes()
    study = digest(canonical(plan))
    with writer_mutex(str(base)), execution_state() as sleep_policy, WindowsTelemetry() as meter:
        ledger = Ledger(base / "trials.jsonl", trust, key, study)
        resumed = read_resume(base, key, study)
        committed = [r for r in ledger.events if r["kind"] == "committed"]
        recent_windows = [
            strict_json(check_reference(base, r["capture"]).read_bytes())["watchdog_window"]
            for r in committed[-4:]
        ]
        require(
            [e["slot"] for e in committed] == list(range(1, len(committed) + 1)),
            "Duplicate or missing committed slots",
        )
        quiet = None
        if ledger.events:
            quiet = settle(1.25)
        if ledger.events and ledger.events[-1]["kind"] == "started":
            event = ledger.events[-1]
            abandoned = base / "trials" / f"{event['slot']:03d}-{event['attempt']:02d}"
            deliberate = resumed and (event["slot"], event["attempt"]) == (SLOT, resumed["attempt"])
            ledger.append(
                {
                    "kind": "interrupted",
                    "slot": event["slot"],
                    "attempt": event["attempt"],
                    "reason": "deliberate live checkpoint"
                    if deliberate
                    else "supervisor restarted with durable pending attempt",
                    "partial_files": durable_files(abandoned, base),
                }
            )
        completed = len(committed)
        while completed < len(plan["jobs"]):
            job = plan["jobs"][completed]
            while meter.sample()["system"]["ac_connected"] is not True:
                time.sleep(10)
            slot = job["slot"]
            attempt = 1 + sum(e["kind"] == "started" and e["slot"] == slot for e in ledger.events)
            folder = base / "trials" / f"{slot:03d}-{attempt:02d}"
            ledger.append(
                {
                    "kind": "started",
                    "slot": slot,
                    "attempt": attempt,
                    "job": job,
                    "prior_settle": quiet,
                    "supervisor_pid": os.getpid(),
                    "execution_request": sleep_policy["requested_flags"],
                }
            )
            folder.mkdir(parents=True, exist_ok=False)
            checkpoint = (key, study) if slot == SLOT and resumed is None else None
            row = run_one(base, plan, job, cases[job["case"]], folder, attempt, meter, checkpoint)
            capture = put(folder / "capture.json", row)
            windows = [w for w in recent_windows if w["slot"] != slot] + [row["watchdog_window"]]
            watchdog = audit_watchdog_windows(windows, publication_grace_ms=0)
            if not watchdog["passed"]:
                incident = put(folder / "watchdog-stop.json", watchdog)
                ledger.append(
                    {
                        "kind": "interrupted",
                        "slot": slot,
                        "attempt": attempt,
                        "reason": "Windows GPU watchdog",
                        "capture": reference(capture, base),
                        "incident": reference(incident, base),
                    }
                )
                raise ValueError(f"Windows recorded a GPU reset during the study: {incident}")
            missed = checkpoint is not None and row["interval"].get("valid") is True and not row["recoverable"]
            if missed or row["interval"].get("valid") is not True or row["recoverable"]:
                reason = row["recoverable"] or (
                    "checkpoint trial ended before interruption" if missed else "AC or suspend discontinuity"
                )
                ledger.append(
                    {
                        "kind": "interrupted",
                        "slot": slot,
                        "attempt": attempt,
                        "reason": reason,
                        "capture": reference(capture, base),
                    }
                )
                quiet = settle(1.25)
                if missed or row["recoverable"]:
                    failures = sum(e.get("slot") == slot and e.get("reason") == reason for e in ledger.events)
                    require(failures < 3, f"Three attempts at slot {slot}: {reason}")
                continue
            ledger.append(
                {"kind": "committed", "slot": slot, "attempt": attempt, "capture": reference(capture, base)}
            )
            completed += 1
            recent_windows = windows[-4:]
            quiet = settle(1.25)
            if slot % 8 == 0:
                print(f"Committed {slot}/768", flush=True)
                require(disk_footprint(ROOT) < 3_900_000_000, "Insufficient remaining study storage")


def controller(run, trust, plan):
    from tools.gate3_checkpoint import active_interruption, launch_worker, read_resume
    from tools.gate3_windows import execution_state

    base = run / "gate3"
    worker_cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "--run", str(run)]
    key = (trust / "jovin.key").read_bytes()
    study = digest(canonical(plan))
    with writer_mutex(str(base) + "-controller"), execution_state():
        interrupted = read_resume(base, key, study) is not None
        while True:
            with launch_worker(worker_cmd, ROOT, secrets.token_hex(16)) as worker:
                while (code := worker.poll()) is None:
                    if not interrupted and active_interruption(base, key, study, worker):
                        interrupted = True
                        break
                    time.sleep(0.15 if not interrupted else 0.8)
                else:
                    require(code == 0 and interrupted, f"Study worker exited {code} before the run was complete")
                    return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--worker", action="store_true")
    args = parser.parse_args()
    require(sysconfig.get_platform() == "win-arm64", "Use native ARM64 Python")
    run = args.run.resolve(strict=True)
    require(run.parent == ROOT / "mission_lab/runs", "Use the sealed native run directory")
    trust = Path(os.environ["LOCALAPPDATA"]) / "HolomorphicEdgeX1P/trust" / run.name
    plan = provision(run, trust)
    if args.worker:
        require(
            strict_json((run / "gate3/study.json").read_bytes()) == plan,
            "Supervisor inputs differ from the frozen study",
        )
        drive(run, trust, plan)
    else:
        from jovin.gate3 import check_frozen_inputs

        check_frozen_inputs(run / "gate3", plan, (trust / "jovin.key").read_bytes())
        put(run / "gate3/study.json", plan)
        controller(run, trust, plan)
        from jovin.gate3 import finish_study

        finish_study(run, trust, plan)


if __name__ == "__main__":
    main()
