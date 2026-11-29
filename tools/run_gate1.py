"""Run the native paired Gate 1 pilot and preserve every attempt."""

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
    DISK_LIMIT_BYTES,
    MAX_OUTPUT_BYTES,
    canonical,
    disk_footprint,
    file_digest,
    linked,
    pe_machine,
    reference,
    regular_file,
    source_snapshot,
    strict_json,
    validate_gate0,
)
from jovin.gate1 import (
    BUILD_MANIFEST,
    CASE_ROOT,
    COORDINATOR,
    KERNEL,
    REPORT_SCHEMA,
    VERIFIER,
    build_rows,
    inspect_attempt,
    paired_summary,
    pilot_status,
    read_corpus,
    require,
    schedule,
    validate_gate1,
)
from tools.run_gate0 import runtime_fingerprints


def place_file(original: Path, target: Path) -> Path:
    original = regular_file(original)
    if target.exists():
        staged = regular_file(target)
        require(staged.stat().st_size == original.stat().st_size and file_digest(staged) == file_digest(original),
                f"Existing shared run asset differs from build: {target.name}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with original.open("rb") as source, target.open("xb") as destination:
            shutil.copyfileobj(source, destination)
    return target


def collect_incidents(path: Path, run: Path) -> list[dict]:
    if not path.is_dir():
        return []
    require(not linked(path), "Pilot incident path is a link")
    artifacts = []
    for candidate in sorted(path.rglob("*")):
        require(not linked(candidate), "Pilot incident artifact is a link")
        if candidate.is_file():
            require(candidate.stat().st_size <= MAX_OUTPUT_BYTES, "Pilot incident exceeded the output limit")
            artifacts.append(reference(candidate, run))
    return artifacts


def run_trial(run: Path, index: int, job: tuple[dict, int, str], report: dict) -> dict:
    case, budget, arm = job
    private = run / "runs" / f"{index:03d}"
    private.mkdir(parents=True)
    fixture = run / report["cases"][case["id"]]["path"]
    incident = private / "incidents"
    assets = report["assets"]
    qnn = report["qnn_runtime"]["before"]["QnnHtp.dll"]["path"]
    argv = [str(run.parent / assets["coordinator"]["path"]), str(fixture), arm, str(budget), case["seed"],
            str(run / assets["kernel"]["path"]), qnn, str(run.parent / assets["verifier"]["path"]), str(incident)]
    stdout, stderr = private / "stdout.log", private / "stderr.log"
    start = time.monotonic_ns()
    with stdout.open("xb") as out, stderr.open("xb") as err:
        try:
            completed = subprocess.run(argv, cwd=private, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                       check=False, timeout=budget / 1000 + 45)
            exit_code = completed.returncode
        except subprocess.TimeoutExpired:
            exit_code = -1
            err.write(b"\nPilot process exceeded its cleanup deadline.\n")
        except OSError as error:
            exit_code = -2
            err.write(f"\nPilot process could not start: {error}\n".encode())
    elapsed = time.monotonic_ns() - start
    return {
        "request": {"case": case["id"], "budget_ms": budget, "arm": arm, "seed": case["seed"]},
        "argv": argv,
        "executables": {name: assets[name]["sha256"] for name in ("coordinator", "verifier")},
        "exit_code": exit_code,
        "elapsed_ns": elapsed,
        "stdout": reference(stdout, run),
        "stderr": reference(stderr, run),
        "incidents": collect_incidents(incident, run),
    }


def run_pilot(args: argparse.Namespace) -> tuple[Path, dict]:
    require(sysconfig.get_platform() == "win-arm64" and sys.version_info[:2] == (3, 12),
            "Gate 1 requires native Windows ARM64 Python 3.12")
    root = args.root.resolve(strict=True)
    run = args.out.absolute()
    binaries = args.bin.absolute() if args.bin else run.parent / "bin"
    gate0_report = regular_file(args.gate0_report.absolute())
    require(run.parent.is_dir() and binaries == run.parent / "bin" and gate0_report.parent.parent == run.parent,
            "Gate 0, Gate 1, and the shared bin must use one existing run directory")
    require(args.qnn_runtime.is_absolute(), "Use an absolute QAIRT runtime directory")
    build_dir = args.build_dir.absolute() if args.build_dir else root / "build"
    source = source_snapshot(root)
    gate0 = validate_gate0(gate0_report, source)
    require(gate0["status"] == "pass", "Gate 1 is blocked until Gate 0 passes on the enrolled source")
    qnn = runtime_fingerprints(args.qnn_runtime)
    require(qnn == gate0["runtime_observations"]["after"], "Gate 1 runtime differs from passing Gate 0")
    kernel = regular_file((args.kernel or root / KERNEL).absolute())
    require(kernel.is_relative_to(root), "Gate 1 kernel must be in the enrolled source tree")

    initial_disk = disk_footprint(root)
    require(initial_disk < DISK_LIMIT_BYTES, "The project already exceeds its disk budget")
    run.mkdir(exist_ok=False)
    assets = {}
    for name, filename in (("coordinator", COORDINATOR), ("verifier", VERIFIER)):
        binary = place_file(build_dir / filename, binaries / filename)
        require(pe_machine(binary) == 0xAA64, f"Pilot binary is not native ARM64: {filename}")
        assets[name] = reference(binary, run.parent)
    for name, path in (("kernel", kernel), ("build_manifest", build_dir / BUILD_MANIFEST)):
        original = place_file(path, run / "assets" / path.name)
        assets[name] = reference(original, run)

    corpus = place_file(root / CASE_ROOT / "manifest.json", run / "corpus" / "manifest.json")
    cases = strict_json(corpus.read_bytes())["cases"]
    copied = {case["id"]: reference(place_file(root / CASE_ROOT / case["file"], run / "corpus" / case["file"]), run)
              for case in cases}
    manifest_ref = reference(corpus, run)
    cases = read_corpus(run, manifest_ref, copied, source)
    report = {
        "schema": REPORT_SCHEMA,
        "created_utc": datetime.now(UTC).isoformat(),
        "python_platform": sysconfig.get_platform(),
        **{field: source[field] for field in ("source_sha256", "ast_sha256", "control_graph_sha256")},
        "gate0_sha256": file_digest(gate0_report),
        "assets": assets,
        "kernel_source": kernel.relative_to(root).as_posix(),
        "qnn_runtime": {"before": qnn, "after": qnn},
        "corpus": manifest_ref,
        "cases": copied,
    }
    build_rows(run, report, source, gate0_report)
    jobs = schedule(cases)
    results, attempts = [], []
    capture = run / "attempts.jsonl"
    incremental_disk = initial_disk + disk_footprint(run)
    if not run.is_relative_to(root):
        incremental_disk += disk_footprint(binaries)
    with capture.open("xb") as stream:
        for index, job in enumerate(jobs):
            row = run_trial(run, index, job, report)
            payload = canonical(row) + b"\n"
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            attempts.append(row)
            result = inspect_attempt(run, row, job, index)
            results.append(result)
            incremental_disk += len(payload) + sum(item["bytes"] for item in (row["stdout"], row["stderr"], *row["incidents"]))
            require(incremental_disk < DISK_LIMIT_BYTES, "Pilot stopped at its evidence storage limit")
            if index % 4 == 3 or result["status"] != "pass":
                print(f"{index + 1}/{len(jobs)} {job[0]['id']} {job[1]}ms {job[2]} {result['status']}"
                      + (f" - {result['reason']}" if "reason" in result else ""), file=sys.stderr, flush=True)

    require(source_snapshot(root) == source, "Enrolled source changed during the paired pilot")
    report["qnn_runtime"]["after"] = runtime_fingerprints(args.qnn_runtime)
    require(report["qnn_runtime"]["after"] == qnn, "Gate 1 runtime changed during capture")
    summary = paired_summary(results)
    disk_bytes = disk_footprint(root)
    if not run.is_relative_to(root):
        disk_bytes += disk_footprint(run) + disk_footprint(binaries)
    report |= {"attempts": attempts, "attempts_capture": reference(capture, run), "results": results,
               "summary": summary, "disk_bytes": disk_bytes, "disk_limit_bytes": DISK_LIMIT_BYTES,
               "status": pilot_status(summary, disk_bytes)}
    report_path = run / "gate1.json"
    with report_path.open("xb") as stream:
        stream.write(canonical(report) + b"\n")
    validate_gate1(report_path, source, gate0_report)
    return report_path, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=SOURCE_ROOT)
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--bin", type=Path, help="Optional explicit shared bin under the common run directory")
    parser.add_argument("--kernel", type=Path)
    parser.add_argument("--gate0-report", type=Path, required=True)
    parser.add_argument("--qnn-runtime", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    try:
        path, report = run_pilot(parser.parse_args())
        print(canonical({"report": str(path), "status": report["status"], "disk_bytes": report["disk_bytes"],
                         "passed_runs": report["summary"]["passed_runs"], "run_count": report["summary"]["run_count"],
                         "cpu_only_cost_wins": len(report["summary"]["cpu_only_cost_wins"]),
                         "cpu_only_ttff_wins": len(report["summary"]["cpu_only_ttff_wins"])}).decode("ascii"))
        return 0 if report["status"] == "pass" else 1
    except (OSError, ValueError, SyntaxError) as error:
        print(f"Gate 1 capture: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
