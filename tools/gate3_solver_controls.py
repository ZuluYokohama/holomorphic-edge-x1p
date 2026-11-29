"""Replay the archived exhaustive and capacity recovery controls for Gate 3."""

from pathlib import Path
import re

from jovin.evidence import check_reference, regular_file, strict_json
from jovin.gate1 import require


SCHEMA = "hhx-edge-x1p.gate3-solver-controls.v1"


def exhaustive_optimum(case):
    variables = case["variables"]
    require(type(variables) is int and 1 <= variables <= 12, "Invalid exhaustive control dimensions")
    universe = (1 << variables) - 1
    best = None
    for values in range(universe + 1):
        negated = universe ^ values
        cost = 0
        for weight, positive, negative in case["clauses"]:
            if values & positive or negated & negative:
                continue
            if weight == 0:
                break
            cost += weight
        else:
            best = cost if best is None else min(best, cost)
    require(best is not None, "Exhaustive control has no hard-feasible assignment")
    return {"method": "exhaustive_boolean_assignments", "assignments": universe + 1, "cost": str(best)}


def retained_control(base, row):
    from jovin.gate3 import parse_case

    input_path = check_reference(base, row["input"])
    native_path = check_reference(base, row["native"])
    records = [check_reference(base, ref) for ref in row["incidents"]]
    directory = native_path.parent
    incidents = directory / "incidents"
    require(input_path.parent == directory and len(set(records)) == len(records)
            and set(records) == {item for item in incidents.iterdir() if item.is_file()},
            "Missing, duplicated, or misplaced solver control evidence")
    native = strict_json(native_path.read_bytes())
    case = parse_case(input_path, row["instance"])
    return native, case, directory


def verify_solver_controls(base: Path, coordinator: dict, build_manifest: dict):
    from jovin.gate3 import inspect_trial

    index = strict_json(regular_file(base / "solver-controls.json").read_bytes())
    production = index["binaries"]["production"]
    forced = index["binaries"]["forced_capacity"]
    require(index["schema"] == SCHEMA
            and production == {"machine": "0xAA64", **{k: coordinator[k] for k in ("sha256", "bytes")}}
            and index["toolchain"] == build_manifest["toolchain"]
            and index["native_inputs"] == build_manifest["native_inputs"]
            and forced["test_only"] is True and forced["machine"] == "0xAA64"
            and forced["sha256"] != production["sha256"] and re.fullmatch(r"[0-9a-f]{64}", forced["sha256"])
            and forced["bytes"] > 0 and forced["max_learned"] == 4
            and "/DSTUDY_MAX_LEARNED=4" in forced["compile_flags"] and "/WX" in forced["compile_flags"],
            "Solver control build identities differ")

    controls = index["cases"]
    exhaustive = [row for row in controls if row["role"] == "forced_capacity"]
    retained = [row for row in controls if row["role"] == "production"]
    require(len(controls) == len({r["id"] for r in controls}) == 11 and len(exhaustive) == 8 and len(retained) == 3,
            "Unexpected solver control coverage")
    forced_splits = 0
    for row in controls:
        native, case, directory = retained_control(base, row)
        require(row["job"]["arm"] == "A" and native["closure"]["closed"] and native["final_witness"] is not None,
                "CPU control did not prove an optimum")
        summary = inspect_trial(directory, native, case, row["job"])
        cost = summary["curve"][-1]["cost"]
        closure = summary["closure"]
        if row["role"] == "forced_capacity":
            exact = exhaustive_optimum(case)
            require(exact == row["oracle"] and exact["cost"] == cost, "Exhaustive oracle disagrees with the native closure")
            require(all(worker["learned_capacity"] == forced["max_learned"] for worker in native["cpu"]["workers"]),
                    "The forced-capacity evidence used a different table limit")
        else:
            prior = strict_json(check_reference(base, row["prior_native"]).read_bytes())
            require(prior["terminal_reason"] == "deadline" and all(prior[k] == row["job"][k] for k in row["job"])
                    and prior["cpu"]["resource_stops"] > 0 and closure["kind"] == "cpu_partition_optimum",
                    "A retained capacity-stalled control did not close through partitioning")
        if closure["kind"] == "cpu_partition_optimum":
            worker = native["cpu"]["workers"][closure["worker"]]
            require(worker["partition_splits"] > 0 and worker["partition_closed_leaves"] == worker["partition_splits"] + 1,
                    "An incomplete cover claimed an optimum")
            forced_splits += row["role"] == "forced_capacity"
    require(forced_splits > 0, "No exhaustive oracle exercised the partition path")

    diagnostic = index["htp_diagnostic"]
    failed, _, _ = retained_control(base, diagnostic["failed"])
    require(failed["passed"] is False and failed["arm"] == "D"
            and failed["htp"]["stage"] == "create_htp_bucket_graph" and failed["htp"]["qnn_status"] == 4000
            and failed["htp"]["executions"] == 0, "Invalid retained QNN failure")
    observed, case, directory = retained_control(base, diagnostic["passed"])
    result = inspect_trial(directory, observed, case, diagnostic["passed"]["job"])
    check_reference(base, diagnostic["passed"]["stderr"])
    require(result["arm"] == "D" and result["full_duration"] and result["htp_executions"] > 1
            and result["gpu_dispatches"] > 1 and result["pg_applications"] > 0,
            "Missing successful native HTP and Adreno diagnostic")
    return {"schema": SCHEMA, "exhaustive_controls": len(exhaustive), "exhaustive_partition_proofs": forced_splits,
            "production_partition_proofs": len(retained), "htp_failed_status": failed["htp"]["qnn_status"],
            "htp_retry_executions": result["htp_executions"], "htp_retry_pg_events": result["pg_applications"]}
