"""Gate 5 fit filter. Streams every instance out of an MSE24 archive, loads it with the
project's own WCNF loader under the 64 MiB arena, keeps fitting instances, logs all exclusions."""
import json, lzma, subprocess, sys, zipfile, os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

archive, out_dir, report = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
PROBE = r"C:\Users\Deving-1\hx5\probe\fitprobe.exe"
TEXT_CAP = 2 << 30  # 2 GiB of WCNF text: recorded as excluded rather than spilled to disk
out_dir.mkdir(parents=True, exist_ok=True)

def family(name):
    stem = name.removesuffix(".wcnf.xz")
    return stem.split("_")[0] if "_" in stem else stem.rsplit("-preflib", 1)[0] if "preflib" in stem else stem

def one(info):
    name = info.filename
    if not name.endswith(".wcnf.xz"):
        return None
    dest = out_dir / name.removesuffix(".xz")
    row = {"instance": name, "family": family(name), "xz_bytes": info.file_size}
    with zipfile.ZipFile(archive) as z, z.open(info) as raw, lzma.open(raw) as src, open(dest, "wb") as dst:
        n = 0
        while chunk := src.read(1 << 22):
            n += len(chunk)
            if n > TEXT_CAP:
                break
            dst.write(chunk)
    row["text_bytes"] = n
    if n > TEXT_CAP:
        dest.unlink(); row.update(result="text_over_2GiB"); return row
    p = subprocess.run([PROBE, str(dest)], capture_output=True, text=True, timeout=600)
    try:
        row.update(json.loads(p.stdout))
    except ValueError:
        row.update(result=f"probe_exit_{p.returncode}")
    if row["result"] != "fits":
        dest.unlink()
    return row

with zipfile.ZipFile(archive) as z:
    infos = sorted(z.infolist(), key=lambda i: i.filename)
with ThreadPoolExecutor(4) as pool:
    rows = [r for r in pool.map(one, infos) if r]
rows.sort(key=lambda r: r["instance"])
report.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
fit = sum(r["result"] == "fits" for r in rows)
print(f"{fit}/{len(rows)} fit")
