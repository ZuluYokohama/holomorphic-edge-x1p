"""Replay the superseded Gate 3 campaign without access to its private head files."""

from pathlib import Path

from jovin.__main__ import (
    RECEIPT_SCHEMA,
    authenticate,
    envelope,
    head_body,
    passing_gate,
    revision_path,
    verify_publication_seal,
    verify_revision,
)
from jovin.evidence import (
    canonical,
    check_reference,
    digest,
    file_digest,
    linked,
    pe_machine,
    reference,
    regular_file,
    strict_json,
)
from jovin.gate1 import require
from tools.gate3_ledger import scan_events


SCHEMA = "hhx-edge-x1p.gate3-campaign-history.v1"
SOURCE_KEYS = ("source_sha256", "ast_sha256", "control_graph_sha256")


def _signed_chain(run, key):
    entries, previous = [], None
    for sequence, line in enumerate(regular_file(run / "jovin.jsonl").read_bytes().splitlines(keepends=True)):
        entry = strict_json(line)
        body = authenticate(entry, key)
        require(line == canonical(entry) + b"\n" and body["schema"] == RECEIPT_SCHEMA
                and body["sequence"] == sequence and body["previous_sha256"] == previous,
                "Historical JoVin chain sequence changed")
        entries.append(entry)
        previous = digest(canonical(entry))
    return entries


def _private_head_ref(filename, body, key):
    raw = canonical(envelope(body, key)) + b"\n"
    return {"path": filename, "bytes": len(raw), "sha256": digest(raw)}


def _trial_files(archive):
    trials = archive / "trials"
    require(trials.is_dir() and not linked(trials), "Missing or linked historical trials")
    inventory = sorted(trials.rglob("*"))
    require(all(not linked(path) and (path.is_file() or path.is_dir()) for path in inventory),
            "Linked or irregular historical trial evidence")
    return {path.relative_to(archive).as_posix(): reference(regular_file(path), archive)
            for path in inventory if path.is_file()}


def _verify_trials(archive, history, plan, events):
    require(len(events) == 19, "The first campaign must retain exactly 19 signed events")
    inventory = _trial_files(archive)
    require(len(history["trial_files"]) == len(inventory)
            and {ref["path"]: ref for ref in history["trial_files"]} == inventory,
            "The historical trial files differ from their signed inventory")
    pending = events[-1]
    prior_captures = []
    for slot in range(1, 11):
        started = events[(slot - 1) * 2]
        job = plan["jobs"][slot - 1]
        directory = f"trials/{slot:03d}-01"
        require(started["kind"] == "started" and started["slot"] == slot and started["attempt"] == 1
                and started["job"] == job and started["execution_request"] == 0x80000001,
                "An archived trial used another frozen schedule or sleep policy")
        if slot == 10:
            break
        committed = events[slot * 2 - 1]
        bound_capture = committed["capture"]
        require(committed["kind"] == "committed" and committed["slot"] == slot and committed["attempt"] == 1
                and bound_capture == inventory.get(f"{directory}/capture.json"),
                "An archived terminal event differs from the original capture")
        capture = strict_json(check_reference(archive, bound_capture).read_bytes())
        raw_files = {path: ref for path, ref in inventory.items()
                     if path.startswith(directory + "/") and path != bound_capture["path"]}
        native_path = check_reference(archive, raw_files[f"{directory}/stdout.log"])
        native = strict_json(native_path.read_bytes())
        require(len(capture["files"]) == len(raw_files)
                and {ref["path"]: ref for ref in capture["files"]} == raw_files
                and capture["executables"] == {name: plan["assets"][name]["sha256"]
                                               for name in ("coordinator", "verifier")}
                and capture["exit_code"] == 0 and capture["recoverable"] is None and native["passed"] is True
                and all(native[name] == job[name] for name in ("arm", "budget_ms", "seed")),
                "An archived capture omitted raw files or used a different native execution")
        prior_captures.append(bound_capture)
    failure = history["failed_attempt"]
    failure_files = {path: ref for path, ref in inventory.items() if path.startswith("trials/010-01/")}
    raw = strict_json(check_reference(archive, failure_files["trials/010-01/stdout.log"]).read_bytes())
    require(prior_captures == history["committed_captures"]
            and (pending["slot"], pending["attempt"], pending["kind"]) == (10, 1, "started")
            and (failure["slot"], failure["attempt"], failure["signed_state"]) == (10, 1, "started")
            and failure["job"] == pending["job"] and raw["arm"] == "D"
            and raw["passed"] is False and raw["terminal_reason"] == "error"
            and raw["adreno"]["ordering_verified"] is False
            and failure["observed"] == {name: raw["adreno"][name] for name in
                                       ("stage", "opencl_status", "ordering_verified", "kernel_ns")}
            and len(failure["files"]) == len(failure_files)
            and {ref["path"]: ref for ref in failure["files"]} == failure_files
            and "trials/010-01/capture.json" not in failure_files,
            "Historical slot 010 advanced or its partial output changed")
    return [event["slot"] for event in events if event["kind"] == "committed"]


def verify_campaign_history(run, history_receipt_path, key, expected_calibration_hash):
    """Verify the discarded nine-slot prefix and return its bound identities."""
    run = Path(run).resolve(strict=True)
    receipt = regular_file(Path(history_receipt_path))
    payload = receipt.read_bytes()
    record = strict_json(payload)
    history = authenticate(record, key)
    study = history["study_sha256"]
    archive = receipt.parent
    require(payload == canonical(record) + b"\n" and history["schema"] == SCHEMA
            and history["status"] == "historical_incomplete" and history["run_id"] == run.name
            and history["scoring"] == "historical_evidence_only" and history["private_pending_present"] is False
            and receipt == run / "gate3" / "campaign-history" / study / "history-receipt.json",
            "Campaign history is not the original signed exclusion")
    plan_path = check_reference(archive, history["plan"])
    ledger_path = check_reference(archive, history["ledger"])
    plan = strict_json(plan_path.read_bytes())
    require(plan_path == archive / "study.json" and ledger_path == archive / "trials.jsonl"
            and plan_path.read_bytes() == canonical(plan) + b"\n"
            and plan["schema"] == "hhx-edge-x1p.gate3-study.v1" and digest(canonical(plan)) == study,
            "Archived plan or study digest changed")

    entries = _signed_chain(run, key)
    transition = history["source_transition"]
    sequence = transition["sequence"]
    require(type(sequence) is int and 0 < sequence < len(entries), "Historical source transition was removed")
    entry = entries[sequence]
    body = entry["body"]
    source = body["source"]
    prefix = entries[:sequence + 1]
    previous = next(item["body"]["source"] for item in reversed(prefix[:-1]) if "source" in item["body"])
    require(body["kind"] == "source_transition" and body["for_gate"] == 3
            and transition["sha256"] == digest(canonical(entry))
            and transition["previous_source_sha256"] == body["previous_source_sha256"] == previous["source_sha256"]
            and transition["source"] == {name: source[name] for name in SOURCE_KEYS}
            and all(source[name] == plan[name] for name in SOURCE_KEYS)
            and history["jovin_head_body_at_archive"] == head_body(prefix)
            and history["jovin_head_at_archive"] == _private_head_ref("trusted-head-at-archive.json", head_body(prefix), key),
            "The archived study does not bind its original authenticated source transition")
    verify_revision(run, source, source, required=True)
    gate2 = passing_gate(prefix, 2)
    require(history["gate2_receipt_sha256"] == plan["gate2_receipt_sha256"] == digest(canonical(gate2))
            and history["gate2_report"] == plan["gate2_report"] == gate2["body"]["report"]
            and history["gate2_publication_seal"] == body["predecessor_seal"],
            "Archived campaign used a different Gate 2 predecessor")
    check_reference(run, history["gate2_report"])
    verify_publication_seal(check_reference(run, history["gate2_publication_seal"]), gate2, key, run.name)

    manifest_path = check_reference(run, plan["manifest"])
    manifest = strict_json(manifest_path.read_bytes())
    calibration = strict_json(check_reference(run, plan["calibration"]).read_bytes())
    latest = next(item["body"]["source"] for item in reversed(entries) if item["body"].get("for_gate") == 3)
    require(manifest_path == revision_path(run, source) / "fixtures/gate3/manifest.json"
            and file_digest(regular_file(revision_path(run, latest) / "fixtures/gate3/manifest.json")) == plan["manifest"]["sha256"]
            and plan["calibration"]["sha256"] == expected_calibration_hash
            and manifest["gate2_receipt_sha256"] == history["gate2_receipt_sha256"]
            and calibration["context"]["gate2_receipt_sha256"] == history["gate2_receipt_sha256"]
            and calibration["accepted"] == [case["calibration"] for case in manifest["cases"]],
            "The original and current studies do not share the same frozen calibration and fixture roster")

    assets = plan["assets"]
    coordinator = check_reference(run, history["coordinator"])
    verifier = check_reference(run, assets["verifier"])
    check_reference(run, assets["kernel"])
    builds = history["historical_build_records"]
    build = strict_json(check_reference(archive, builds["build"]).read_bytes())
    check_reference(archive, builds["build_log"])
    def identity(ref):
        return {name: ref[name] for name in ("bytes", "sha256")}
    require(history["coordinator"] == assets["coordinator"]
            and coordinator == run / "bin/hx1p_gate3.exe" and verifier == run / "bin/hhx_wcnf_verify.exe"
            and pe_machine(coordinator) == pe_machine(verifier) == 0xAA64
            and build["artifacts"][coordinator.name] == identity(assets["coordinator"])
            and build["build_log"] == identity(builds["build_log"]) == identity(assets["build_log"])
            and identity(builds["build"]) == identity(assets["build"])
            and all(calibration["context"]["assets"][name] == identity(assets[name])
                    for name in ("coordinator", "verifier", "kernel")),
            "Historical binaries or the calibration build identity changed")

    raw_ledger = ledger_path.read_bytes()
    events, tip = scan_events(raw_ledger, key, study)
    old_head = {"study": study, "count": len(events), "bytes": len(raw_ledger), "tip": tip}
    require(history["trusted_ledger_head"] == old_head
            and history["trusted_head"] == _private_head_ref("gate3-ledger-head.json", old_head, key),
            "Archived ledger does not reconstruct its authenticated private head")
    committed = _verify_trials(archive, history, plan, events)
    return {"study_sha256": study, "manifest_sha256": plan["manifest"]["sha256"],
            "calibration_sha256": expected_calibration_hash, "coordinator_sha256": assets["coordinator"]["sha256"],
            "committed_slots": committed, "failed_slot": 10, "failed_attempt": 1, "ledger_tip": tip,
            "receipt_sha256": digest(payload)}
