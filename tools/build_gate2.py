"""Build the new native Gate 2 binary without rebuilding the sealed Gate 1 tools."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

from build_gate0 import (
    ROOT,
    compiler_environment,
    identity,
    native_identity,
    vcvars_script,
)

from jovin.evidence import DISK_LIMIT_BYTES, canonical, disk_footprint, source_snapshot


def build(vcvars: Path) -> dict:
    if disk_footprint(ROOT) >= DISK_LIMIT_BYTES - 16 * 1024 * 1024:
        raise ValueError("Insufficient project disk budget for the native Gate 2 build")
    source = source_snapshot(ROOT)
    env = compiler_environment(vcvars)
    toolchain = {}
    for name in ("cl.exe", "link.exe", "nmake.exe"):
        path = shutil.which(name, path=env["PATH"])
        if path is None:
            raise ValueError(f"Toolchain missing {name}")
        toolchain[name] = native_identity(Path(path))
    command = [toolchain["nmake.exe"]["path"], "/A", "/NOLOGO", "/f", "Makefile.woa", "gate2"]
    output = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, check=False, timeout=180)
    build_dir = ROOT / "build"
    log = build_dir / "gate2-build.log"
    log.write_bytes(output.stdout + output.stderr)
    sys.stdout.buffer.write(log.read_bytes())
    if output.returncode != 0:
        raise ValueError(f"Gate 2 ARM64 compilation exited {output.returncode}")
    binary = build_dir / "hx1p_gate2.exe"
    native_identity(binary)
    opencl = Path(os.environ["SystemRoot"]) / "System32/OpenCL.dll"
    if source_snapshot(ROOT) != source:
        raise ValueError("Enrolled source changed during the native Gate 2 build")
    manifest = {
        "schema": "hhx-edge-x1p.gate2-build.v1",
        "source_sha256": source["source_sha256"],
        "artifacts": {binary.name: identity(binary)},
        "runtime": {opencl.name: native_identity(opencl)},
        "toolchain": toolchain,
        "compiler_version": env.get("VCTOOLSVERSION"),
        "windows_sdk_version": env.get("WINDOWSSDKVERSION"),
        "command": command,
        "build_log": identity(log),
    }
    target = build_dir / "gate2_manifest.json"
    temporary = target.with_suffix(".new")
    temporary.write_bytes(canonical(manifest) + b"\n")
    temporary.replace(target)
    return {"manifest": str(target), "source_sha256": source["source_sha256"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vcvars", type=Path)
    args = parser.parse_args()
    try:
        if sysconfig.get_platform() != "win-arm64" or sys.version_info[:2] != (3, 12):
            raise ValueError("Select native Windows ARM64 Python 3.12")
        print(canonical(build(args.vcvars or vcvars_script())).decode("ascii"))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Gate 2 build: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
