"""Bounded local repair after exact transposition checks and nondecreasing hard constraints."""
import ctypes as ct
from hashlib import sha256
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import threading
from time import monotonic_ns

from experiments.frequency_native.engine import DEFAULT_ARENA_BYTES, FLAGS, Metrics, Rule, STATUSES, _int32
from experiments.frequency_shift.engine import RELATIONS

SOURCE = Path(__file__).with_name("solver.c")
HARD_SOURCE = SOURCE.with_name("hard.c")
REDUCTION_SOURCE = SOURCE.with_name("reduction.c")
MAX_COST = (1 << 63) - 1
U32, I32, U64 = ct.c_uint32, ct.c_int32, ct.c_uint64
_lock = threading.Lock()
_local = threading.local()
_library = None


class Penalty(ct.Structure):
    _fields_ = [("left", U32), ("right", U32), ("co", U64), ("adjacent", U64)]


class RepairMetrics(ct.Structure):
    _fields_ = [("hard", Metrics)] + [(key, U64) for key in
        ("seed_complete", "moves", "uphill_moves", "improvements", "candidate_checks",
         "initial_cost_lo", "initial_cost_hi", "best_cost_lo", "best_cost_hi", "interchangeable_pairs",
         "order_arcs", "nontrivial_classes", "largest_class", "preprocessing_ns")]



def prepare():
    global _library
    with _lock:
        if _library is not None:
            return _library._name
        cc = shutil.which("cc")
        if cc is None:
            raise RuntimeError("A C11 compiler named cc is required")
        version = subprocess.check_output([cc, "--version"])
        key = sha256(SOURCE.read_bytes() + HARD_SOURCE.read_bytes() + REDUCTION_SOURCE.read_bytes() + version
                     + repr((FLAGS, platform.machine(), cc)).encode()).hexdigest()
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home()/".cache") / "nw-engine-pro" / "frequency-symmetry"
        cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        binary = cache / (key + ".so")
        if not binary.is_file():
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                candidate = Path(tmp)/"solver.so"
                subprocess.run([cc, *FLAGS, str(SOURCE), "-o", str(candidate)], check=True)
                os.replace(candidate, binary)
        lib = ct.CDLL(str(binary))
        lib.symmetry_frequency_solve.argtypes = [
            U32, ct.POINTER(U32), ct.POINTER(I32), U32, ct.POINTER(Rule), U32,
            ct.POINTER(Penalty), U32, U64, U64, ct.c_size_t, U32, ct.POINTER(I32), ct.POINTER(U32), ct.POINTER(RepairMetrics)]
        lib.symmetry_frequency_solve.restype = ct.c_int
        _library = lib
        return str(binary)


def last_metrics():
    return getattr(_local,"metrics",{}).copy()


def last_plan():
    """Copy the best hard-feasible assignment for local, independent diagnostic checking."""
    buffer = getattr(_local, "best_buffer", None)
    return None if buffer is None else list(buffer)


def last_order_links():
    """Variable-index chains proved by the last completed reduction, for private audits."""
    p = getattr(_local, "predecessors", None)
    return [] if p is None else [(u, v) for v, u in enumerate(p) if u != 0xffffffff]


def _weight(x):
    return type(x) is int and 0 <= x <= MAX_COST


def solve(case, deadline_ns, publish, *, use_symmetry=True, arena_limit_bytes=DEFAULT_ARENA_BYTES):
    if _library is None:
        raise RuntimeError("Call frequency_symmetry.engine.prepare() before admitting requests")
    _local.best_buffer = _local.predecessors = None
    _local.metrics = dict(decisions=0, arc_revisions=0, arena_used_bytes=0, arena_limit_bytes=0,
                          ffi_buffer_bytes=0, workspace_limit_bytes=0, **{name:0 for name, _ in RepairMetrics._fields_[1:]})
    if (type(use_symmetry) is not bool or type(arena_limit_bytes) is not int or not 0 <= arena_limit_bytes <= DEFAULT_ARENA_BYTES
            or type(deadline_ns) is not int or not 0 <= deadline_ns < 1 << 64 or not callable(publish)):
        return "INVALID"
    _local.metrics.update(arena_limit_bytes=arena_limit_bytes,workspace_limit_bytes=arena_limit_bytes)
    if monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    if not isinstance(case,dict) or set(case)!={"domains","rules","costs","budget"} or not _weight(case["budget"]):
        return "INVALID"
    domains, rules, costs = case["domains"],case["rules"],case["costs"]
    if not all(isinstance(rows,(list,tuple)) for rows in (domains,rules,costs)):
        return "INVALID"
    n,m,p = len(domains),len(rules),len(costs)
    count = 0
    for i,ds in enumerate(domains):
        if i % 128 == 0 and monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        if not isinstance(ds,(list,tuple)):
            return "INVALID"
        count += len(ds)
    ffi_bytes = ct.sizeof(U32)*(2*n+1) + ct.sizeof(I32)*(n+count) + ct.sizeof(Rule)*m + ct.sizeof(Penalty)*p
    if ffi_bytes > arena_limit_bytes:
        return "RESOURCE_LIMIT"
    native_limit = arena_limit_bytes-ffi_bytes
    _local.metrics["arena_limit_bytes"] = native_limit
    try:
        offsets,labels,plan = (U32*(n+1))(), (I32*count)(), (I32*n)()
        predecessors = (U32*n)()
        hard_terms,soft_terms = (Rule*m)(),(Penalty*p)()
    except (MemoryError, OverflowError):
        return "RESOURCE_LIMIT"
    _local.metrics["ffi_buffer_bytes"] = ffi_bytes
    cursor = 0
    for i,ds in enumerate(domains):
        if i % 128 == 0 and monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        for x in ds:
            if not _int32(x):
                return "INVALID"
            if cursor % 8192 == 0 and monotonic_ns() >= deadline_ns:
                return "UNKNOWN"
            labels[cursor] = x
            cursor += 1
        offsets[i+1] = cursor
    for j,rows in enumerate((rules,costs)):
        for i,row in enumerate(rows):
            if i % 128 == 0 and monotonic_ns() >= deadline_ns:
                return "UNKNOWN"
            if not isinstance(row,(list,tuple)) or len(row)!=4:
                return "INVALID"
            u,v,a,b = row
            if type(u) is not int or type(v) is not int or not 0<=u<n or not 0<=v<n:
                return "INVALID"
            if j==0:
                if type(a) is not str or a not in RELATIONS or not _int32(b):
                    return "INVALID"
                hard_terms[i] = Rule(u,v,RELATIONS[a],b)
            else:
                if not _weight(a) or not _weight(b):
                    return "INVALID"
                soft_terms[i] = Penalty(u,v,a,b)
    metrics = RepairMetrics()
    status = _library.symmetry_frequency_solve(n,offsets,labels,count,hard_terms,m,soft_terms,p,
                                               case["budget"],deadline_ns,native_limit,use_symmetry,plan,predecessors,ct.byref(metrics))
    _local.metrics.update({name:getattr(metrics.hard,name) for name,_ in Metrics._fields_},
                          **{name:getattr(metrics,name) for name, _ in RepairMetrics._fields_[1:]})
    if metrics.preprocessing_ns:
        _local.predecessors = predecessors
    if metrics.seed_complete or (n == 0 and status == 0):
        _local.best_buffer = plan
    answer = list(plan) if status==0 else None
    if monotonic_ns() >= deadline_ns:
        return "UNKNOWN"
    if answer is not None:
        publish(answer)
    return STATUSES[status]
