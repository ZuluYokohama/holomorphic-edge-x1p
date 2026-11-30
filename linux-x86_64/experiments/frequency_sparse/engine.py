"""Bounded exact forbidden-tuples and retune-cap solver. Call prepare() at worker startup, before timing requests."""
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


FIELDS = frozenset(("stations", "domains", "prior", "forbidden", "max_retunes"))
MODES = ("intersection", "support")


class Forbidden(ct.Structure):
    _fields_ = [("u", _u32), ("x", _i32), ("v", _u32), ("y", _i32)]


class Metrics(ct.Structure):
    _fields_ = [(name, _u64) for name in (
        "decisions", "arc_revisions", "arena_used_bytes", "arena_limit_bytes",
        "pair_tables", "max_row_forbidden", "support_rows_tested", "intersection_columns",
        "cardinality_skips", "forced_keeps", "floor_failures", "peak_retune_floor")]


def solver_input(case):
    """Emit only the five common fields and dense station positions."""
    return {"stations": list(range(len(case["domains"]))), "domains": case["domains"],
            "prior": case["prior"], "forbidden": case["forbidden"], "max_retunes": case["max_retunes"]}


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
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "nw-engine-pro" / "frequency-sparse"
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        library = cache / (key + ".so")
        if not library.is_file():
            with tempfile.TemporaryDirectory(dir=cache) as directory:
                temporary = Path(directory) / "solver.so"
                subprocess.run([cc, *FLAGS, str(SOURCE), "-o", str(temporary)], check=True)
                os.replace(temporary, library)
        handle = ct.CDLL(str(library))
        handle.sparse_frequency_solve.argtypes = [
            _u32, ct.POINTER(_u32), ct.POINTER(_i32), _u32, ct.POINTER(_i32),
            ct.POINTER(Forbidden), _u32, ct.c_int64, _u64, ct.c_size_t, _u32,
            ct.POINTER(_i32), ct.POINTER(Metrics)]
        handle.sparse_frequency_solve.restype = ct.c_int
        _library = handle
        return str(library)


def last_metrics():
    """Snapshot of the calling thread's last solve, also valid inside the publish callback."""
    return getattr(_thread, "metrics", {}).copy()


def _int32(value):
    return type(value) is int and -(1 << 31) <= value < (1 << 31)


def solve(case, deadline_ns, publish, *, mode="intersection", arena_limit_bytes=DEFAULT_ARENA_BYTES):
    if _library is None:
        raise RuntimeError("Call frequency_sparse.engine.prepare() before admitting a request")
    valid_limit = type(arena_limit_bytes) is int and 0 <= arena_limit_bytes <= DEFAULT_ARENA_BYTES
    limit = arena_limit_bytes if valid_limit else 0
    metrics = Metrics(arena_limit_bytes=limit)
    _thread.metrics = {name: getattr(metrics, name) for name, _ in Metrics._fields_}
    _thread.metrics.update(ffi_buffer_bytes=0,workspace_limit_bytes=limit)
    if (not valid_limit or mode not in MODES or type(deadline_ns) is not int or not 0 <= deadline_ns < 2**64
            or not callable(publish)):
        return "INVALID"
    if time.monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    if not isinstance(case, dict) or set(case) != FIELDS:
        return "INVALID"
    stations, domains, prior, rows = (case[k] for k in ("stations","domains","prior","forbidden"))
    if not all(isinstance(seq,(list,tuple)) for seq in (stations,domains,prior,rows)) or type(case["max_retunes"]) is not int:
        return "INVALID"
    n,m = len(domains),len(rows)
    if len(stations)!=n or len(prior)!=n:
        return "INVALID"
    count=0
    for i,domain in enumerate(domains):
        if not i % 256 and time.monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        if (type(stations[i]) is not int or stations[i]!=i or not _int32(prior[i])
                or not isinstance(domain,(list,tuple))):
            return "INVALID"
        if len(domain)>64:
            return "RESOURCE_LIMIT"
        count+=len(domain)
    ffi_bytes=4*(3*n+1+count)+ct.sizeof(Forbidden)*m
    if ffi_bytes>limit:
        return "RESOURCE_LIMIT"
    try:
        offsets=(_u32*(n+1))()
        labels=(_i32*count)()
        priors=(_i32*n)(*prior)
        restrictions=(Forbidden*m)()
        plan=(_i32*n)()
    except (MemoryError, OverflowError):
        return "RESOURCE_LIMIT"
    _thread.metrics.update(ffi_buffer_bytes=ffi_bytes,arena_limit_bytes=limit-ffi_bytes)
    cursor=0
    for i,ds in enumerate(domains):
        if not i % 64 and time.monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        for channel in ds:
            if not _int32(channel):
                return "INVALID"
            labels[cursor]=channel
            cursor+=1
        offsets[i+1]=cursor
    for i,t in enumerate(rows):
        if not i % 128 and time.monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        if not isinstance(t,(list,tuple)) or len(t)!=4:
            return "INVALID"
        u,x,v,y=t
        if (type(u) is not int or not 0<=u<n or type(v) is not int or not 0<=v<n
                or not _int32(x) or not _int32(y)):
            return "INVALID"
        restrictions[i]=Forbidden(u,x,v,y)
    cap=min(n,max(-1,case["max_retunes"]))
    status=_library.sparse_frequency_solve(n,offsets,labels,count,priors,restrictions,m,cap,deadline_ns,
                limit-ffi_bytes,int(mode=="intersection"),plan,ct.byref(metrics))
    _thread.metrics.update({name:getattr(metrics,name) for name,_ in Metrics._fields_})
    answer=list(plan) if status==0 else None
    if time.monotonic_ns()>=deadline_ns:
        return "UNKNOWN"
    if answer is not None:
        publish(answer)
    return STATUSES[status]
