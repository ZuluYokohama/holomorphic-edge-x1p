"""Canonical identities and raw-record validation shared by capture and replay."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
import stat
import sys
from pathlib import Path

SOURCE_EXCLUDES = {
    ".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache",
    "build", "evidence", "runs", "results",
}
GENERATED_ROOT_FILES = {"PIPELINE_VERDICT.md", "MISSION_LAB.zip", "MISSION_LAB.seal.json"}
GATE_SCHEMA = "hhx-edge-x1p-gate0.v1"
GRAPH_SCHEMA = "hhx-edge-x1p-control.v1"
STATES = {"pass", "fail", "blocked"}
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
ARENA_LIMIT_BYTES = 64 * 1024 * 1024
DISK_LIMIT_BYTES = 4_000_000_000
CHECKS = {
    "wcnf": ("hhx_wcnf_verify.exe", ("--selftest-gate0",)),
    "cpu": ("hx1p_cpu_selftest.exe", ()),
    "numeric": ("hx1p_numeric_selftest.exe", ()),
    "hardware": ("hx1p_probe_woa.exe", ()),
}
WITNESS_PROCESS = {
    "witness_solver": "hx1p_cpu.exe",
    "witness_verify": "hhx_wcnf_verify.exe",
    "witness_reject": "hhx_wcnf_verify.exe",
}
FIXTURE = "fixtures/gate0-wide.wcnf"
WIDE_COST = 18446744073709551622
BUILD_INPUTS = {
    "build_log": "native-build.log",
    "neon_disassembly": "neon-disassembly.txt",
    "qairt_header_manifest": "deps/qairt/headers-manifest.json",
}
RUNTIME_NAMES = {
    "OpenCL.dll", "QnnHtp.dll", "QnnSystem.dll", "QnnHtpV73Stub.dll",
    "libQnnHtpV73Skel.so", "libqnnhtpv73.cat",
}


class EvidenceError(ValueError):
    """A malformed or incomplete evidence package."""


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def strict_json(raw: bytes) -> object:
    def unique_pairs(pairs: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise EvidenceError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def bad_number(value: str) -> None:
        raise EvidenceError(f"Non-finite JSON value: {value}")

    return json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=bad_number)


def linked(path: Path) -> bool:
    metadata = path.lstat()
    return path.is_symlink() or bool(
        getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def regular_file(path: Path) -> Path:
    if any(component.exists() and linked(component) for component in (path, *path.parents)):
        raise EvidenceError(f"Linked evidence or source path: {path}")
    if not path.is_file():
        raise EvidenceError(f"Missing regular file: {path}")
    return path.resolve(strict=True)


def raise_walk_error(error: OSError) -> None:
    raise error


def source_snapshot(root: Path) -> dict:
    root = root.absolute()
    graph_file = regular_file(root / "control_graph.json")
    graph_bytes = graph_file.read_bytes()
    graph = strict_json(graph_bytes)
    if not isinstance(graph, dict) or graph.get("schema") != GRAPH_SCHEMA:
        raise EvidenceError("Unsupported control graph schema")
    gates = graph.get("gates")
    if not isinstance(gates, list) or len(gates) != 5:
        raise EvidenceError("Control graph must define five ordered gates")
    for gate_id, gate in enumerate(gates):
        expected = [] if gate_id == 0 else [gate_id - 1]
        dependencies = gate.get("depends_on") if isinstance(gate, dict) else None
        if (not isinstance(gate, dict) or type(gate.get("id")) is not int
                or gate["id"] != gate_id or not isinstance(dependencies, list)
                or any(type(item) is not int for item in dependencies) or dependencies != expected):
            raise EvidenceError(f"Gate {gate_id} has unexpected identity or predecessors")

    files = []
    ast_rows = []
    for base, directories, paths in os.walk(root, onerror=raise_walk_error):
        base_path = Path(base)
        directories[:] = sorted(name for name in directories if name not in SOURCE_EXCLUDES)
        for name in directories:
            if linked(base_path / name):
                raise EvidenceError(f"Linked source directory: {base_path / name}")
        for name in sorted(paths):
            if base_path == root and name in GENERATED_ROOT_FILES:
                continue
            path = regular_file(base_path / name)
            relative = path.relative_to(root).as_posix()
            raw = path.read_bytes()
            if path == graph_file and raw != graph_bytes:
                raise EvidenceError("Control graph changed during source capture")
            files.append({"path": relative, "bytes": len(raw), "sha256": digest(raw)})
            if path.suffix == ".py":
                syntax = ast.parse(raw, filename=relative)
                normalized = ast.dump(syntax, annotate_fields=True, include_attributes=False)
                ast_rows.append({"path": relative, "sha256": digest(normalized.encode("utf-8"))})
    files.sort(key=lambda item: item["path"])
    ast_rows.sort(key=lambda item: item["path"])
    return {
        "files": files,
        "source_sha256": digest(canonical(files)),
        "python_ast": ast_rows,
        "ast_sha256": digest(canonical(ast_rows)),
        "ast_parser": f"{sys.implementation.name}-{sys.version_info.major}.{sys.version_info.minor}",
        "control_graph_sha256": digest(canonical(graph)),
    }


def pe_machine(path: Path) -> int:
    with regular_file(path).open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            return 0
        stream.seek(int.from_bytes(header[60:64], "little"))
        signature = stream.read(6)
    return int.from_bytes(signature[4:6], "little") if signature[:4] == b"PE\x00\x00" else 0


def _bounded_residual(value: object, limit: float) -> bool:
    return type(value) in (float, int) and math.isfinite(value) and 0 <= value <= limit


def _bounded_memory(value: object) -> bool:
    return type(value) is int and 0 < value <= ARENA_LIMIT_BYTES


def _positive_int(value: object) -> bool:
    return type(value) is int and value > 0


def hardware_observations_pass(value: dict) -> bool:
    adreno = value.get("adreno")
    hexagon = value.get("hexagon_htp")
    return (
        value.get("native_arm64") is True and value.get("process_machine") == 0
        and value.get("native_machine") == 0xAA64 and value.get("process_peak_measured") is True
        and _positive_int(value.get("process_peak_working_set_bytes"))
        and isinstance(adreno, dict) and adreno.get("stage") == "passed"
        and adreno.get("win32_status") == 0 and adreno.get("opencl_status") == 0
        and isinstance(adreno.get("device_name"), str) and "Adreno(TM) X1-45" in adreno["device_name"]
        and adreno.get("device_vendor") == "QUALCOMM" and bool(adreno.get("driver_version"))
        and adreno.get("host_unified_memory") is True and adreno.get("buffer_flags") == 17
        and adreno.get("write_map_flags") == 2 and adreno.get("read_map_flags") == 1
        and adreno.get("host_slices_written") == adreno.get("host_slices_verified") == 2
        and adreno.get("words_verified") == 256 and adreno.get("kernel_executed") is True
        and adreno.get("guards_intact") is True
        and isinstance(hexagon, dict) and hexagon.get("stage") == "passed"
        and hexagon.get("win32_status") == 0 and hexagon.get("qnn_status") == 0
        and _positive_int(hexagon.get("provider_count")) and _positive_int(hexagon.get("device_count"))
        and hexagon.get("backend_id") == 6 and hexagon.get("arch") == 73
        and _positive_int(hexagon.get("vtcm_mb"))
        and all(hexagon.get(key) is True for key in ("backend_created", "device_created", "context_created"))
    )


def policy_status(name: str, exit_code: int | None, stdout: bytes, unavailable: bool,
                  stderr: bytes = b"") -> str:
    if unavailable:
        if exit_code is not None or stdout:
            raise EvidenceError("An unavailable command cannot carry process output")
        return "blocked"
    if type(exit_code) is not int:
        raise EvidenceError("Executed check lacks an exit status")
    if name == "witness_solver":
        lines = stdout.splitlines()
        accepted = (exit_code == 30 and len(lines) == 3 and lines[0] == f"o {WIDE_COST}".encode("ascii")
                    and lines[1] == b"s OPTIMUM FOUND" and re.fullmatch(rb"v [01]+", lines[2]) is not None)
        return "pass" if accepted else "fail"
    if name == "witness_verify":
        match = re.fullmatch(rb"\[VERIFY PASS\] hard_violations=0 soft_cost=([0-9]+) "
                             rb"arena_high_water_bytes=([0-9]+)\r?\n", stdout)
        accepted = (exit_code == 0 and match is not None and int(match[1]) == WIDE_COST
                    and _bounded_memory(int(match[2])))
        return "pass" if accepted else "fail"
    if name == "witness_reject":
        accepted = (exit_code == 42 and not stdout
                    and stderr.rstrip(b"\r\n") == b"[VERIFY FAIL] invalid input, witness, cost, or resource limit")
        return "pass" if accepted else "fail"
    try:
        value = strict_json(stdout)
        if not isinstance(value, dict):
            return "fail"
    except (ValueError, UnicodeError):
        return "fail"
    if name == "wcnf":
        accepted = (value.get("passed") is True and value.get("wide_cost") == str(WIDE_COST)
                    and type(value.get("rejections")) is int and value["rejections"] >= 24
                    and value.get("dual_format") is True
                    and value.get("arena_guards") is True
                    and value.get("arena_limit_bytes") == ARENA_LIMIT_BYTES
                    and _bounded_memory(value.get("arena_high_water_bytes"))
                    and _bounded_memory(value.get("process_peak_working_set_bytes")))
    elif name == "cpu":
        accepted = (value.get("passed") is True and value.get("optima") == 5
                    and value.get("hard_unsat") is True and value.get("differential") == 128
                    and _positive_int(value.get("learned")) and _bounded_memory(value.get("arena_high_water_bytes")))
    elif name == "numeric":
        neon = value.get("neon_ir")
        fp16 = value.get("fp16_equilibration")
        jacobi = value.get("jacobi_fallback")
        chain = value.get("host_chain_determinism")
        accepted = (value.get("schema") == "hx1p.numeric_selftest.v1" and value.get("ok") is True
                    and all(isinstance(item, dict) for item in (neon, fp16, jacobi, chain))
                    and neon.get("ok") is True and _bounded_residual(neon.get("relative_residual"), 1e-12)
                    and _bounded_residual(neon.get("oracle_relative_residual"), 1e-12)
                    and fp16.get("ok") is True and fp16.get("ratio") == 1_000_000
                    and fp16.get("overflow_rejected") is True and fp16.get("moderate_ratio") == 1000
                    and fp16.get("moderate_passed") is True
                    and _bounded_residual(fp16.get("largest_packed_abs"), 65_504)
                    and _bounded_residual(fp16.get("oracle_relative_residual"), 1e-12)
                    and _bounded_residual(fp16.get("moderate_largest_packed_abs"), 65_504)
                    and _bounded_residual(fp16.get("moderate_oracle_relative_residual"), 1e-12)
                    and jacobi.get("ok") is True and jacobi.get("nonconvergence_rejected") is True
                    and _positive_int(jacobi.get("sweeps"))
                    and _bounded_residual(jacobi.get("oracle_relative_residual"), 1e-12)
                    and chain.get("ok") is True and chain.get("chains") == 229
                    and chain.get("batch_stride") == 64 and chain.get("tail") == 37
                    and chain.get("wide_cost_tiebreak") is True)
    elif name == "hardware":
        if (value.get("schema") != "hhx.gate0.hardware-probe.v1"
                or type(value.get("adreno_passed")) is not bool
                or type(value.get("hexagon_htp_passed")) is not bool
                or type(value.get("passed")) is not bool):
            return "fail"
        if not value["adreno_passed"] or not value["hexagon_htp_passed"]:
            return "fail" if value["passed"] or exit_code == 0 else "blocked"
        accepted = value["passed"] and hardware_observations_pass(value)
    else:
        raise EvidenceError(f"Unregistered check: {name}")
    return "pass" if accepted and exit_code == 0 else "fail"


def gate_status(states: list[str]) -> str:
    if "fail" in states:
        return "fail"
    return "blocked" if "blocked" in states else "pass"


def cost_mutation(witness: bytes) -> bytes:
    first, newline, remainder = witness.partition(b"\n")
    if not newline or first.rstrip(b"\r") != f"o {WIDE_COST}".encode("ascii"):
        raise EvidenceError("Cannot mutate an unexpected CPU witness")
    return f"o {WIDE_COST + 1}".encode("ascii") + (b"\r" if first.endswith(b"\r") else b"") + newline + remainder


def disk_footprint(root: Path) -> int:
    size = 0
    for base, directories, files in os.walk(root, onerror=raise_walk_error):
        base_path = Path(base)
        directories[:] = [name for name in directories if not linked(base_path / name)]
        for name in files:
            path = base_path / name
            if not linked(path) and path.is_file():
                size += path.stat().st_size
    return size


def evidence_file(base: Path, relative: object) -> Path:
    if not isinstance(relative, str) or "\\" in relative or ":" in relative:
        raise EvidenceError("Evidence paths must be portable relative paths")
    posix_parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in posix_parts):
        raise EvidenceError("Evidence path escapes its run directory")
    return regular_file(base.joinpath(*posix_parts))


def reference(path: Path, base: Path) -> dict:
    return {"path": path.relative_to(base).as_posix(), "sha256": file_digest(path), "bytes": path.stat().st_size}


def check_reference(base: Path, value: object) -> Path:
    if not isinstance(value, dict) or set(value) != {"path", "sha256", "bytes"}:
        raise EvidenceError("Invalid artifact reference")
    path = evidence_file(base, value["path"])
    if type(value["bytes"]) is not int or path.stat().st_size != value["bytes"] or file_digest(path) != value["sha256"]:
        raise EvidenceError(f"Artifact identity changed: {value['path']}")
    return path


def read_build_manifest(base: Path, manifest_ref: object, source: dict) -> dict | None:
    if manifest_ref is None:
        return None
    manifest_path = check_reference(base, manifest_ref)
    try:
        manifest = strict_json(manifest_path.read_bytes())
    except (ValueError, UnicodeError):
        return {}
    if (not isinstance(manifest, dict) or manifest.get("schema") != "hhx-edge-x1p-build.v1"
            or manifest.get("source_sha256") != source["source_sha256"]):
        return {}
    return manifest


def build_artifacts(base: Path, manifest_ref: object, source: dict) -> dict | None:
    manifest = read_build_manifest(base, manifest_ref, source)
    if manifest is None:
        return None
    artifacts = manifest.get("artifacts")
    required = {exe for exe, _ in CHECKS.values()} | set(WITNESS_PROCESS.values())
    if not isinstance(artifacts, dict) or set(artifacts) != required:
        return {}
    for item in artifacts.values():
        if (not isinstance(item, dict) or type(item.get("bytes")) is not int or item["bytes"] <= 0
                or not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64
                or any(char not in "0123456789abcdef" for char in item["sha256"])):
            return {}
    return artifacts


def build_status(base: Path, manifest_ref: object, checks: dict, source: dict, evidence: object) -> str:
    artifacts = build_artifacts(base, manifest_ref, source)
    if artifacts is None:
        return "blocked"
    if not artifacts:
        return "fail"
    manifest = read_build_manifest(base, manifest_ref, source)
    if not isinstance(evidence, dict) or set(evidence) - set(BUILD_INPUTS):
        raise EvidenceError("Unexpected build evidence collection")
    for name, value in evidence.items():
        check_reference(base, value)
        expected = manifest.get(name)
        if not isinstance(expected, dict) or any(value[key] != expected.get(key) for key in ("sha256", "bytes")):
            return "fail"
    if set(evidence) != set(BUILD_INPUTS):
        return "blocked"
    for row in checks.values():
        if row.get("executable") is None:
            continue
        artifact = artifacts[Path(row["argv"][0]).name]
        if any(artifact[key] != row["executable"][key] for key in ("sha256", "bytes")):
            return "fail"
    return "pass"


def runtime_status(observations: object, manifest: dict | None, argv: list[str]) -> str:
    if not isinstance(observations, dict) or set(observations) != {"before", "after"}:
        raise EvidenceError("Invalid runtime observation collection")
    before, after = observations["before"], observations["after"]
    if any(not isinstance(row, dict) or set(row) - RUNTIME_NAMES for row in (before, after)):
        raise EvidenceError("Invalid runtime observation set")
    if before != after:
        return "fail"
    if set(before) != RUNTIME_NAMES:
        return "blocked"
    expected = manifest.get("runtime") if manifest else None
    if not isinstance(expected, dict) or expected != before or len(argv) != 3:
        return "fail"
    qnn = before["QnnHtp.dll"]
    if not isinstance(qnn, dict) or qnn.get("path") != argv[2]:
        return "fail"
    return "pass"


def validate_process_record(base: Path, row: object, name: str, filename: str,
                            shared_bin: bool = False) -> tuple[list[str], Path]:
    if not isinstance(row, dict) or row.get("status") not in STATES or type(row.get("unavailable")) is not bool:
        raise EvidenceError(f"Invalid record for {name}")
    stdout = check_reference(base, row.get("stdout"))
    stderr = check_reference(base, row.get("stderr"))
    if any(path.stat().st_size > MAX_OUTPUT_BYTES for path in (stdout, stderr)):
        raise EvidenceError(f"Process output exceeded bounds for {name}")
    argv = row.get("argv")
    if (not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv)
            or not Path(argv[0]).is_absolute() or Path(argv[0]).name != filename):
        raise EvidenceError(f"Unexpected executed command for {name}")
    executable_ref = row.get("executable")
    if executable_ref is not None or not row["unavailable"]:
        executable = check_reference(base.parent if shared_bin else base, executable_ref)
        if shared_bin and executable.parent != base.parent / "bin":
            raise EvidenceError(f"Executable must be archived in the shared run bin: {name}")
        if executable.name != filename or pe_machine(executable) != 0xAA64:
            raise EvidenceError(f"Archived executable is not native Windows ARM64: {name}")
    state = policy_status(name, row.get("exit_code"), stdout.read_bytes(), row["unavailable"], stderr.read_bytes())
    if row["status"] != state:
        raise EvidenceError(f"Reported result does not match raw output for {name}")
    return argv, stdout


def validate_roundtrip(base: Path, value: object, source: dict, shared_bin: bool = False) -> tuple[str, dict]:
    if not isinstance(value, dict) or not isinstance(value.get("checks"), dict):
        raise EvidenceError("Missing CPU witness roundtrip")
    checks = value["checks"]
    if set(checks) != set(WITNESS_PROCESS):
        raise EvidenceError("CPU witness roundtrip does not cover all three process steps")
    commands = {name: validate_process_record(base, checks[name], name, file, shared_bin)
                for name, file in WITNESS_PROCESS.items()}
    fixture_ref = value.get("fixture")
    if fixture_ref is not None:
        check_reference(base, fixture_ref)
        original = next((row for row in source["files"] if row["path"] == FIXTURE), None)
        if original is None or any(original[field] != fixture_ref[field] for field in ("sha256", "bytes")):
            raise EvidenceError("CPU witness fixture does not match the enrolled source")
    elif not checks["witness_solver"]["unavailable"]:
        raise EvidenceError("CPU witness solver lacks its enrolled fixture")

    mutated_ref = value.get("mutated_witness")
    solver_passed = checks["witness_solver"]["status"] == "pass"
    if solver_passed:
        mutated = check_reference(base, mutated_ref)
        if mutated.read_bytes() != cost_mutation(commands["witness_solver"][1].read_bytes()):
            raise EvidenceError("Verifier negative control is not the original CPU witness plus one cost unit")
    elif mutated_ref is not None or any(not checks[name]["unavailable"] for name in ("witness_verify", "witness_reject")):
        raise EvidenceError("Verifier steps require a passing CPU witness production step")

    for name, (argv, _) in commands.items():
        if checks[name]["unavailable"]:
            continue
        original_run = Path(argv[0]).parent.parent
        if shared_bin:
            original_run /= base.name
        operands = [str(original_run / fixture_ref["path"])]
        if name != "witness_solver":
            witness = mutated_ref if name == "witness_reject" else checks["witness_solver"]["stdout"]
            operands.append(str(original_run / witness["path"]))
        if argv[1:] != operands:
            raise EvidenceError(f"CPU witness roundtrip did not use the enrolled input: {name}")
    status = gate_status([row["status"] for row in checks.values()])
    if value.get("status") != status:
        raise EvidenceError("CPU witness roundtrip result does not match the process records")
    return status, checks


def validate_gate0(report_path: Path, source: dict) -> dict:
    report = strict_json(report_path.read_bytes())
    if (not isinstance(report, dict) or report.get("schema") != GATE_SCHEMA
            or report.get("status") not in STATES or report.get("python_platform") != "win-arm64"):
        raise EvidenceError("Invalid native Gate 0 report")
    for field in ("source_sha256", "ast_sha256", "control_graph_sha256"):
        if report.get(field) != source[field]:
            raise EvidenceError(f"Gate 0 report does not match enrolled {field}")
    checks = report.get("checks")
    if not isinstance(checks, dict) or set(checks) != set(CHECKS):
        raise EvidenceError("Gate 0 report does not cover the required checks")
    states = []
    base = report_path.parent
    layout = report.get("binary_layout")
    if layout not in {None, "shared_run_bin"}:
        raise EvidenceError("Unknown binary layout")
    shared_bin = layout == "shared_run_bin"
    for name, (file_name, operands) in CHECKS.items():
        row = checks[name]
        argv, _ = validate_process_record(base, row, name, file_name, shared_bin)
        if name == "hardware" and len(argv) > 1:
            if len(argv) != 3 or argv[1] != "--qnn-htp" or not Path(argv[2]).is_absolute():
                raise EvidenceError("Invalid QNN runtime operand")
        elif tuple(argv[1:]) != operands:
            raise EvidenceError(f"Unexpected command operands for {name}")
        states.append(row["status"])
    roundtrip, witness_checks = validate_roundtrip(base, report.get("witness_roundtrip"), source, shared_bin)
    manifest_ref = report.get("build_manifest")
    build = build_status(base, manifest_ref, {**checks, **witness_checks}, source, report.get("build_evidence"))
    runtime = runtime_status(report.get("runtime_observations"), read_build_manifest(base, manifest_ref, source),
                             checks["hardware"]["argv"])
    disk_bytes = report.get("disk_bytes")
    if type(disk_bytes) is not int or disk_bytes < 0 or report.get("disk_limit_bytes") != DISK_LIMIT_BYTES:
        raise EvidenceError("Invalid disk-footprint measurement")
    if report.get("build_status") != build:
        raise EvidenceError("Reported build provenance does not match the enrolled source and executable identities")
    if report.get("runtime_status") != runtime:
        raise EvidenceError("Reported hardware runtime provenance changed")
    states.extend((build, roundtrip, runtime, "pass" if disk_bytes < DISK_LIMIT_BYTES else "fail"))
    if report["status"] != gate_status(states):
        raise EvidenceError("Gate 0 aggregate does not match recomputed result")
    return report
