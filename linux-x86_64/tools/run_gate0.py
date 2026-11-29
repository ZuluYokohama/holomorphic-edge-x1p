#!/usr/bin/env python3
"""Gate 0 runner for Holomorphic Edge Linux x86_64."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jovin.qualification import guarded
from jovin.evidence import sha256_file, utc_now


def run_json(cmd: list[str]) -> tuple[int, dict]:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    data = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {}
    return proc.returncode, data


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Gate 0 native Linux x86_64 verification.")
    ap.add_argument("--out", type=Path, default=ROOT / "mission_lab/latest/gate0")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    b = ROOT / "build"
    rc_wcnf, wcnf = run_json([str(b / "hhx_wcnf_verify"), "--selftest-gate0"])
    rc_cpu, cpu = run_json([str(b / "hx1p_cpu_selftest")])
    rc_hw, hw = run_json([str(b / "hx1p_probe_linux")])

    rc_num, num = (run_json([str(b/"hx1p_numeric_selftest")]) if hw.get("avx2_f16c")
                   else (1, {"ok":False, "reason":"required CPU features unavailable"}))

    # Separate-process witness roundtrip on fixtures/gate0-wide.wcnf
    wide_fixture = ROOT / "fixtures/gate0-wide.wcnf"
    witness_path = args.out / "wide.witness"
    solve_proc = subprocess.run([b/"hx1p_cpu",wide_fixture],capture_output=True,text=True)
    witness_path.write_text(solve_proc.stdout)
    verify_proc = subprocess.run([b/"hhx_wcnf_verify",wide_fixture,witness_path],capture_output=True,text=True)
    (args.out/"wide.verify").write_text(verify_proc.stdout)
    roundtrip_ok = solve_proc.returncode == 30 and verify_proc.returncode == 0 and "soft_cost=18446744073709551622" in verify_proc.stdout.split()
    # Disassembly check for genuine AVX2 FP64 instructions
    obj = subprocess.run(["objdump", "-d", str(b / "hx1p_x86_avx2_ir.o")], capture_output=True, text=True)
    avx2_emit = ("ymm" in obj.stdout and "vmulpd" in obj.stdout and "vaddpd" in obj.stdout)

    schur = subprocess.check_output(["objdump","-d",b/"hx1p_gate1_fp16_schur.o"],text=True)
    f16c_emit = "vcvtps2ph" in schur and "vcvtph2ps" in schur
    checks = {
        "wcnf": rc_wcnf == 0 and bool(wcnf.get("passed")) and wcnf.get("rejections", 0) == 29,
        "cpu": rc_cpu == 0 and bool(cpu.get("passed")) and cpu.get("optima") == 5,
        "numeric": rc_num == 0 and bool(num.get("ok")) and avx2_emit and f16c_emit,
        "hardware": rc_hw == 0 and bool(hw.get("passed")),
        "witness_roundtrip": roundtrip_ok,
    }
    passed = all(checks.values())
    report = {
        "schema": "hhx-edge-linux.gate0.v1",
        "timestamp_utc": utc_now(),
        "passed": passed,
        "checks": checks,
        "avx2_disasm_verified": avx2_emit, "f16c_disasm_verified": f16c_emit,
        "binaries": {
            name: {"sha256": sha256_file(b / name), "bytes": (b / name).stat().st_size}
            for name in ("hhx_wcnf_verify", "hx1p_cpu", "hx1p_cpu_selftest",
                         "hx1p_numeric_selftest", "hx1p_probe_linux")
        },
        "raw": {"wcnf": wcnf, "cpu": cpu, "numeric": num, "hardware": hw},
    }
    (args.out / "gate0.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"gate": 0, "passed": passed, "checks": checks}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(guarded(0, main))
