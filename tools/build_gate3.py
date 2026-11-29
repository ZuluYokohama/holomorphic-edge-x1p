"""Build the native Gate 3 study runner without replacing enrolled binaries."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

from build_gate0 import ROOT, compiler_environment, identity, native_identity, vcvars_script
from jovin.evidence import DISK_LIMIT_BYTES, canonical, disk_footprint, source_snapshot


SOURCES = (
    "hx1p_gate1", "hx1p_types", "hx1p_wcnf", "hx1p_oryon_cdcl_wmaxsat",
    "hx1p_gate1_adreno", "hx1p_gate1_htp", "hx1p_oryon_neon_ir",
)


def native_inputs(sdk: Path, *, adreno: bool = False) -> dict:
    tracked = [ROOT / "src" / f"{name}.c" for name in SOURCES]
    tracked.extend(sorted((ROOT / "include").glob("*.h")))
    tracked.append(ROOT / ("kernels/hx1p_gate3_adreno.cl" if adreno else "kernels/hx1p_adreno_swarm_soa.cl"))
    tracked.append(sdk / "headers-manifest.json")
    tracked.extend(sorted((sdk / "include/QNN").rglob("*.h")))
    return {path.relative_to(ROOT).as_posix(): identity(path) for path in tracked}


def build(vcvars: Path, *, adreno: bool = False) -> dict:
    if disk_footprint(ROOT) >= DISK_LIMIT_BYTES - 16 * 1024 * 1024:
        raise ValueError("Insufficient project disk budget for the native Gate 3 build")
    env = compiler_environment(vcvars)
    toolchain = {}
    for name in ("cl.exe", "link.exe"):
        path = shutil.which(name, path=env["PATH"])
        if path is None:
            raise ValueError(f"Toolchain missing {name}")
        toolchain[name] = native_identity(Path(path))

    build_dir = ROOT / "build"
    scratch = build_dir / ("gate3-adreno-native" if adreno else "gate3-native")
    scratch.mkdir(parents=True, exist_ok=True)
    sdk = build_dir / "deps/qairt"
    inputs = native_inputs(sdk, adreno=adreno)
    binary = build_dir / ("hx1p_gate3_adreno.exe" if adreno else "hx1p_gate3.exe")
    linking = scratch / binary.name
    objects = [scratch / f"{name}.obj" for name in SOURCES]
    flags = ["/nologo", "/std:c11", "/W4", "/WX", "/O2", "/fp:strict",
             "/Iinclude", "/Ibuild/deps/qairt/include/QNN", "/DHX1P_GATE3=1"]
    if adreno:
        flags.append("/DHX1P_GATE3_ADRENO=1")
    commands = [[toolchain["cl.exe"]["path"], *flags, "/c", f"/Fo{obj}", f"src/{name}.c"]
                for name, obj in zip(SOURCES, objects, strict=True)]
    commands.append([toolchain["link.exe"]["path"], "/NOLOGO", "/MACHINE:ARM64",
                     "/INCREMENTAL:NO", "/Brepro", f"/OUT:{linking}",
                     *(str(obj) for obj in objects), "psapi.lib"])

    log = build_dir / ("gate3-adreno-build.log" if adreno else "gate3-build.log")
    with log.open("wb") as stream:
        for command in commands:
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, check=False, timeout=45)
            output = result.stdout + result.stderr
            stream.write(output)
            sys.stdout.buffer.write(output)
            if result.returncode:
                raise ValueError(f"Gate 3 ARM64 command exited {result.returncode}: {command[-1]}")
    native_identity(linking)
    source = source_snapshot(ROOT)
    if native_inputs(sdk, adreno=adreno) != inputs:
        raise ValueError("Native source or SDK inputs changed during the Gate 3 build")
    linking.replace(binary)
    opencl = Path(os.environ["SystemRoot"]) / "System32/OpenCL.dll"
    manifest = {
        "schema": "hhx-edge-x1p.gate3-adreno-build.v1" if adreno else "hhx-edge-x1p.gate3-build.v1",
        "source_sha256": source["source_sha256"],
        "artifacts": {binary.name: identity(binary)},
        "runtime": {opencl.name: native_identity(opencl)},
        "toolchain": toolchain,
        "compiler_version": env.get("VCTOOLSVERSION"),
        "windows_sdk_version": env.get("WINDOWSSDKVERSION"),
        "commands": commands,
        "native_inputs": inputs,
        "build_log": identity(log),
    }
    target = build_dir / ("gate3_adreno_manifest.json" if adreno else "gate3_manifest.json")
    temporary = target.with_suffix(".new")
    temporary.write_bytes(canonical(manifest) + b"\n")
    temporary.replace(target)
    return {"manifest": str(target), "source_sha256": source["source_sha256"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vcvars", type=Path)
    parser.add_argument("--adreno", action="store_true", help="Build the supplemental segmented accelerator runner")
    args = parser.parse_args()
    try:
        if sysconfig.get_platform() != "win-arm64" or sys.version_info[:2] != (3, 12):
            raise ValueError("Select native Windows ARM64 Python 3.12")
        print(canonical(build(args.vcvars or vcvars_script(), adreno=args.adreno)).decode("ascii"))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Gate 3 build: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
