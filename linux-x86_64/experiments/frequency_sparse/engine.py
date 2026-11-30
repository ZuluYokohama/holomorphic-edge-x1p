"""Bounded exact forbidden-tuples and retune-cap solver. Call prepare() at worker startup, before timing requests."""
from array import array
import ctypes as ct
from functools import lru_cache
from hashlib import sha256
import os
from pathlib import Path
import platform
import shutil
import struct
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
_libraries = {}


FIELDS = frozenset(("stations", "domains", "prior", "forbidden", "max_retunes"))
MODES = ("intersection", "support")


class Forbidden(ct.Structure):
    _fields_ = [("u", _u32), ("x", _i32), ("v", _u32), ("y", _i32)]


class Metrics(ct.Structure):
    _fields_ = [(name, _u64) for name in (
        "decisions", "arc_revisions", "arena_used_bytes", "arena_limit_bytes",
        "pair_tables", "max_row_forbidden", "support_rows_tested", "intersection_columns",
        "cardinality_skips", "forced_keeps", "floor_failures", "peak_retune_floor",
        "lcv_neighbor_counts", "lcv_cache_reads")]


def solver_input(case):
    """Emit only the five common fields and dense station positions."""
    return {"stations": list(range(len(case["domains"]))), "domains": case["domains"],
            "prior": case["prior"], "forbidden": case["forbidden"], "max_retunes": case["max_retunes"]}


@lru_cache(maxsize=1)
def popcnt_available():
    """Conservatively require POPCNT on every enumerated Linux x86 processor."""
    if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64", "i386", "i686"):
        return False
    try:
        processors = Path("/proc/cpuinfo").read_text().strip().split("\n\n")
    except OSError:
        return False
    for processor in processors:
        fields = dict(line.split(":", 1) for line in processor.splitlines() if ":" in line)
        flags = next((v.split() for k,v in fields.items() if k.strip() == "flags"), ())
        if "popcnt" not in flags:
            return False
    return bool(processors)


def build_flags(cpu="auto"):
    if cpu not in ("auto", "generic", "popcnt"):
        raise ValueError("Unknown native CPU target")
    if cpu == "popcnt" and not popcnt_available():
        raise ValueError("POPCNT is unavailable on this host")
    if cpu != "generic" and popcnt_available():
        return FLAGS + ("-mpopcnt",)
    return FLAGS


def prepare(cpu="auto"):

    """Compile/cache and load the machine-local shared library outside the request deadline."""
    flags = build_flags(cpu)
    with _lock:
        if flags in _libraries:
            return _libraries[flags]._name
        cc = shutil.which("cc")
        if not cc:
            raise RuntimeError("A C11 compiler named cc is required for native solver preparation")
        version = subprocess.check_output([cc, "--version"])
        key = sha256(SOURCE.read_bytes() + version + repr((flags, platform.machine(), cc)).encode()).hexdigest()
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "nw-engine-pro" / "frequency-sparse"
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        library = cache / (key + ".so")
        if not library.is_file():
            with tempfile.TemporaryDirectory(dir=cache) as directory:
                temporary = Path(directory) / "solver.so"
                subprocess.run([cc, *flags, str(SOURCE), "-o", str(temporary)], check=True)
                os.replace(temporary, library)
        handle = ct.CDLL(str(library))
        handle.sparse_frequency_solve.argtypes = [
            _u32, ct.POINTER(_u32), ct.POINTER(_i32), _u32, ct.POINTER(_i32),
            ct.POINTER(Forbidden), _u32, ct.c_int64, _u64, ct.c_size_t, _u32,
            ct.POINTER(_i32), ct.POINTER(Metrics)]
        handle.sparse_frequency_solve.restype = ct.c_int
        _libraries[flags] = handle
        return str(library)


def last_metrics():
    """Snapshot of the calling thread's last solve, also valid inside the publish callback."""
    return getattr(_thread, "metrics", {}).copy()


def last_phases():
    """Paid validation/packing and C call durations, separate from deterministic search counters."""
    return getattr(_thread, "phases", {}).copy()


_ROW = struct.Struct("=IiIi")
_BULK_LAYOUT = (array("i").itemsize == 4 and _ROW.size == ct.sizeof(Forbidden) == 16
                and [getattr(Forbidden, k).offset for k,_ in Forbidden._fields_] == [0,4,8,12])


def _int32(value):
    return type(value) is int and -(1 << 31) <= value < (1 << 31)


def solve(case, deadline_ns, publish, *, mode="intersection", cpu="auto", binding="bulk", cache_lcv=True, arena_limit_bytes=DEFAULT_ARENA_BYTES):
    admission = time.monotonic_ns()
    _thread.phases = {"packing_ns":0, "native_ns":0}
    try:
        library = _libraries.get(build_flags(cpu))
    except ValueError:
        return "INVALID"
    if library is None:
        raise RuntimeError("Call frequency_sparse.engine.prepare() before admitting a request")
    valid_limit = type(arena_limit_bytes) is int and 0 <= arena_limit_bytes <= DEFAULT_ARENA_BYTES
    limit = arena_limit_bytes if valid_limit else 0
    metrics = Metrics(arena_limit_bytes=limit)
    _thread.metrics = {name: getattr(metrics, name) for name, _ in Metrics._fields_}
    _thread.metrics.update(ffi_buffer_bytes=0,workspace_limit_bytes=limit)
    if (not valid_limit or type(cache_lcv) is not bool or mode not in MODES or binding not in ("bulk","legacy") or type(deadline_ns) is not int or not 0 <= deadline_ns < 2**64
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
        bulk = binding == "bulk" and _BULK_LAYOUT
        if bulk:
            # array multiplication allocates exactly 4*m native words. The ctypes view owns
            # no additional tuple storage and the array remains alive through the native call.
            packed=array("i",[0])*(4*m)
            restrictions=(Forbidden*m).from_buffer(packed)
        else:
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
    pack = _ROW.pack_into
    for i,t in enumerate(rows):
        if not i % 128 and time.monotonic_ns() >= deadline_ns:
            return "UNKNOWN"
        if not isinstance(t,(list,tuple)) or len(t)!=4:
            return "INVALID"
        u,x,v,y=t
        if (type(u) is not int or not 0<=u<n or type(v) is not int or not 0<=v<n
                or not _int32(x) or not _int32(y)):
            return "INVALID"
        if bulk:
            pack(packed,16*i,u,x,v,y)
        else:
            restrictions[i]=Forbidden(u,x,v,y)
    cap=min(n,max(-1,case["max_retunes"]))
    native_started=time.monotonic_ns()
    _thread.phases["packing_ns"]=native_started-admission
    status=library.sparse_frequency_solve(n,offsets,labels,count,priors,restrictions,m,cap,deadline_ns,
                limit-ffi_bytes,int(mode=="intersection") + 2*int(cache_lcv),plan,ct.byref(metrics))
    _thread.phases["native_ns"]=time.monotonic_ns()-native_started
    _thread.metrics.update({name:getattr(metrics,name) for name,_ in Metrics._fields_})
    answer=list(plan) if status==0 else None
    if time.monotonic_ns()>=deadline_ns:
        return "UNKNOWN"
    if answer is not None:
        publish(answer)
    return STATUSES[status]


def solve_frame(payload, deadline_ns, publish, *, mode="intersection", cpu="auto",
                cache_lcv=True, arena_limit_bytes=DEFAULT_ARENA_BYTES):
    """Solve directly from one exclusively owned, checked, canonical little-endian frame."""
    from experiments.frequency_sparse_frame import codec
    import sys
    started=time.monotonic_ns()
    _thread.phases={"packing_ns":0,"native_ns":0}
    valid_limit=type(arena_limit_bytes) is int and 0<=arena_limit_bytes<=DEFAULT_ARENA_BYTES
    limit=arena_limit_bytes if valid_limit else 0
    metrics=Metrics(arena_limit_bytes=limit)
    _thread.metrics={k:getattr(metrics,k) for k,_ in Metrics._fields_}
    _thread.metrics.update(ffi_buffer_bytes=0,workspace_limit_bytes=limit)
    if (not valid_limit or mode not in MODES or type(cache_lcv) is not bool or not callable(publish)
            or type(deadline_ns) is not int or not 0<=deadline_ns<2**64):
        return "INVALID"
    try:
        library=_libraries.get(build_flags(cpu))
    except ValueError:
        return "INVALID"
    if library is None: raise RuntimeError("Prepare the native target before admission")
    if sys.byteorder!="little" or not _BULK_LAYOUT: return "RESOURCE_LIMIT"
    if type(payload) is not bytearray: return "INVALID"
    if len(payload)>limit: return "RESOURCE_LIMIT"
    try:
        view=codec.decode(payload,deadline_ns)
    except TimeoutError:
        return "UNKNOWN"
    except (codec.ResourceError,MemoryError):
        return "RESOURCE_LIMIT"
    except (ValueError,TypeError,OverflowError):
        return "INVALID"
    n=view.n
    buffers=len(payload)+4*n
    if buffers>limit: return "RESOURCE_LIMIT"
    try:
        offsets=(_u32*(n+1)).from_buffer(view.buffer,view.offsets_at)
        labels=(_i32*view.count).from_buffer(view.buffer,view.labels_at)
        prior=(_i32*n).from_buffer(view.buffer,view.prior_at)
        forbidden=(Forbidden*view.m).from_buffer(view.buffer,view.forbidden_at)
        plan=(_i32*n)()
    except (MemoryError,OverflowError):
        return "RESOURCE_LIMIT"
    _thread.metrics.update(ffi_buffer_bytes=buffers,arena_limit_bytes=limit-buffers)
    began=time.monotonic_ns()
    _thread.phases["packing_ns"]=began-started
    result=library.sparse_frequency_solve(n,offsets,labels,view.count,prior,forbidden,view.m,view.cap,deadline_ns,
                                          limit-buffers,int(mode=="intersection")+2*int(cache_lcv),plan,ct.byref(metrics))
    _thread.phases["native_ns"]=time.monotonic_ns()-began
    _thread.metrics.update({name:getattr(metrics,name) for name,_ in Metrics._fields_})
    answer=list(plan) if result==0 else None
    if time.monotonic_ns()>=deadline_ns: return "UNKNOWN"
    if answer is not None: publish(answer)
    return STATUSES[result]
