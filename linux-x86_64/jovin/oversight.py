"""Source, build, AST and Mission-Lab receipts for the Linux qualification."""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

from .evidence import sha256_file, canonical_json

ROOT = Path(__file__).resolve().parents[1]
MISSION = ROOT / ".deps/mission-lab"
PACKAGE = MISSION / "research/mission_lab_v0_1"
SOURCE_DIRS = ("src", "include", "jovin", "tools", "kernels", "fixtures", "oversight")


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("wb") as stream:
        stream.write(json.dumps(value, sort_keys=True, indent=2, allow_nan=False).encode() + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def tracked():
    files = [ROOT / f for f in ("Makefile.linux", "control_graph.json")]
    for d in SOURCE_DIRS:
        files.extend(p for p in (ROOT / d).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    files.extend(p for p in (ROOT / "build").iterdir() if p.is_file() and (not p.suffix or p.suffix == ".o"))
    files.extend(PACKAGE.glob("*.py"))
    files.extend([MISSION / "research/__init__.py", PACKAGE / "fixtures/resources.json",
                  ROOT / ".deps/JoVin/src/jovin/checker_purity.py"])
    return {str(p.relative_to(ROOT)): sha256_file(p) for p in sorted(files)}


def inventory(out, build_log=None):
    blobs = json.loads((ROOT/"oversight/upstream-blobs.json").read_text())
    for name, expected in blobs.items():
        b = (ROOT/name).read_bytes()
        git_blob = b"blob " + str(len(b)).encode() + b"\0" + b
        if hashlib.sha1(git_blob).hexdigest() != expected:
            raise ValueError(f"Pinned upstream file changed: {name}")
    paths = tracked()
    flags = build_log or subprocess.check_output(["make", "-Bn", "-f", "Makefile.linux", "all"], cwd=ROOT, text=True)
    clang = shutil.which("clang-18") or str(ROOT / ".deps/ubuntu/usr/bin/clang-18")
    compiler = subprocess.check_output([clang, "--version"], text=True).splitlines()[0]
    spec = importlib.util.spec_from_file_location("upstream_purity", ROOT / ".deps/JoVin/src/jovin/checker_purity.py")
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    checks = {label: checker.check_source(src)["accepted"] for label, src in {
        "positive": "def f(xs: list[int]) -> list[int]:\n    return [x+1 for x in xs]",
        "mutation": "def f(xs: list[int]) -> list[int]:\n    xs.clear()\n    return xs"}.items()}
    if checks != {"positive": True, "mutation": False}:
        raise ValueError("JoVin checker controls failed")
    trees = {}
    for name in paths:
        if name.startswith(".deps/"):
            continue
        suffix = Path(name).suffix
        if suffix == ".py":
            src = (ROOT / name).read_text()
            tree = ast.parse(src)
            entry = {"sha256": hashlib.sha256(ast.dump(tree).encode()).hexdigest()}
            eligible = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "f"
                        and [arg.arg for arg in node.args.args] == ["xs"]]
            entry["jovin_closed_subset"] = [checker.check_source(ast.get_source_segment(src, node)) for node in eligible]
            trees[name] = entry
        elif suffix in {".c", ".cl", ".h"}:
            if suffix == ".cl":
                variants = [["-x", "cl", "-cl-std=CL1.2"]]
            else:
                flags_c = ["-x","c","-std=c11","-Iinclude","-I.deps/ubuntu/usr/include","-ffp-contract=off"]
                if "avx2_ir" in name: flags_c.append("-mavx2")
                if "fp16_schur" in name: flags_c.append("-mf16c")
                variants = [flags_c + ["-DHX1P_GATE3="+str(v)] for v in (0,1)] if name == "src/hx1p_gate1.c" else [flags_c]
            for args in variants:
                proc = subprocess.run([clang, *args, "-Xclang","-ast-dump","-fsyntax-only",name],
                                      cwd=ROOT, capture_output=True, check=True)
                # Clang's text dump embeds process pointers in node identities.
                stable = re.sub(rb"\b0x[0-9a-fA-F]+\b", b"PTR", proc.stdout)
                key = name if len(variants)==1 else name + "/" + args[-1]
                trees[key] = {"sha256": hashlib.sha256(stable).hexdigest(), "flags": args}
    host = {"kernel": platform.release(), "machine":platform.machine(),
            "cpu":next(v.split(":",1)[1].strip() for v in Path("/proc/cpuinfo").read_text().splitlines() if v.startswith("model name")),
            "affinity":sorted(os.sched_getaffinity(0)),
            "nvidia":subprocess.run(["nvidia-smi","--query-gpu=name,pci.bus_id,uuid,driver_version,memory.total","--format=csv"],text=True,capture_output=True).stdout.strip(),
            "pci":subprocess.check_output(["lspci","-nnk","-s","01:00.0"],text=True)}
    for name, data in {"inputs": paths, "ast": {"compiler":compiler, "files":trees,"jovin_controls":checks},
                       "build": {"commands":flags.splitlines(),"gcc":subprocess.check_output(["gcc","--version"],text=True).splitlines()[0]},
                       "hardware":host}.items():
        save(out / (name+".json"), data)


def mission(out, key, run_id, replay=False):
    pkg_out = PACKAGE / "evidence" / run_id
    env = dict(os.environ, MISSION_LAB_SEAL_KEY_FILE=str(key))
    def invoke(*args):
        p = subprocess.run([sys.executable,"-B","-m","research.mission_lab_v0_1",*map(str,args)],
                           cwd=MISSION, env=env, text=True, capture_output=True)
        if p.returncode:
            raise ValueError("Mission-Lab " + args[0] + ": " + (p.stderr or p.stdout).strip())
        return json.loads(p.stdout)
    if replay:
        report = invoke("replay","--run",pkg_out/"run")
        if not report["integrity_verified"] or report["signature_status"] != "verified":
            raise ValueError("Mission-Lab replay failed")
        return report
    stage = MISSION / "inputs" / run_id
    stage.mkdir(parents=True)
    inputs = []
    for name in ("inputs","ast","build","hardware","identity"):
        path = stage / (name+".json")
        shutil.copyfile(out / path.name,path)
        inputs.append({"id":name,"path":str(path),"size_bytes":path.stat().st_size,"sha256":sha256_file(path)})
    spec = {"schema_version":1,"mission_id":run_id,"requirements":[{"id":"identity","text":"Verify study inputs",
            "acceptance_criteria":["Every independent digest agrees"],"evidence_refs":[]}],"inputs":inputs,"unresolved":[]}
    save(stage/"mission.json",spec)
    pkg_out.mkdir(parents=True)
    records = [invoke("validate","--mission",stage/"mission.json"),
               invoke("plan","--mission",stage/"mission.json","--resources",PACKAGE/"fixtures/resources.json","--out",pkg_out/"plan"),
               invoke("run","--plan",pkg_out/"plan"/"plan.json","--out",pkg_out/"run"),
               invoke("replay","--run",pkg_out/"run")]
    save(out/"mission.json",{"stages":["validate","plan","run","replay"],"receipts":records})
