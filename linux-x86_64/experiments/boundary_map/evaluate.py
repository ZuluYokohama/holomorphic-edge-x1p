"""Independent matrix oracle and paired solver metrics for the frozen protocol."""
import math
import statistics
from collections import defaultdict
from pathlib import Path

import numpy as np

from jovin.qualification import read, require, verify_curve


def original_system(path, n):
    rows = []
    for line in path.read_text().splitlines():
        words = line.split()
        if words and words[0] != "c":
            assert words[-1] == "0"
            weight = None if words[0] == "h" else int(words[0])
            rows.append((weight, [int(s) for s in words[1:-1]]))
    maximum = max([1] + [w for w, _ in rows if w is not None])
    matrix = np.eye(n) * (6 - 0.25**2)
    rhs = np.zeros(n)
    for weight, literals in rows:
        strength = 1 if weight is None else 0.25 + 0.75 * weight / maximum
        scale = strength / max(1, len(literals))
        for pos, literal in enumerate(literals):
            i = abs(literal) - 1
            if i >= n:
                continue
            rhs[i] += math.copysign(scale, literal)
            matrix[i,i] += 0.25 * scale
            for other in literals[:pos]:
                j = abs(other) - 1
                if j == i or j >= n:
                    continue
                term = -math.copysign(0.02 * scale, literal * other)
                matrix[i,j] += term
                matrix[j,i] += term
    return matrix, rhs


def numeric_results(rows, cases, protocol, root):
    expected = {(c["file"], int(limit), variant, rep) for c in cases
                for limit, variants in protocol["variants"].items()
                for variant in variants for rep in range(protocol["repetitions"])}
    observed = {(r["file"], r["limit"], r["variant"], r["repeat"]) for r in rows}
    require(observed == expected and len(rows) == len(expected), "Numeric grid mismatch")
    by_file = defaultdict(list)
    for row in rows:
        by_file[row["file"],row["limit"]].append(row)
    groups = defaultdict(list)
    worst_residual = worst_forward_error = worst_partition = 0.0
    max_radius = max_gpu_disagreement = 0.0
    actual_band = [1., 1.]
    blocks = []
    for case in cases:
        full_h, full_b = original_system(root / case["path"], case["variables"])
        for limit in (0, 16):
            n = min(limit or case["variables"], case["variables"])
            h, b = full_h[:n,:n], full_b[:n]
            reference = np.linalg.solve(h,b)
            if limit == 16:
                d = np.sqrt(np.diag(h))
                eig = np.linalg.eigvalsh(h / np.outer(d,d))
                actual_band = [min(actual_band[0],float(eig[0])), max(actual_band[1],float(eig[-1]))]
            cpu = next(r for r in by_file[case["file"],limit] if r["variant"] == "cpu" and r["repeat"] == 0)
            for r in by_file[case["file"],limit]:
                v, op, x = r["variant"], r["operator"], np.array(r["solution"])
                error = float(np.linalg.norm(b - h@x, np.inf)) / (float(np.linalg.norm(b,np.inf)) or 1.)
                forward = float(np.linalg.norm(reference-x,np.inf)) / (float(np.linalg.norm(reference,np.inf)) or 1.)
                require(op["ok"] and op["variables"] == n and len(x) == n and
                        math.isfinite(error) and error < protocol["max_relative_residual"], "Original-system residual failed")
                require(forward < 2e-12, "Direct-solve disagreement")
                worst_residual, worst_forward_error = max(worst_residual,error), max(worst_forward_error,forward)
                if v != "legacy":
                    require(op["partition_error"] < 1e-14 and 0 <= op["band_radius"] < 1 and
                            op["memberships"] >= n and op["blocks"] == (1 if n <= 16 else (n+7)//8),
                            "Invalid block map")
                    worst_partition = max(worst_partition,op["partition_error"])
                    max_radius = max(max_radius,op["band_radius"])
                if v == "gpu":
                    require(op["dispatches"] == op["sweeps"] and (op["dispatches"] == 0 or op["kernel_ns"] > 0),
                            "Missing GPU execution evidence")
                    mismatch = float(np.linalg.norm(x-np.array(cpu["solution"]),np.inf))
                    max_gpu_disagreement = max(max_gpu_disagreement,mismatch)
                else:
                    require(op["dispatches"] == 0, "Unexpected dispatch")
                if v == "cpu" and not limit:
                    blocks.append(op["blocks"])
                groups[limit,v].append(r)
    med = statistics.median
    profiles = {}
    for (limit,variant), records in groups.items():
        profiles[f"{limit}/{variant}"] = {
            "runs":len(records), "total_dispatches":sum(r["operator"]["dispatches"] for r in records),
            **{f"median_{field}":med(r["operator"][field] for r in records)
               for field in ["elapsed_ns","map_ns","kernel_ns","sweeps"]},
            "context_open_ns":records[0]["context_open_ns"]}
    return {"cases":len(cases), "solves":len(rows), "profiles":profiles, "full_blocks_range":[min(blocks),max(blocks)],
            "max_original_relative_residual":worst_residual, "max_relative_forward_error":worst_forward_error,
            "max_cpu_gpu_absolute_difference":max_gpu_disagreement,"max_partition_error":worst_partition,
            "first16_eigenvalue_range":actual_band,"all_local_enclosing_band":[1-max_radius,1+max_radius],
            "pade_max_relative_error_bound":max(abs((math.sqrt(x)-1)**3/(3*x+1)) for x in (1-max_radius,1+max_radius))}


def pair_schedule(cases, protocol):
    variants = protocol["variants"]
    selected = sorted((c for c in cases if c["id"].endswith("-01")), key=lambda c:c["id"])
    require(len(selected) == len({(c["tier"],c["family"]) for c in selected}) == 12, "Unbalanced cohort")
    for rep in range(protocol["rounds"]):
        for idx, case in enumerate(selected):
            rotate = idx % len(variants)
            order = variants[rotate:] + variants[:rotate]
            for variant in (reversed(order) if rep % 2 else order):
                yield f'{case["id"]}-r{rep+1}-{variant}', case, variant, rep


def paired_results(directory, cases, protocol, root):
    groups = defaultdict(list)
    pairs = {}
    witness_count = 0
    schedule = list(pair_schedule(cases,protocol))
    require({p.name for p in directory.iterdir()} == {slot for slot,*_ in schedule}, "Paired grid mismatch")
    for slot, case, variant, rep in schedule:
        folder = directory / slot
        record = read(folder/"run.json")
        r = record["native"]
        require(record["exit_code"] == 0 and r["passed"] and r["arm"] == "D" and
                r["seed"] == case["seed"] and r["budget_ms"] == protocol["budget_ms"] and
                r["memory"]["arena_bytes"] <= 64*1024*1024, "Invalid trial identity or resource limit")
        verify_curve(r,folder/"witnesses",root/case["path"])
        curve = r["curve"]
        witness_count += len(curve)
        point = {"cost": int(curve[-1]["cost"]) if curve else math.inf,
                 "first_ms":curve[0]["ticks"]/1e6 if curve else math.inf,
                 "wall_ms":record["wall_ns"]/1e6,"cpu_updates":r["cpu_pg_updates"]}
        if variant != "f16c_fp32":
            op = r["boundary"]
            require(r["schur"]["backend"] == variant and op["ok"] and op["variables"] == case["variables"] and
                    r["phase_ready_ns"] > 0 and op["relative_residual"] < 1e-12 and
                    (op["dispatches"] > 0) == (variant == "bm-gpu"), "Invalid integrated operator")
            point["ready_ms"] = r["phase_ready_ns"]/1e6
        pairs[case["id"],rep,variant] = point
        groups[variant].append(point)
    summaries = {}
    for v, records in groups.items():
        feasible = [r for r in records if math.isfinite(r["first_ms"])]
        stats = {"runs":len(records),"feasible":len(feasible),
                 "median_ttff_ms":statistics.median(r["first_ms"] for r in feasible) if feasible else None,
                 "median_process_wall_ms":statistics.median(r["wall_ms"] for r in records),
                 "trials_with_cpu_guidance_updates":sum(r["cpu_updates"]>0 for r in records)}
        if v != "f16c_fp32":
            stats["median_phase_ready_ms"] = statistics.median(r["ready_ms"] for r in records)
            stats["phase_ready_before_first_witness"] = sum(r["ready_ms"] < r["first_ms"] for r in feasible)
            for key in ("cost","first_ms"):
                paired = [(p[key],pairs[c,rep,"f16c_fp32"][key]) for (c,rep,variant),p in pairs.items() if variant==v]
                stats[f"{key}_vs_original"] = {"wins":sum(x<y for x,y in paired),"ties":sum(x==y for x,y in paired),
                                               "losses":sum(x>y for x,y in paired)}
        summaries[v] = stats
    return {"trials":len(schedule),"verified_curve_points":witness_count,"variants":summaries}
