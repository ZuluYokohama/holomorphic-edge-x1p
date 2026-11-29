"""Capture paired native Adreno Gate 2 trials under the sealed Gate 1 run."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from run_gate0 import runtime_fingerprints
from run_gate1 import place_file

from jovin.evidence import (
    DISK_LIMIT_BYTES,
    MAX_OUTPUT_BYTES,
    canonical,
    disk_footprint,
    file_digest,
    pe_machine,
    reference,
    regular_file,
    source_snapshot,
    strict_json,
)
from jovin.gate1 import KERNEL, VERIFIER, require
from jovin.gate2 import (
    BUILD_MANIFEST,
    COORDINATOR,
    FIXTURES,
    REPORT_SCHEMA,
    SHA256,
    analyze_gate2,
    trial_id,
    trials,
    wanted_cases,
    wanted_reverse,
)


def native_process(argv: list[str], cwd: Path, base: Path, prefix: str = "") -> dict:
    out = cwd / f"{prefix}stdout.log"
    err = cwd / f"{prefix}stderr.log"
    start = time.monotonic_ns()
    with out.open("xb") as stdout, err.open("xb") as stderr:
        try:
            result = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout,
                                    stderr=stderr, check=False, timeout=60)
            exit_code = result.returncode
        except subprocess.TimeoutExpired:
            exit_code = -1
            stderr.write(b"Process exceeded the 60 second capture deadline\n")
    require(max(out.stat().st_size, err.stat().st_size) <= MAX_OUTPUT_BYTES, "Gate 2 process output exceeded its cap")
    return {"argv": argv, "exit_code": exit_code, "elapsed_ns": time.monotonic_ns() - start,
            "stdout": reference(out, base), "stderr": reference(err, base)}


def stage_inputs(root: Path, run: Path, verifier: Path) -> tuple[dict, dict]:
    fixtures = root / FIXTURES
    cases = {name: reference(place_file(fixtures / f"{name}.wcnf", run / "inputs" / f"{name}.wcnf"), run)
             for name in wanted_cases()}
    reverse = {}
    for name in wanted_reverse():
        witness = place_file(fixtures / f"{name}.reverse.witness", run / "inputs" / f"{name}.reverse.witness")
        cwd = run / "inputs" / f"verify-{name}"
        cwd.mkdir()
        verification = native_process([str(verifier), str(run / cases[name]["path"]), str(witness)], cwd, run)
        require(verification["exit_code"] == 0, f"Standalone verifier rejected reverse fixture {name}")
        reverse[name] = {"witness": reference(witness, run), "verification": verification}
    return cases, reverse


def run_gate2(args: argparse.Namespace) -> tuple[Path, dict]:
    require(sysconfig.get_platform() == "win-arm64" and sys.version_info[:2] == (3, 12),
            "Gate 2 requires native Windows ARM64 Python 3.12")
    root = args.root.resolve(strict=True)
    run = args.out.absolute()
    gate1_path = regular_file(args.gate1_report.absolute())
    require(run.parent == gate1_path.parent.parent and run.parent.is_dir(), "Use the sealed Gate 1 run directory")
    require(SHA256.fullmatch(args.gate1_receipt_sha256) is not None, "Invalid SHA-256 for the sealed Gate 1 receipt")
    gate1 = strict_json(gate1_path.read_bytes())
    require(gate1.get("status") == "pass" and gate1["summary"]["passed_runs"] == 240, "Gate 1 must have passed")
    source = source_snapshot(root)
    build = args.build_dir.absolute() if args.build_dir else root / "build"
    kernel = regular_file((args.kernel or root / KERNEL).absolute())
    require(kernel == root / KERNEL, "Use the enrolled Gate 2 kernel path")
    binary_dir = run.parent / "bin"
    verifier = regular_file(binary_dir / VERIFIER)
    verifier_identity = reference(verifier, run.parent)
    require(verifier_identity == gate1["assets"]["verifier"] and pe_machine(verifier) == 0xAA64,
            "The native verifier differs from the sealed Gate 1 executable")
    runtime = runtime_fingerprints(None)["OpenCL.dll"]
    require(runtime == gate1["qnn_runtime"]["after"]["OpenCL.dll"], "OpenCL runtime changed since Gate 1")
    require(disk_footprint(root) < DISK_LIMIT_BYTES - 8 * 1024 * 1024, "Insufficient disk budget for the paired capture")

    run.mkdir()
    coordinator = place_file(build / COORDINATOR, binary_dir / COORDINATOR)
    require(pe_machine(coordinator) == 0xAA64, "Gate 2 coordinator must be a native Windows ARM64 PE")
    assets = {"coordinator": reference(coordinator, run.parent), "verifier": verifier_identity}
    for name, path in (("kernel", kernel), ("build_manifest", build / BUILD_MANIFEST),
                       ("build_log", build / "gate2-build.log")):
        staged = place_file(path, run / "assets" / path.name)
        assets[name] = reference(staged, run)
    staged_build = strict_json((run / assets["build_manifest"]["path"]).read_bytes())
    require(staged_build.get("source_sha256") == source["source_sha256"],
            "Gate 2 binary was built for different source")
    require(all(staged_build["artifacts"][COORDINATOR][key] == assets["coordinator"][key] for key in ("bytes", "sha256")),
            "Gate 2 binary does not match the native build manifest")
    cases, reverse = stage_inputs(root, run, verifier)
    attempts = []
    capture = run / "attempts.jsonl"
    schedule = trials()
    with capture.open("xb") as stream:
        for index, (profile, stride) in enumerate(schedule, 1):
            name = trial_id(profile, stride)
            cwd = run / "trials" / name
            cwd.mkdir(parents=True)
            case = run / cases[profile.case]["path"]
            reverse_arg = str(run / reverse[profile.case]["witness"]["path"]) if profile.reverse else "-"
            witness = cwd / "output.witness"
            argv = [str(coordinator), str(case), str(run / assets["kernel"]["path"]), str(profile.chains),
                    str(stride), profile.seed, str(profile.steps), reverse_arg, str(witness)]
            row = {"id": name, "coordinator_sha256": assets["coordinator"]["sha256"],
                   "verifier_sha256": assets["verifier"]["sha256"], **native_process(argv, cwd, run),
                   "witness": None, "verification": None}
            if witness.exists():
                row["witness"] = reference(regular_file(witness), run)
                row["verification"] = native_process([str(verifier), str(case), str(witness)], cwd, run, "verify-")
            stream.write(canonical(row) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
            attempts.append(row)
            require(disk_footprint(root) < DISK_LIMIT_BYTES, "Gate 2 stopped at the disk cap")
            print(f"{index}/{len(schedule)} {name} native exit {row['exit_code']}", file=sys.stderr, flush=True)
    after = runtime_fingerprints(None)["OpenCL.dll"]
    require(runtime == after and source_snapshot(root) == source, "Source or OpenCL runtime changed during Gate 2")
    disk = disk_footprint(root)
    if not run.is_relative_to(root):
        disk += disk_footprint(run)
    report = {
        "schema": REPORT_SCHEMA,
        "python_platform": sysconfig.get_platform(),
        **{name: source[name] for name in ("source_sha256", "ast_sha256", "control_graph_sha256")},
        "gate1_sha256": file_digest(gate1_path),
        "gate1_receipt_sha256": args.gate1_receipt_sha256,
        "kernel_source": KERNEL,
        "assets": assets,
        "opencl_runtime": {"before": runtime, "after": after},
        "cases": cases,
        "reverse_inputs": reverse,
        "attempts": attempts,
        "attempts_capture": reference(capture, run),
        "disk_bytes": disk,
        "disk_limit_bytes": DISK_LIMIT_BYTES,
    }
    report.update(analyze_gate2(run, report, source, gate1_path))
    output = run / "gate2.json"
    with output.open("xb") as stream:
        stream.write(canonical(report) + b"\n")
    return output, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--kernel", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--gate1-report", type=Path, required=True)
    parser.add_argument("--gate1-receipt-sha256", required=True)
    try:
        output, report = run_gate2(parser.parse_args())
        print(canonical({"report": str(output), "status": report["status"],
                         "summary": report["summary"]}).decode("ascii"))
        return 0 if report["status"] == "pass" else 1
    except (OSError, ValueError, SyntaxError, KeyError) as error:
        print(f"Gate 2 capture: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
