"""Build Gate 0 using native MSVC and bind its PE files to the enrolled source."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jovin.evidence import canonical, disk_footprint, file_digest, source_snapshot

EXES = (
    "hhx_wcnf_verify.exe", "hx1p_cpu.exe", "hx1p_cpu_selftest.exe",
    "hx1p_numeric_selftest.exe", "hx1p_probe_woa.exe",
)
SDK_FILES = ("QnnHtp.dll", "QnnSystem.dll", "QnnHtpV73Stub.dll", "libQnnHtpV73Skel.so", "libqnnhtpv73.cat")
CAP = 4_000_000_000


def pe_machine(path: Path) -> int:
    with path.open("rb") as file:
        header = file.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ValueError(f"Invalid PE header in {path}")
        file.seek(struct.unpack_from("<I", header, 60)[0])
        signature = file.read(6)
        if len(signature) != 6 or signature[:4] != b"PE\0\0":
            raise ValueError(f"Invalid PE signature in {path}")
        return struct.unpack_from("<H", signature, 4)[0]


def identity(path: Path) -> dict:
    return {"bytes": path.stat().st_size, "sha256": file_digest(path)}


def native_identity(path: Path) -> dict:
    if pe_machine(path) != 0xAA64:
        raise ValueError(f"Expected a native ARM64 PE: {path}")
    return {"path": str(path), "machine": "0xAA64", **identity(path)}


def vcvars_script() -> Path:
    where = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    # The native ARM64 vcvars path is available explicitly on this host. Inspect the
    # installation directory when provisioning another supported ARM64 build host.
    native = where.parents[1] / "2022/BuildTools/VC/Auxiliary/Build/vcvarsarm64.bat"
    if native.is_file():
        return native
    raise ValueError("Set --vcvars to your installed ARM64 vcvarsarm64.bat")


def compiler_environment(vcvars: Path) -> dict[str, str]:
    if vcvars.name.casefold() != "vcvarsarm64.bat" or re.search(r'[%!&|^<>"\r\n]', str(vcvars)):
        raise ValueError("Expected a plain absolute path to vcvarsarm64.bat")
    if not vcvars.is_file():
        raise ValueError(f"Missing compiler environment: {vcvars}")
    cmd = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
    native_identity(cmd)
    command_line = f'"{cmd}" /d /c call "{vcvars}" >nul && set'
    captured = subprocess.run(command_line, executable=str(cmd), capture_output=True, check=True, timeout=30)
    env = dict(line.split("=", 1) for line in captured.stdout.decode("mbcs").splitlines()
               if "=" in line and not line.startswith("="))
    env = {key.upper(): value for key, value in env.items()}
    if env.get("VSCMD_ARG_HOST_ARCH") != "arm64" or env.get("VSCMD_ARG_TGT_ARCH") != "arm64":
        raise ValueError("The selected compiler environment is not native ARM64")
    for key in ("CL", "_CL_", "LINK", "_LINK_", "MAKEFLAGS"):
        env.pop(key, None)
    return env


def build(vcvars: Path, qnn: Path | None, gate1: bool = False) -> dict:
    if disk_footprint(ROOT) >= CAP - 64 * 1024 * 1024:
        raise ValueError("Insufficient project disk budget for a native build")
    source = source_snapshot(ROOT)
    build_dir = ROOT / "build"
    build_dir.mkdir(exist_ok=True)
    sdk = build_dir / "deps/qairt"
    subprocess.run([sys.executable, "-B", str(ROOT / "tools/fetch_qnn_headers.py"), "--out", str(sdk)],
                   cwd=ROOT, check=True, timeout=180)
    env = compiler_environment(vcvars)
    binaries = {}
    for name in ("cl.exe", "link.exe", "nmake.exe", "dumpbin.exe"):
        path = shutil.which(name, path=env["PATH"])
        if not path:
            raise ValueError(f"Toolchain missing {name}")
        binaries[name] = native_identity(Path(path))
    cmd = [binaries["nmake.exe"]["path"], "/A", "/NOLOGO", "/f", "Makefile.woa", "gate1" if gate1 else "all"]
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, check=False, timeout=180)
    build_log = build_dir / "native-build.log"
    build_log.write_bytes(result.stdout + result.stderr)
    sys.stdout.buffer.write(build_log.read_bytes())
    if result.returncode:
        raise ValueError(f"ARM64 compilation exited {result.returncode}")
    disassembly_cmd = [binaries["dumpbin.exe"]["path"], "/nologo", "/disasm", "build/hx1p_oryon_neon_ir.obj"]
    local_assembly = subprocess.run(disassembly_cmd, cwd=ROOT, env=env, capture_output=True, check=True, timeout=30)
    disassembly = build_dir / "neon-disassembly.txt"
    disassembly.write_bytes(local_assembly.stdout)
    instructions = {opcode for opcode in ("fmul", "fadd", "fsub")
                    if re.search(rb"\b" + opcode.encode("ascii") + rb"\s+v\d+\.2d", local_assembly.stdout, re.IGNORECASE)}
    if instructions != {"fmul", "fadd", "fsub"}:
        raise ValueError("FP64 NEON opcodes missing from the native refinement object")
    artifacts = {}
    for name in EXES:
        details = native_identity(build_dir / name)
        artifacts[name] = {field: details[field] for field in ("bytes", "sha256")}
    runtime = {}
    opencl = Path(os.environ["SystemRoot"]) / "System32/OpenCL.dll"
    if opencl.is_file():
        runtime[opencl.name] = native_identity(opencl)
    if qnn is not None:
        for name in SDK_FILES:
            file = qnn / name
            if file.is_file():
                runtime[name] = native_identity(file) if file.suffix == ".dll" else {"path": str(file), **identity(file)}
    if source_snapshot(ROOT) != source:
        raise ValueError("Enrolled source changed during the native build")
    manifest = {
        "schema": "hhx-edge-x1p-build.v1", "source_sha256": source["source_sha256"],
        "toolchain": binaries, "compiler_version": env.get("VCTOOLSVERSION"),
        "windows_sdk_version": env.get("WINDOWSSDKVERSION"), "command": cmd,
        "artifacts": artifacts, "runtime": runtime,
        "build_log": identity(build_log), "neon_disassembly": identity(disassembly),
        "qairt_header_manifest": identity(sdk / "headers-manifest.json"),
    }
    target = build_dir / "build_manifest.json"
    staged = target.with_suffix(".new")
    staged.write_bytes(canonical(manifest) + b"\n")
    staged.replace(target)
    if gate1:
        candidate = native_identity(build_dir / "hx1p_gate1.exe")
        gate1_manifest = {
            "schema": "hhx-edge-x1p.gate1-build.v1",
            "source_sha256": source["source_sha256"],
            "artifacts": {
                "hx1p_gate1.exe": {field: candidate[field] for field in ("bytes", "sha256")},
                "hhx_wcnf_verify.exe": artifacts["hhx_wcnf_verify.exe"],
            },
            "toolchain": binaries,
            "runtime": runtime,
            "build_log": identity(build_log),
        }
        (build_dir / "gate1_manifest.json").write_bytes(canonical(gate1_manifest) + b"\n")
    if disk_footprint(ROOT) >= CAP:
        raise ValueError("Native build exceeds the project disk budget")
    return {"manifest": str(target), "source_sha256": source["source_sha256"], "native_artifacts": len(artifacts)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vcvars", type=Path)
    parser.add_argument("--qnn-runtime", type=Path)
    parser.add_argument("--with-gate1", action="store_true")
    args = parser.parse_args()
    try:
        if sysconfig.get_platform() != "win-arm64" or sys.version_info[:2] != (3, 12):
            raise ValueError("Select native Windows ARM64 Python 3.12")
        if args.qnn_runtime is not None and not args.qnn_runtime.is_absolute():
            raise ValueError("Select an absolute QAIRT runtime directory")
        print(canonical(build(args.vcvars or vcvars_script(), args.qnn_runtime, args.with_gate1)).decode("ascii"))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Gate 0 build: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
