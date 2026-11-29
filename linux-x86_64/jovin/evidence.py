"""HMAC-SHA256 evidence chaining and offline replay for Holomorphic Edge Linux x86_64."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


class LedgerChain:
    """Append-only HMAC-SHA256 hash-chained JSONL ledger."""

    def __init__(self, path: Path, key: bytes | None = None):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if key is not None:
            self.key = key
        else:
            key_path = self.path.parent / ".jovin.key"
            if key_path.exists():
                self.key = bytes.fromhex(key_path.read_text().strip())
            else:
                self.key = secrets.token_bytes(32)
                key_path.write_text(self.key.hex() + "\n")
        self.sequence = 0
        self.head = "0" * 64
        if self.path.exists():
            self._load_existing()

    def _load_existing(self) -> None:
        with self.path.open("rb") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                rec = json.loads(raw)
                body = rec["body"]
                expected = hmac.new(self.key, canonical_json(body), hashlib.sha256).hexdigest()
                if rec.get("hmac_sha256") != expected:
                    raise ValueError(f"HMAC mismatch at sequence {body.get('sequence')}")
                if body.get("previous") != self.head or body.get("sequence") != self.sequence:
                    raise ValueError(f"Chain link mismatch at sequence {body.get('sequence')}")
                self.head = expected
                self.sequence = int(body["sequence"]) + 1

    def append(self, event: dict[str, Any], study_id: str) -> dict[str, Any]:
        body = {
            "sequence": self.sequence,
            "previous": self.head,
            "study": study_id,
            "timestamp_utc": utc_now(),
            "event": event,
        }
        sig = hmac.new(self.key, canonical_json(body), hashlib.sha256).hexdigest()
        record = {"body": body, "hmac_sha256": sig}
        line = canonical_json(record) + b"\n"
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            with os.fdopen(fd, "ab", closefd=False) as stream:
                stream.write(line)
                stream.flush()
            os.fsync(fd)
        finally:
            os.close(fd)
        self.head = sig
        self.sequence += 1
        return record

    def verify_all(self) -> tuple[bool, int, str]:
        seq = 0
        head = "0" * 64
        if not self.path.exists():
            return True, 0, head
        with self.path.open("rb") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                rec = json.loads(raw)
                body = rec["body"]
                sig = hmac.new(self.key, canonical_json(body), hashlib.sha256).hexdigest()
                if rec.get("hmac_sha256") != sig or body.get("previous") != head or body.get("sequence") != seq:
                    return False, seq, head
                head = sig
                seq += 1
        return True, seq, head


def recover_append(path, anchor):
    """Complete an interrupted append using the private write-ahead record."""
    from .oversight import save
    pending = anchor.with_suffix(".pending")
    if not pending.exists():
        return
    record = json.loads(pending.read_bytes())
    expected = bytes.fromhex(record["line"])
    offset = record["offset"]
    path.touch(mode=0o600, exist_ok=True)
    with path.open("r+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() < offset:
            raise ValueError("Committed journal prefix disappeared")
        stream.seek(offset)
        tail = stream.read()
        if not expected.startswith(tail):
            raise ValueError("Unexpected journal tail")
        stream.write(expected[len(tail):])
        stream.flush()
        os.fsync(stream.fileno())
    save(anchor, record["head"])
    pending.unlink()


def anchored_append(ledger, study, event, anchor):
    """Caller serializes writers with the study lock."""
    from .oversight import save
    previous = {"sequence":ledger.sequence,"head":ledger.head}
    if anchor.exists():
        if json.loads(anchor.read_bytes()) != previous:
            raise ValueError("Append would fork the authenticated journal")
    elif ledger.sequence:
        raise ValueError("Journal anchor missing")
    body = {"sequence":ledger.sequence,"previous":ledger.head,"study":study,
            "timestamp_utc":utc_now(),"event":event}
    sig = hmac.new(ledger.key,canonical_json(body),hashlib.sha256).hexdigest()
    line = canonical_json({"body":body,"hmac_sha256":sig}) + b"\n"
    record = {"offset":ledger.path.stat().st_size if ledger.path.exists() else 0,
              "line":line.hex(),"head":{"sequence":ledger.sequence+1,"head":sig}}
    save(anchor.with_suffix(".pending"),record)
    recover_append(ledger.path,anchor)
    ledger.sequence += 1
    ledger.head = sig
