"""Bounded native AC-3 solver. Call prepare() at worker startup, before timing requests."""
import ctypes as ct
from hashlib import sha256
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import threading
import time


DEFAULT_ARENA_BYTES = 64 * 1024 * 1024
STATUSES = ("FEASIBLE", "INFEASIBLE", "UNKNOWN", "RESOURCE_LIMIT", "INVALID")
SOURCE = Path(__file__).with_name("solver.c")
FLAGS = ("-std=c11", "-O3", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared")
_i32 = ct.c_int32
_u32 = ct.c_uint32
_u64 = ct.c_uint64
_thread = threading.local()
_lock = threading.Lock()
_library = None


class Rule(ct.Structure):
    _fields_ = [("left", _u32), ("right", _u32), ("relation", _i32), ("distance", _i32)]


class Metrics(ct.Structure):
    _fields_ = [(name, _u64) for name in ("decisions", "arc_revisions", "arena_used_bytes", "arena_limit_bytes")]


def prepare():
    """Compile/cache and load the machine-local shared library outside the request deadline."""
    global _library
    with _lock:
        if _library is not None:
            return _library._name
        cc = shutil.which("cc")
        if not cc:
            raise RuntimeError("A C11 compiler named cc is required for native solver preparation")
        version = subprocess.check_output([cc, "--version"])
        key = sha256(SOURCE.read_bytes() + version + repr((FLAGS, platform.machine(), cc)).encode()).hexdigest()
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "nw-engine-pro" / "frequency-native"
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        library = cache / (key + ".so")
        if not library.is_file():
            with tempfile.TemporaryDirectory(dir=cache) as directory:
                temporary = Path(directory) / "solver.so"
                subprocess.run([cc, *FLAGS, str(SOURCE), "-o", str(temporary)], check=True)
                os.replace(temporary, library)
        handle = ct.CDLL(str(library))
        handle.frequency_solve.argtypes = [_u32, ct.POINTER(_u32), ct.POINTER(_i32), _u32,
                                           ct.POINTER(Rule), _u32, _u64, ct.c_size_t,
                                           ct.POINTER(_i32), ct.POINTER(Metrics)]
        handle.frequency_solve.restype = ct.c_int
        _library = handle
        return str(library)


def last_metrics():
    """Snapshot of the calling thread's last solve, also valid inside the publish callback."""
    return getattr(_thread, "metrics", {}).copy()


def _int32(value):
    return type(value) is int and -(1 << 31) <= value < (1 << 31)


def solve(case, deadline_ns, publish, *, arena_limit_bytes=DEFAULT_ARENA_BYTES):
    if _library is None:
        raise RuntimeError("Call frequency_native.engine.prepare() before admitting a request")
    valid_limit = type(arena_limit_bytes) is int and 0 <= arena_limit_bytes <= DEFAULT_ARENA_BYTES
    metrics = Metrics(0, 0, 0, arena_limit_bytes if valid_limit else 0)
    _thread.metrics = {name: getattr(metrics, name) for name, _ in Metrics._fields_}
    _thread.metrics["ffi_buffer_bytes"] = 0
    _thread.metrics["workspace_limit_bytes"] = arena_limit_bytes if valid_limit else 0
    if not valid_limit or type(deadline_ns) is not int or deadline_ns >= 1 << 64:
        return "INVALID"
    if time.monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    if not isinstance(case, dict) or not callable(publish):
        return "INVALID"
    domains, rules = case.get("domains"), case.get("rules")
    prior, cap = case.get("prior"), case.get("max_retunes")
    if not all(isinstance(seq, (list, tuple)) for seq in (domains, rules, prior)):
        return "INVALID"
    n, m = len(domains), len(rules)
    if len(prior) != n or type(cap) is not int or cap < n:
        return "INVALID"  # This solver is for unconstrained-retune feasibility.
    # An arena of this size cannot hold even the native per-variable / per-rule records.
    if n > arena_limit_bytes // 8 or m > arena_limit_bytes // 16:
        return "RESOURCE_LIMIT"
    count = 0
    for i, domain in enumerate(domains):
        if not i % 256 and time.monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        if not isinstance(domain, (tuple, list)) or not _int32(prior[i]):
            return "INVALID"
        if len(domain) > 64:
            return "RESOURCE_LIMIT"
        count += len(domain)
    buffer_bytes = 4 * (2 * n + 1 + count) + ct.sizeof(Rule) * m
    if buffer_bytes > arena_limit_bytes:
        return "RESOURCE_LIMIT"
    native_limit = arena_limit_bytes - buffer_bytes
    _thread.metrics["arena_limit_bytes"] = native_limit
    try:
        offsets = (_u32 * (n + 1))()
        labels = (_i32 * count)()
        restrictions = (Rule * m)()
        plan = (_i32 * n)()
    except (MemoryError, OverflowError):
        return "RESOURCE_LIMIT"
    _thread.metrics["ffi_buffer_bytes"] = sum(map(ct.sizeof, (offsets, labels, restrictions, plan)))
    cursor = 0
    for i, domain in enumerate(domains):
        if not i % 32 and time.monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        seen = set()
        for label in domain:
            if not _int32(label) or label in seen:
                return "INVALID"
            seen.add(label)
            labels[cursor] = label
            cursor += 1
        offsets[i + 1] = cursor
    for i, rule in enumerate(rules):
        if not i % 128 and time.monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        if not isinstance(rule, (list, tuple)) or len(rule) != 4:
            return "INVALID"
        u, v, op, distance = rule
        if (type(u) is not int or type(v) is not int or not 0 <= u < n or not 0 <= v < n
                or op not in ("eq", "gt") or not _int32(distance)):
            return "INVALID"
        restrictions[i] = Rule(u, v, int(op == "gt"), distance)
    status = _library.frequency_solve(n, offsets, labels, count, restrictions, m, deadline_ns,
                                     native_limit, plan, ct.byref(metrics))
    _thread.metrics.update({name: getattr(metrics, name) for name, _ in Metrics._fields_})
    proposal = list(plan) if status == 0 else None
    if time.monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    if proposal is not None:
        publish(proposal)
    return STATUSES[status]
