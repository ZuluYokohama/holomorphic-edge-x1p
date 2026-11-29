"""Enroll native source and record or replay authenticated QA receipts."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import re
import secrets
import shutil
import sys
import sysconfig
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .evidence import (
    EvidenceError,
    canonical,
    check_reference,
    digest,
    file_digest,
    reference,
    regular_file,
    source_snapshot,
    strict_json,
    validate_gate0,
)
from .gate1 import validate_gate1

RECEIPT_SCHEMA = "jovin.hx1p.receipt.v1"
HEAD_SCHEMA = "jovin.hx1p.head.v1"
KEY_BYTES = 32
IMPLEMENTED_GATES = {0, 1, 2, 3}


def mac(body: dict, key: bytes) -> str:
    return hmac.new(key, canonical(body), hashlib.sha256).hexdigest()


def envelope(body: dict, key: bytes) -> dict:
    return {"body": body, "hmac_sha256": mac(body, key)}


def authenticate(value: object, key: bytes) -> dict:
    if not isinstance(value, dict) or set(value) != {"body", "hmac_sha256"}:
        raise EvidenceError("Invalid authenticated object")
    body, signature = value["body"], value["hmac_sha256"]
    if (not isinstance(body, dict) or not isinstance(signature, str) or not signature.isascii()
            or not hmac.compare_digest(mac(body, key), signature)):
        raise EvidenceError("Invalid receipt or trusted head HMAC")
    return body


def write_exclusive(path: Path, payload: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_BINARY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def write_head(path: Path, payload: bytes, *, replace: bool) -> None:
    if not replace:
        write_exclusive(path, payload)
        return
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    write_exclusive(temporary, payload)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def update_lock(chain: Path):
    lock = chain.with_name(f".{chain.name}.lock")
    write_exclusive(lock, str(os.getpid()).encode("ascii"))
    try:
        yield
    finally:
        lock.unlink()


def absolute_target(path: Path) -> Path:
    candidate = path.absolute()
    if not candidate.parent.is_dir():
        raise EvidenceError(f"Create the parent directory first: {candidate.parent}")
    if candidate.exists():
        return regular_file(candidate)
    if candidate.parent != candidate.parent.resolve(strict=True):
        raise EvidenceError(f"Use a direct, unlinked destination path: {candidate.parent}")
    return candidate


def context(args: argparse.Namespace) -> tuple[Path, Path, Path, bytes]:
    root = args.root.resolve(strict=True)
    chain = absolute_target(args.chain)
    key_path = regular_file(args.key.absolute())
    head = absolute_target(args.head)
    if key_path == head or chain == head or chain == key_path:
        raise EvidenceError("Chain, key, and trusted head must be distinct files")
    if any(path.is_relative_to(base) for path in (key_path, head) for base in (root, chain.parent)):
        raise EvidenceError("Keep the key and trusted head outside the source and evidence trees")
    key = key_path.read_bytes()
    if len(key) != KEY_BYTES:
        raise EvidenceError("Key must be a raw 32-byte file")
    return root, chain, head, key


def validate_report(base: Path, entries: list[dict], path: Path, source: dict, gate: int, key: bytes) -> dict:
    if gate == 0:
        return validate_gate0(path, source)
    if gate == 1:
        gate0 = next((entry["body"]["report"] for entry in entries
                      if entry["body"].get("gate") == 0 and entry["body"].get("status") == "pass"), None)
        if gate0 is None:
            raise EvidenceError("Gate 1 requires a passing Gate 0 receipt in this chain")
        return validate_gate1(path, source, check_reference(base, gate0))
    if gate == 2:
        from .gate2 import validate_gate2

        gate1 = passing_gate(entries, 1)
        report = validate_gate2(path, source, check_reference(base, gate1["body"]["report"]))
        if report.get("gate1_receipt_sha256") != digest(canonical(gate1)):
            raise EvidenceError("Gate 2 does not bind the sealed Gate 1 receipt")
        return report
    if gate == 3:
        from .gate3 import validate_gate3

        predecessor = passing_gate(entries, 2)
        return validate_gate3(path, source, check_reference(base, predecessor["body"]["report"]),
                              digest(canonical(predecessor)), key)
    raise EvidenceError(f"Gate {gate}'s evidence adapter is unavailable")


def passing_gate(entries: list[dict], gate: int) -> dict:
    for entry in entries:
        if entry["body"].get("gate") == gate and entry["body"].get("status") == "pass":
            return entry
    raise EvidenceError(f"Gate {gate} has no passing receipt in this chain")


def revision_path(base: Path, source: object) -> Path:
    if not isinstance(source, dict) or not isinstance(source.get("source_sha256"), str):
        raise EvidenceError("Invalid receipt source identity")
    tree_id = source["source_sha256"]
    if re.fullmatch(r"[a-f0-9]{64}", tree_id) is None:
        raise EvidenceError("Invalid source SHA-256")
    return base / "source-revisions" / tree_id


def verify_revision(base: Path, archived: dict, local: dict, *, required: bool = False) -> None:
    revision = revision_path(base, archived)
    if (revision.exists() or required or archived != local) and source_snapshot(revision) != archived:
        raise EvidenceError(f"Archived source does not match its enrollment: {revision.name}")


def archive_revision(root: Path, base: Path, source: dict) -> None:
    revision = revision_path(base, source)
    if not revision.exists():
        revision.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="stage-source-", dir=revision.parent) as temporary:
            staged = Path(temporary) / "snapshot"
            for row in source["files"]:
                dest = staged / row["path"]
                dest.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(regular_file(root / row["path"]), dest)
            if source_snapshot(staged) != source:
                raise EvidenceError("The current source changed while staging its revision")
            staged.rename(revision)
    verify_revision(base, source, source, required=True)


def verify_publication_seal(path: Path, entry: dict, key: bytes, run: str) -> dict:
    seal = authenticate(strict_json(path.read_bytes()), key)
    if (seal.get("schema") != "hx1p.deliverables.v1" or seal.get("run") != run
            or seal.get("chain_head_sha256") != digest(canonical(entry))
            or not isinstance(seal.get("artifacts"), dict)
            or set(seal["artifacts"]) != {"PIPELINE_VERDICT.md", "MISSION_LAB.zip"}):
        raise EvidenceError("The preserved publication seal does not match the passing predecessor receipt")
    return seal


def verify_publication(path: Path, entries: list[dict], gate1: dict, key: bytes, run: str) -> None:
    seal = verify_publication_seal(path, gate1, key, run)
    for name, expected in seal["artifacts"].items():
        artifact = regular_file(path.parent / name)
        if expected != {"bytes": artifact.stat().st_size, "sha256": file_digest(artifact)}:
            raise EvidenceError(f"The preserved predecessor publication changed: {name}")
    chain_name = f"mission_lab/runs/{run}/jovin.jsonl"
    count = gate1["body"]["sequence"] + 1
    prefix = b"".join(canonical(entry) + b"\n" for entry in entries[:count])
    try:
        with zipfile.ZipFile(path.parent / "MISSION_LAB.zip") as archived:
            if archived.namelist().count(chain_name) != 1 or archived.read(chain_name) != prefix:
                raise EvidenceError("Predecessor publication does not contain the exact receipt prefix")
    except zipfile.BadZipFile as error:
        raise EvidenceError("Invalid sealed predecessor publication ZIP") from error


def read_chain(chain: Path, head_path: Path, key: bytes, source: dict,
               *, require_current: bool = True) -> tuple[list[dict], list[str]]:
    raw_head = regular_file(head_path).read_bytes()
    head_record = strict_json(raw_head)
    trusted = authenticate(head_record, key)
    if raw_head != canonical(head_record) + b"\n":
        raise EvidenceError("Trusted head is not in canonical form")
    if trusted.get("schema") != HEAD_SCHEMA or type(trusted.get("count")) is not int:
        raise EvidenceError("Invalid trusted head schema")
    raw = regular_file(chain).read_bytes()
    if not raw.endswith(b"\n"):
        raise EvidenceError("Receipt chain is empty or partially written")
    entries = []
    states = ["pending"] + ["blocked"] * 4
    previous = None
    next_gate = 0
    reports = set()
    active_source = None
    for index, line in enumerate(raw.split(b"\n")[:-1]):
        entry = strict_json(line)
        body = authenticate(entry, key)
        if (line != canonical(entry) or body.get("schema") != RECEIPT_SCHEMA
                or type(body.get("sequence")) is not int or body["sequence"] != index
                or body.get("previous_sha256") != previous):
            raise EvidenceError(f"Chain link mismatch at sequence {index}")
        if index == 0:
            if body.get("kind") != "enrollment":
                raise EvidenceError("The first receipt must enroll the source")
            active_source = body.get("source")
            verify_revision(chain.parent, active_source, source)
        elif body.get("kind") == "source_transition":
            new_source = body.get("source")
            if (next_gate not in (2, 3) or body.get("for_gate") != next_gate or any(state != "pass" for state in states[:next_gate])
                    or body.get("previous_source_sha256") != active_source["source_sha256"]
                    or new_source == active_source):
                raise EvidenceError(f"Unexpected source transition at receipt {index}")
            seal_file = check_reference(chain.parent, body.get("predecessor_seal"))
            verify_publication_seal(seal_file, passing_gate(entries, next_gate - 1), key, chain.parent.name)
            verify_revision(chain.parent, active_source, source, required=True)
            verify_revision(chain.parent, new_source, source, required=True)
            active_source = new_source
        else:
            if (body.get("kind") != "gate" or type(body.get("gate")) is not int
                    or body["gate"] != next_gate):
                raise EvidenceError(f"Unexpected gate sequence at receipt {index}")
            if next_gate in (2, 3):
                seal_file = check_reference(chain.parent, body.get("predecessor_seal"))
                verify_publication_seal(seal_file, passing_gate(entries, next_gate - 1), key, chain.parent.name)
            report_path = check_reference(chain.parent, body.get("report"))
            if report_path in reports:
                raise EvidenceError(f"A captured run has already been recorded: {report_path}")
            reports.add(report_path)
            report = validate_report(chain.parent, entries, report_path, active_source, body["gate"], key)
            if report["status"] != body.get("status"):
                raise EvidenceError(f"Gate status does not match archived evidence at receipt {index}")
            states[next_gate] = report["status"]
            if report["status"] == "pass":
                next_gate += 1
                if next_gate < len(states):
                    states[next_gate] = "pending"
        previous = digest(line)
        entries.append(entry)
    if not entries or trusted != head_body(entries):
        raise EvidenceError("Trusted head disagrees with chain count, enrollment, or head hash")
    if require_current and active_source != source:
        raise EvidenceError("Current source does not match the chain's active revision")
    return entries, states


def append_receipt(chain: Path, head: Path, key: bytes, entries: list[dict], body: dict) -> None:
    record = envelope({"schema": RECEIPT_SCHEMA, "sequence": len(entries),
                       "previous_sha256": digest(canonical(entries[-1])),
                       "created_utc": timestamp(), **body}, key)
    previous_size = chain.stat().st_size
    entries.append(record)
    with chain.open("r+b") as stream:
        try:
            stream.seek(0, os.SEEK_END)
            stream.write(canonical(record) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
            write_head(head, canonical(envelope(head_body(entries), key)) + b"\n", replace=True)
        except OSError:
            stream.truncate(previous_size)
            stream.flush()
            os.fsync(stream.fileno())
            entries.pop()
            raise


def head_body(entries: list[dict]) -> dict:
    return {"schema": HEAD_SCHEMA, "count": len(entries),
            "enrollment_sha256": digest(canonical(entries[0])),
            "head_sha256": digest(canonical(entries[-1]))}


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


def emit(value: dict) -> None:
    print(canonical(value).decode("ascii"))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="python -m jovin", description=__doc__)
    commands = root.add_subparsers(dest="action", required=True)
    key = commands.add_parser("init-key", help="Create a dedicated local HMAC key")
    key.add_argument("--key", type=Path, required=True)
    for name in ("enroll", "record", "verify", "replay", "advance-source"):
        command = commands.add_parser(name)
        command.add_argument("--root", type=Path, default=Path.cwd())
        command.add_argument("--chain", type=Path, required=True)
        command.add_argument("--key", type=Path, required=True)
        command.add_argument("--head", type=Path, required=True)
        if name == "record":
            command.add_argument("--gate", type=int, choices=range(5), required=True)
            command.add_argument("--report", type=Path, required=True)
        elif name == "advance-source":
            command.add_argument("--predecessor-seal", type=Path, required=True)
    return root


def main() -> int:
    args = parser().parse_args()
    try:
        if sysconfig.get_platform() != "win-arm64" or sys.version_info[:2] != (3, 12):
            raise EvidenceError("JoVin requires native Windows ARM64 Python 3.12")
        if args.action == "init-key":
            path = absolute_target(args.key)
            write_exclusive(path, secrets.token_bytes(KEY_BYTES))
            emit({"created": str(path), "algorithm": "HMAC-SHA256"})
            return 0

        root, chain, trusted_head, key = context(args)
        source = source_snapshot(root)
        if args.action in {"verify", "replay"}:
            entries, states = read_chain(chain, trusted_head, key, source)
            emit({"verified": True, "algorithm": "HMAC-SHA256", "gate_states": states,
                  "offline_replay": args.action == "replay", **head_body(entries)})
            return 0

        with update_lock(chain):
            if args.action == "enroll":
                if chain.exists() or trusted_head.exists():
                    raise EvidenceError("Use a fresh chain and trusted head for enrollment")
                record = envelope({"schema": RECEIPT_SCHEMA, "kind": "enrollment", "sequence": 0,
                                   "previous_sha256": None, "created_utc": timestamp(), "source": source}, key)
                entries = [record]
                write_exclusive(chain, canonical(record) + b"\n")
                try:
                    write_head(trusted_head, canonical(envelope(head_body(entries), key)) + b"\n", replace=False)
                except OSError:
                    # If exclusive head creation failed before touching its path, discard the uncommitted enrollment.
                    if not trusted_head.exists():
                        chain.unlink()
                    raise
                emit({"status": "enrolled", **head_body(entries), "source_sha256": source["source_sha256"]})
                return 0

            if args.action == "advance-source":
                entries, states = read_chain(chain, trusted_head, key, source, require_current=False)
                next_gate = next((i for i, state in enumerate(states) if state != "pass"), len(states))
                if next_gate not in (2, 3):
                    raise EvidenceError("Source transition requires a passing predecessor for Gate 2 or 3")
                active = next(entry["body"]["source"] for entry in reversed(entries) if "source" in entry["body"])
                predecessor = passing_gate(entries, next_gate - 1)
                seal = regular_file(args.predecessor_seal.absolute())
                verify_publication(seal, entries, predecessor, key, chain.parent.name)
                retained_seal = chain.parent / "predecessor" / f"gate{next_gate - 1}-deliverables.seal.json"
                retained_seal.parent.mkdir(exist_ok=True)
                if not retained_seal.exists():
                    write_exclusive(retained_seal, seal.read_bytes())
                verify_publication_seal(regular_file(retained_seal), predecessor, key, chain.parent.name)
                archive_revision(root, chain.parent, source)
                if active != source:
                    verify_revision(chain.parent, active, source, required=True)
                    append_receipt(chain, trusted_head, key, entries, {
                        "kind": "source_transition", "for_gate": next_gate, "source": source,
                        "previous_source_sha256": active["source_sha256"],
                        "predecessor_seal": reference(retained_seal, chain.parent),
                    })
                emit({"status": "source_advanced" if active != source else "source_current",
                      "source_sha256": source["source_sha256"],
                      f"gate{next_gate - 1}_receipt_sha256": digest(canonical(predecessor)), **head_body(entries)})
                return 0

            entries, states = read_chain(chain, trusted_head, key, source)
            gate = args.gate
            if any(state != "pass" for state in states[:gate]) or states[gate] == "pass":
                raise EvidenceError("A gate may run once its predecessors pass, and a passed gate is closed")
            if gate not in IMPLEMENTED_GATES:
                raise EvidenceError(f"Gate {gate}'s evidence adapter is unavailable")
            report_path = regular_file(args.report.absolute())
            if not report_path.is_relative_to(chain.parent):
                raise EvidenceError("The report must be in the evidence tree alongside the receipt chain")
            artifact = reference(report_path, chain.parent)
            if any(entry["body"].get("report", {}).get("path") == artifact["path"] for entry in entries):
                raise EvidenceError("The report path has already been recorded")
            report = validate_report(chain.parent, entries, report_path, source, gate, key)
            check_reference(chain.parent, artifact)
            body = {
                "kind": "gate", "gate": gate, "status": report["status"], "report": artifact,
            }
            if gate in (2, 3):
                path = regular_file(chain.parent / "predecessor" / f"gate{gate - 1}-deliverables.seal.json")
                verify_publication_seal(path, passing_gate(entries, gate - 1), key, chain.parent.name)
                body["predecessor_seal"] = reference(path, chain.parent)
            append_receipt(chain, trusted_head, key, entries, body)
            emit({"status": report["status"], "gate": gate, **head_body(entries)})
            return 0 if report["status"] == "pass" else 1
    except (OSError, ValueError, SyntaxError) as error:
        print(f"jovin: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
