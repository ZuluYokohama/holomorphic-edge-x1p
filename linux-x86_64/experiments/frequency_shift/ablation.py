"""Paired development comparison of frozen compatibility masks and physical-frequency operators."""
import ctypes as ct
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
import platform
import statistics
import tarfile
import time

from experiments.frequency_native import engine as native
from experiments.frequency_rlfap import benchmark as source
from . import engine as shift


CASES = ("Rlfap-scen-01", "Rlfap-scen-01-f08", "Rlfap-scen-02", "Rlfap-scen-03",
         "Rlfap-scen-04", "Rlfap-scen-05", "Rlfap-scen-11")
ARMS = {"table": native, "shift": shift}
BUDGET_NS = 2_000_000_000
REPEATS = 4


def pack(case):
    n = len(case["domains"])
    flat = [c for d in case["domains"] for c in d]
    offsets = [0]
    for domain in case["domains"]:
        offsets.append(offsets[-1] + len(domain))
    rules = [native.Rule(u, v, int(op == "gt"), d) for u, v, op, d in case["rules"]]
    return ((ct.c_uint32 * (n + 1))(*offsets), (ct.c_int32 * len(flat))(*flat),
            (native.Rule * len(rules))(*rules), (ct.c_int32 * n)())


def trial(module, case, oracle, buffers, path):
    plans = []
    offsets, flat, rules, result = buffers
    ffi_bytes = sum(map(ct.sizeof, buffers))
    counts = native.Metrics()
    began = time.monotonic_ns()
    deadline = began + BUDGET_NS
    if path == "kernel":
        status_code = module._library.frequency_solve(len(result), offsets, flat, len(flat), rules, len(rules),
                                                     deadline, native.DEFAULT_ARENA_BYTES - ffi_bytes,
                                                     result, ct.byref(counts))
        solver_ns = time.monotonic_ns() - began
        status = native.STATUSES[status_code]
        metrics = {key: getattr(counts, key) for key, _ in counts._fields_}
        metrics["ffi_buffer_bytes"] = ffi_bytes
        if status == "FEASIBLE":
            plans.append(list(result))
    else:
        status = module.solve(case, deadline, plans.append)
        solver_ns = time.monotonic_ns() - began
        metrics = module.last_metrics()
    plan_sha = None
    verified_ns = None
    if plans:
        if status != "FEASIBLE" or len(plans) != 1 or source.check(case, plans[0]) != oracle.verify(plans[0]):
            raise ValueError("Development proposal did not pass both independent checks")
        verified_ns = time.monotonic_ns() - began
        plan_sha = sha256(json.dumps(plans[0], separators=(",", ":")).encode()).hexdigest()
    return {"status": status, "solver_ns": solver_ns, "verified_ns": verified_ns,
            "within_budget": verified_ns is not None and verified_ns <= BUDGET_NS,
            "plan_sha256": plan_sha, **metrics}


def run():
    for module in ARMS.values():
        module.prepare()
    available = sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {available[0]})
    archive_path = source.DEFAULT_CACHE / source.ARCHIVE
    if sha256(archive_path.read_bytes()).hexdigest() != source.DIGEST:
        raise ValueError("XCSP3 source checksum mismatch")
    census = json.loads(Path(source.__file__).with_name("census.json").read_text())["cases"]
    records = []
    with tarfile.open(archive_path) as archive:
        by_name = {Path(m.name).name: m for m in archive if m.isfile()}
        for idx, name in enumerate(CASES):
            row = census[name]
            if row["split"] != "development" or row["status"] != "witnessed":
                raise ValueError("Out-of-scope development case")
            xml = lzma.decompress(archive.extractfile(by_name[name + ".xml.lzma"]).read())
            if sha256(xml).hexdigest() != row["xml_sha256"]:
                raise ValueError("XML digest mismatch")
            case = source.parse_case(xml)
            oracle = source.XmlOracle(xml)
            buffers = pack(case)
            for repeat in range(REPEATS):
                for path in ("kernel", "adapter"):
                    order = ("table", "shift") if (repeat + idx) % 2 == 0 else ("shift", "table")
                    for arm in order:
                        result = trial(ARMS[arm], case, oracle, buffers, path)
                        records.append({"case":name, "round":repeat+1, "path":path, "arm":arm, **result})
    hashes = {}
    for arm, module in ARMS.items():
        for filename in ("solver.c", "engine.py"):
            hashes[f"{arm}/{filename}"] = sha256(Path(module.__file__).with_name(filename).read_bytes()).hexdigest()
    summary = {}
    for path in ("kernel", "adapter"):
        subset = [r for r in records if r["path"] == path]
        per_case = {}
        for name in CASES:
            for arm in ARMS:
                group = [r for r in subset if r["case"] == name and r["arm"] == arm]
                per_case.setdefault(name,{})[arm] = {
                    "verified":sum(r["within_budget"] for r in group),
                    "median_solver_ns":statistics.median(r["solver_ns"] for r in group),
                    "median_verified_ns":statistics.median(r["verified_ns"] or BUDGET_NS for r in group),
                    "arena_used_bytes": max(r["arena_used_bytes"] for r in group)}
        summary[path] = per_case
    return {"cases":list(CASES), "repeats_per_case":REPEATS, "budget_ns":BUDGET_NS,
            "cpu_affinity":[available[0]], "platform":platform.platform(), "archive_sha256":source.DIGEST,
            "code_sha256":hashes, "summary":summary, "trials":records}


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
