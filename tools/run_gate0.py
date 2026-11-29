"""Run the fixed Gate 0 native checks and retain their original observations."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
import time
from datetime import UTC, datetime
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE_ROOT))

from jovin.evidence import (
    BUILD_INPUTS,
    CHECKS,
    DISK_LIMIT_BYTES,
    FIXTURE,
    GATE_SCHEMA,
    MAX_OUTPUT_BYTES,
    RUNTIME_NAMES,
    WITNESS_PROCESS,
    EvidenceError,
    build_artifacts,
    build_status,
    canonical,
    cost_mutation,
    disk_footprint,
    file_digest,
    gate_status,
    pe_machine,
    policy_status,
    read_build_manifest,
    reference,
    regular_file,
    runtime_status,
    source_snapshot,
    validate_gate0,
)


def run_check(name: str, executable: Path, operands: list[str], run: Path, expected: dict | None,
              blocked_by: str | None = None) -> dict:
    check_dir = run / name
    check_dir.mkdir()
    bin_dir = run.parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    archived_executable = bin_dir / executable.name
    stdout_path, stderr_path = check_dir / "stdout.log", check_dir / "stderr.log"
    argv = [str(archived_executable), *operands]
    returncode = None
    unavailable = True
    detail = None
    identity = None
    start = time.monotonic_ns()
    with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
        try:
            if blocked_by is not None:
                raise EvidenceError(blocked_by)
            if expected is None:
                raise EvidenceError("No valid enrolled build manifest identifies this executable")
            if name == "hardware" and not operands:
                raise EvidenceError("Supply --qnn-runtime or HHX_QNN_RUNTIME for the hardware probe")
            if pe_machine(executable) != 0xAA64:
                raise EvidenceError("Executable PE header is not native ARM64")
            if not archived_executable.exists():
                shutil.copyfile(regular_file(executable), archived_executable)
            if pe_machine(archived_executable) != 0xAA64:
                raise EvidenceError("Copied executable is not native ARM64")
            identity = reference(regular_file(archived_executable), run.parent)
            if any(identity[field] != expected[field] for field in ("sha256", "bytes")):
                raise EvidenceError("Executable does not match the enrolled build manifest")
            try:
                child = subprocess.run(argv, cwd=check_dir, stdin=subprocess.DEVNULL,
                                       stdout=stdout, stderr=stderr, timeout=120, check=False)
                returncode = child.returncode
            except subprocess.TimeoutExpired:
                returncode = -1
                detail = "Process exceeded the 120 second deadline"
            unavailable = False
        except (OSError, EvidenceError) as error:
            detail = str(error)
            stderr.write((detail + "\n").encode("utf-8"))
    elapsed = time.monotonic_ns() - start
    for path in (stdout_path, stderr_path):
        if path.stat().st_size > MAX_OUTPUT_BYTES:
            raise EvidenceError(f"Output exceeded capture limit: {path}")
    return {
        "argv": argv,
        "status": policy_status(name, returncode, stdout_path.read_bytes(), unavailable, stderr_path.read_bytes()),
        "unavailable": unavailable,
        "exit_code": returncode,
        "elapsed_ns": elapsed,
        "detail": detail,
        "executable": identity,
        "stdout": reference(stdout_path, run),
        "stderr": reference(stderr_path, run),
    }


def run_roundtrip(root: Path, build_dir: Path, run: Path, artifacts: dict, source: dict) -> dict:
    fixture = run / "gate0-wide.wcnf"
    fixture_identity = None
    enrolled = next((row for row in source["files"] if row["path"] == FIXTURE), None)
    if enrolled is not None:
        shutil.copyfile(regular_file(root / FIXTURE), fixture)
        fixture_identity = reference(fixture, run)
        if any(enrolled[field] != fixture_identity[field] for field in ("sha256", "bytes")):
            raise EvidenceError("CPU witness fixture changed after source enrollment")

    name = "witness_solver"
    executable = WITNESS_PROCESS[name]
    solver = run_check(name, build_dir / executable, [str(fixture)], run, artifacts.get(executable),
                       None if fixture_identity is not None else "The enrolled CPU witness fixture is unavailable")
    original_path = run / solver["stdout"]["path"]
    mutated_path = run / "mutated_witness.log"
    mutated = None
    if solver["status"] == "pass":
        with mutated_path.open("xb") as stream:
            stream.write(cost_mutation(original_path.read_bytes()))
        mutated = reference(mutated_path, run)
    checks = {name: solver}
    for name, witness in (("witness_verify", original_path), ("witness_reject", mutated_path)):
        executable = WITNESS_PROCESS[name]
        checks[name] = run_check(name, build_dir / executable, [str(fixture), str(witness)], run,
                                 artifacts.get(executable),
                                 None if solver["status"] == "pass" else "The CPU did not produce a passing witness")
    return {"status": gate_status([row["status"] for row in checks.values()]),
            "fixture": fixture_identity, "mutated_witness": mutated, "checks": checks}


def runtime_fingerprints(qnn: Path | None) -> dict:
    files = {"OpenCL.dll": Path(os.environ["SystemRoot"]) / "System32" / "OpenCL.dll"}
    if qnn is not None:
        files.update({name: qnn / name for name in RUNTIME_NAMES - {"OpenCL.dll"}})
    identities = {}
    for name, path in files.items():
        if not path.is_file():
            continue
        regular_file(path)
        identity = {"path": str(path), "sha256": file_digest(path), "bytes": path.stat().st_size}
        if path.suffix.casefold() == ".dll":
            identity["machine"] = f"0x{pe_machine(path):04X}"
        identities[name] = identity
    return identities


def archive_build_evidence(build_dir: Path, run: Path) -> dict:
    evidence = {}
    for name, relative in BUILD_INPUTS.items():
        original = build_dir / relative
        if original.is_file():
            archived = run / "build-evidence" / original.name
            archived.parent.mkdir(exist_ok=True)
            shutil.copyfile(regular_file(original), archived)
            evidence[name] = reference(archived, run)
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=SOURCE_ROOT)
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--qnn-runtime", type=Path, help="Absolute directory containing QnnHtp.dll")
    args = parser.parse_args()
    try:
        if sysconfig.get_platform() != "win-arm64" or sys.version_info[:2] != (3, 12):
            raise EvidenceError("Gate 0 requires native Windows ARM64 Python 3.12")
        root = args.root.resolve(strict=True)
        build_dir = (args.build_dir or root / "build").absolute()
        run = args.out.absolute()
        source = source_snapshot(root)
        runtime = args.qnn_runtime
        if runtime is None and os.environ.get("HHX_QNN_RUNTIME"):
            runtime = Path(os.environ["HHX_QNN_RUNTIME"])
        if runtime is not None and not runtime.is_absolute():
            raise EvidenceError("QNN runtime directory must be absolute")
        run.mkdir(parents=True, exist_ok=False)

        manifest = None
        if (build_dir / "build_manifest.json").is_file():
            manifest_path = run / "build_manifest.json"
            shutil.copyfile(regular_file(build_dir / manifest_path.name), manifest_path)
            manifest = reference(manifest_path, run)
        build_evidence = archive_build_evidence(build_dir, run)
        artifacts = build_artifacts(run, manifest, source) or {}

        checks = {}
        runtime_observations = {}
        for name, (executable, fixed_operands) in CHECKS.items():
            operands = list(fixed_operands)
            if name == "hardware":
                if runtime is not None:
                    operands.extend(("--qnn-htp", str(runtime / "QnnHtp.dll")))
                runtime_observations["before"] = runtime_fingerprints(runtime)
            checks[name] = run_check(name, build_dir / executable, operands, run, artifacts.get(executable))
            if name == "hardware":
                runtime_observations["after"] = runtime_fingerprints(runtime)
        witness = run_roundtrip(root, build_dir, run, artifacts, source)
        if source != source_snapshot(root):
            raise EvidenceError("The enrolled source changed during Gate 0 capture")
        build = build_status(run, manifest, {**checks, **witness["checks"]}, source, build_evidence)
        runtime_result = runtime_status(runtime_observations, read_build_manifest(run, manifest, source),
                                        checks["hardware"]["argv"])
        disk_bytes = disk_footprint(root)
        if not run.is_relative_to(root):
            disk_bytes += disk_footprint(run)
        report = {
            "schema": GATE_SCHEMA,
            "binary_layout": "shared_run_bin",
            "created_utc": datetime.now(UTC).isoformat(),
            "python_platform": sysconfig.get_platform(),
            **{field: source[field] for field in ("source_sha256", "ast_sha256", "control_graph_sha256")},
            "status": gate_status([build, witness["status"], runtime_result,
                                   "pass" if disk_bytes < DISK_LIMIT_BYTES else "fail",
                                   *(row["status"] for row in checks.values())]),
            "checks": checks,
            "witness_roundtrip": witness,
            "build_manifest": manifest,
            "build_evidence": build_evidence,
            "build_status": build,
            "runtime_observations": runtime_observations,
            "runtime_status": runtime_result,
            "disk_bytes": disk_bytes,
            "disk_limit_bytes": DISK_LIMIT_BYTES,
        }
        report_path = run / "gate0.json"
        with report_path.open("xb") as stream:
            stream.write(canonical(report) + b"\n")
        validate_gate0(report_path, source)
        print(canonical({"report": str(report_path), "status": report["status"],
                         "build_status": build, "disk_bytes": disk_bytes, "witness_roundtrip": witness["status"],
                         "runtime_status": runtime_result,
                         "checks": {name: row["status"] for name, row in checks.items()}}).decode("ascii"))
        return 0 if report["status"] == "pass" else 1
    except (OSError, ValueError, SyntaxError) as error:
        print(f"Gate 0 capture: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
