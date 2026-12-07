"""Build CPU-only Gate 3 runners for the F4 ablation, with the same flags as tools/build_gate3.py plus one
ablation define. Outputs go to hx5/ablate/<variant>/; the repo's build/ is not touched."""
import hashlib, json, shutil, subprocess, sys
from pathlib import Path

REPO = Path(r"C:\Users\Deving-1\Documents\ChatGPT\NW_ENGINE_PRO 2\holomorphic_edge_x1p")
sys.path.insert(0, str(REPO / "tools"))
from build_gate0 import compiler_environment, vcvars_script  # noqa: E402

OUT = Path(r"C:\Users\Deving-1\hx5\ablate")
SOURCES = ("hx1p_gate1", "hx1p_types", "hx1p_wcnf", "hx1p_oryon_cdcl_wmaxsat",
           "hx1p_gate1_adreno", "hx1p_gate1_htp", "hx1p_oryon_neon_ir")
VARIANTS = {"base": [], "norestart": ["/DHX1P_ABLATE_NO_RESTART=1"], "noreduce": ["/DHX1P_ABLATE_NO_REDUCE=1"],
            "neither": ["/DHX1P_ABLATE_NO_RESTART=1", "/DHX1P_ABLATE_NO_REDUCE=1"]}

env = compiler_environment(vcvars_script())
cl, link = shutil.which("cl.exe", path=env["PATH"]), shutil.which("link.exe", path=env["PATH"])
hashes = {}
for name, extra in VARIANTS.items():
    d = OUT / name
    obj = d / "obj"
    obj.mkdir(parents=True, exist_ok=True)
    flags = ["/nologo", "/std:c11", "/W4", "/WX", "/O2", "/fp:strict", "/Iinclude",
             "/Ibuild/deps/qairt/include/QNN", "/DHX1P_GATE3=1", *extra]
    objs = []
    for src in SOURCES:
        o = obj / f"{src}.obj"
        r = subprocess.run([cl, *flags, "/c", f"/Fo{o}", f"src/{src}.c"], cwd=REPO, env=env, capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"{name} {src}: {r.stdout}{r.stderr}")
        objs.append(str(o))
    exe = d / "hx1p_gate3.exe"
    r = subprocess.run([link, "/NOLOGO", "/MACHINE:ARM64", "/INCREMENTAL:NO", "/Brepro", f"/OUT:{exe}", *objs, "psapi.lib"],
                       cwd=REPO, env=env, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"{name} link: {r.stdout}{r.stderr}")
    hashes[name] = {"flags": extra, "sha256": hashlib.sha256(exe.read_bytes()).hexdigest()}
    print(name, hashes[name]["sha256"][:16])
r2 = Path(r"C:\Users\Deving-1\hx5\r2bin\hx1p_gate3.exe")
hashes["r2bin_hx1p_gate3_sha256"] = hashlib.sha256(r2.read_bytes()).hexdigest()
print("r2bin", hashes["r2bin_hx1p_gate3_sha256"][:16], "base matches r2bin:", hashes["base"]["sha256"] == hashes["r2bin_hx1p_gate3_sha256"])
(OUT / "binaries.json").write_text(json.dumps(hashes, indent=1))
