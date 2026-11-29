"""Package an independently replayed native run without its private trust material."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jovin.__main__ import authenticate, envelope, write_head
from jovin.evidence import (
    DISK_LIMIT_BYTES,
    canonical,
    check_reference,
    disk_footprint,
    file_digest,
    regular_file,
    strict_json,
)
from tools.gate3_verdict import gate3_lines

OUTPUTS = ("PIPELINE_VERDICT.md", "MISSION_LAB.zip")
SEAL = "MISSION_LAB.seal.json"


def output_seal(run: Path, replay: dict) -> dict:
    return {
        "schema": "hx1p.deliverables.v1",
        "run": run.name,
        "chain_head_sha256": replay["head_sha256"],
        "artifacts": {name: {"sha256": file_digest(regular_file(ROOT / name)),
                             "bytes": (ROOT / name).stat().st_size} for name in OUTPUTS},
    }


def write_comparisons(run: Path, report: dict) -> list[str]:
    summary = report["summary"]
    rows = summary["comparisons"]
    for name, comparisons in (
        ("gate1-comparisons.csv", rows),
        ("gate1-cpu-only-wins.csv", [row for row in rows if row["cost_winner"] == "A" or row["ttff_winner"] == "A"]),
    ):
        with (run / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(comparisons)
    prefix = run.relative_to(ROOT).as_posix()
    lag = max((row["cpu_start_lag_ns"] for row in report["results"]
               if row["status"] == "pass" and row["cpu_start_lag_ns"] is not None), default=0)
    return [
        "## Concurrent native pilot", "",
        f"Gate 1 completed {summary['passed_runs']} of {summary['run_count']} passing runs.",
        (f"CPU-only won {len(summary['cpu_only_cost_wins'])} paired cost comparisons and "
         f"{len(summary['cpu_only_ttff_wins'])} paired time-to-first-verified-feasible comparisons."),
        f"The maximum observed CPU entry latency on passing runs was {lag / 1000:.1f} µs after the QPC origin.",
        "", (f"[Raw Gate 1 report]({prefix}/gate1/gate1.json) · [Paired comparisons]({prefix}/gate1-comparisons.csv) "
             f"· [All CPU-only wins]({prefix}/gate1-cpu-only-wins.csv)"), "",
    ]


def gate2_lines(run: Path) -> list[str]:
    records = [strict_json(line)["body"] for line in (run / "jovin.jsonl").read_bytes().splitlines()]
    latest = next((body for body in reversed(records) if body.get("gate") == 2), None)
    if latest is None:
        return []
    path = check_reference(run, latest["report"])
    report = strict_json(path.read_bytes())
    summary = report["summary"]
    relative = path.relative_to(ROOT).as_posix()
    return [
        "## Adreno determinism and guard controls", "",
        (f"Gate 2 recorded {summary['passed_trials']} of {summary['trial_count']} passing live trials "
         f"and {summary['passed_pairs']} bit-exact fused/sliced pairs."),
        ("The paired evidence covers full-width election, the step 32/40/48 stagnation sequence, "
         "inactive lanes, mapped-buffer and arena guards, and reverse incumbent injection."),
        ("The same receipt chain binds the Gate 1 predecessor, the archived source revisions, "
         "and separate-process verification of credited witnesses."),
        "", f"[Raw Gate 2 report]({relative})", "",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--head", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    try:
        run = args.run.resolve(strict=True)
        if run.parent != ROOT / "mission_lab/runs":
            raise ValueError("Expected a project-owned native run")
        key = regular_file(args.key.absolute())
        head = regular_file(args.head.absolute())
        if key.is_relative_to(ROOT) or head.is_relative_to(ROOT):
            raise ValueError("Keep the key and trusted head outside the project")
        verified = subprocess.run([sys.executable, "-B", "-m", "jovin", "replay", "--root", str(ROOT),
                                   "--chain", str(run / "jovin.jsonl"), "--key", str(key), "--head", str(head)],
                                  capture_output=True, check=True, cwd=ROOT, timeout=900)
        replay = json.loads(verified.stdout)
        secret = key.read_bytes()
        if args.verify_only:
            stored = authenticate(strict_json(regular_file(ROOT / SEAL).read_bytes()), secret)
            if stored != output_seal(run, replay):
                raise ValueError("The deliverable files differ from the authenticated seal")
            print(canonical({"verified": True, **stored}).decode("ascii"))
            return 0
        report = json.loads(regular_file(run / "gate0/gate0.json").read_bytes())
        (run / "replay.json").write_bytes(canonical(replay) + b"\n")
        states = replay["gate_states"]
        labels = ["Native build and anti-stub checks", "Concurrent pilot", "Adreno dispatch determinism",
                  "Resumable study", "Tri-silicon numerical comparison"]
        rows = [f"| {i} | {label} | {states[i]} |" for i, label in enumerate(labels)]
        checks = [f"| `{name}` | {row['status']} |" for name, row in report["checks"].items()]
        if "witness_roundtrip" in report and "witness_roundtrip" not in report["checks"]:
            checks.append(f"| `witness_roundtrip` | {report['witness_roundtrip']['status']} |")
        report_rel = (run / "gate0/gate0.json").relative_to(ROOT).as_posix()
        replay_rel = (run / "replay.json").relative_to(ROOT).as_posix()
        pilot_report = run / "gate1/gate1.json"
        pilot = write_comparisons(run, strict_json(pilot_report.read_bytes())) if pilot_report.is_file() else []
        gate2 = gate2_lines(run)
        gate3 = gate3_lines(ROOT, run, secret) if states[3] == "pass" else []
        verdict = "\n".join([
            "# Holomorphic Edge X1P pipeline verdict", "", f"Gate 0 **{states[0]}** on native Windows ARM64.",
            "", "| Gate | Scope | State |", "| --- | --- | --- |", *rows, "",
            "| Gate 0 check | State |", "| --- | --- |", *checks, "",
            ("The Adreno control exercises two host-mapped slices with a device write and host readback. "
             "The Hexagon control establishes v73 backend, device, and context initialization. "
             "The Gate 0 equilibration and 229-chain comparisons are software controls."), "",
            f"[Raw report]({report_rel}) · [Authenticated replay]({replay_rel})", "",
            *pilot,
            *gate2,
            *gate3,
            "The archive excludes the HMAC key and independently retained chain head.", "",
        ])
        files = [regular_file(file) for file in sorted(run.rglob("*")) if file.is_file()]
        executable_paths = [file for file in files if file.suffix.lower() == ".exe"]
        if (any(file.parent != run / "bin" for file in executable_paths)
                or len(executable_paths) != len({file.name for file in executable_paths})):
            raise ValueError("Each executable must be staged once in the shared run bin")
        reserve = sum(file.stat().st_size + 1024 for file in files) + len(verdict) + 65536
        if disk_footprint(ROOT) + reserve >= DISK_LIMIT_BYTES:
            raise ValueError("The evidence archive would exceed the workspace disk cap")
        archive = ROOT / "MISSION_LAB.zip"
        temporary = run / "MISSION_LAB.new"
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
            zipped.writestr("PIPELINE_VERDICT.md", verdict)
            for file in files:
                zipped.write(file, file.relative_to(ROOT).as_posix())
        with zipfile.ZipFile(temporary) as zipped:
            if zipped.testzip() is not None:
                raise ValueError("The evidence archive did not pass its CRC check")
        temporary.replace(archive)
        (ROOT / "PIPELINE_VERDICT.md").write_text(verdict, encoding="utf-8", newline="\n")
        seal = output_seal(run, replay)
        write_head(ROOT / SEAL, canonical(envelope(seal, secret)) + b"\n", replace=True)
        print(canonical({"archive": str(archive), "seal": str(ROOT / SEAL), "gate_states": states,
                         "disk_bytes": disk_footprint(ROOT)}).decode("ascii"))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        print(f"Native evidence packaging: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
