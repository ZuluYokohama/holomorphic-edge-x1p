"""Durable ordered trial events. Hold the run mutex for the lifetime of a writer."""

import ctypes
import os
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

from jovin.__main__ import authenticate, envelope, write_exclusive, write_head
from jovin.evidence import canonical, digest, strict_json
from jovin.gate1 import require


@contextmanager
def writer_mutex(identity: str):
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    create = dll.CreateMutexW
    create.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    create.restype = wintypes.HANDLE
    close = dll.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    name = "Local\\HX1PGate3-" + digest(identity.encode("utf-8"))
    ctypes.set_last_error(0)
    handle = create(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        require(error != 183, "Another supervisor already has this study open")
        yield
    finally:
        close(handle)


def scan_events(raw: bytes, key: bytes, study: str):
    rows = []
    previous = None
    for index, line in enumerate(raw.splitlines(keepends=True)):
        record = strict_json(line)
        row = authenticate(record, key)
        require(
            line == canonical(record) + b"\n"
            and row["sequence"] == index
            and row["previous"] == previous
            and row["study"] == study,
            "Invalid trial ledger prefix",
        )
        previous = digest(line)
        rows.append(row["event"])
    return rows, previous


class Ledger:
    def __init__(self, path: Path, trust: Path, key: bytes, study: str):
        self.path = path
        self.key = key
        self.study = study
        self.control = trust / "gate3-ledger-head.json"
        self.pending = trust / "gate3-pending.json"
        if not self.control.exists():
            require(
                not self.pending.exists() and (not path.exists() or path.stat().st_size == 0),
                "Existing trial ledger has no trusted head",
            )
            if not path.exists():
                write_exclusive(path, b"")
            self.save(self.control, self.head(0, 0, None))
        trusted = authenticate(strict_json(self.control.read_bytes()), key)
        require(trusted["study"] == study, "The frozen study differs from the trusted ledger")
        if self.pending.exists():
            staged = authenticate(strict_json(self.pending.read_bytes()), key)
            old = staged["before"]
            line = canonical(staged["record"]) + b"\n"
            after = self.head(old["count"] + 1, old["bytes"] + len(line), digest(line))
            require(
                trusted in (old, after) and old["study"] == study, "Pending trial transaction disagrees with head"
            )
            raw = path.read_bytes()
            prefix = raw[: old["bytes"]]
            rows, tip = scan_events(prefix, key, study)
            require(old == self.head(len(rows), len(prefix), tip), "Prior durable prefix changed")
            tail = raw[old["bytes"] :]
            require(line.startswith(tail) and (trusted == old or tail == line), "Unrelated trial ledger tail")
            if tail and tail != line:
                evidence = path.parent / f"torn-{old['count']:05d}-{digest(tail)[:12]}.bin"
                if not evidence.exists():
                    write_exclusive(evidence, tail)
            if tail != line:
                with path.open("ab") as stream:
                    stream.write(line[len(tail) :])
                    stream.flush()
                    os.fsync(stream.fileno())
            self.save(self.control, after)
            self.pending.unlink()
            trusted = after
        raw = path.read_bytes()
        self.events, tip = scan_events(raw, key, study)
        self.current = self.head(len(self.events), len(raw), tip)
        require(self.current == trusted, "Trial ledger differs from its independently retained head")

    def save(self, file, body):
        write_head(file, canonical(envelope(body, self.key)) + b"\n", replace=True)

    def head(self, count, size, tip):
        return {"study": self.study, "count": count, "bytes": size, "tip": tip}

    def append(self, event):
        old = self.current
        record = envelope(
            {"study": self.study, "sequence": old["count"], "previous": old["tip"], "event": event}, self.key
        )
        line = canonical(record) + b"\n"
        require(not self.pending.exists() and self.path.stat().st_size == old["bytes"], "Unexpected ledger change")
        self.save(self.pending, {"before": old, "record": record})
        with self.path.open("ab") as stream:
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
        self.current = self.head(old["count"] + 1, old["bytes"] + len(line), digest(line))
        self.save(self.control, self.current)
        self.pending.unlink()
        self.events.append(event)
