"""Crash-conservative budget journal and explicit solver status transport."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, time as clock_time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
STATUS = {"archive-r4": {0: "unknown", 10: "optimum_reported", 20: "unsat_reported", 30: "feasible"},
          "workspace": {0: "unknown", 10: "feasible", 20: "unsat_reported", 30: "optimum_reported"}}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(canonical(value) + b"\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
        d = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def atomic_npz(path, **arrays):
    """Publish bounded numeric arrays atomically; object/pickle payloads are forbidden."""
    import numpy as np
    values={key:np.asarray(value) for key,value in arrays.items()}
    if any(value.dtype.hasobject or value.dtype.kind not in 'biufc' for value in values.values()):
        raise ValueError('numeric pickle-free arrays required')
    if sum(value.nbytes for value in values.values())>16*1024*1024:raise ValueError('numeric trace cap exceeded')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=path.parent,prefix='.pending-')
    try:
        with os.fdopen(fd,'wb') as out:
            np.savez_compressed(out,**values);out.flush();os.fsync(out.fileno())
        os.replace(name,path)
        directory=os.open(path.parent,os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:
        if os.path.exists(name):os.unlink(name)


def raw_ns():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)


def control_state():
    path=ROOT/'.private/control.json'
    return json.loads(path.read_text()).get('state','pause') if path.exists() else 'resume'


class Budget:
    """One owner. Reservations survive crashes and are charged in full on recovery."""
    def __init__(self, state=None):
        self.path = Path(state or ROOT / ".private/budget.json")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = self.path.with_suffix(".lock").open("a+")
        try:fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.lock.close();raise
        self.day = datetime.now(ZoneInfo("America/Chicago")).date().isoformat()
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {"day": self.day, "spent_ns": 0}
        if self.data["day"] > self.day:
            raise RuntimeError("calendar moved backwards; budget cannot reset")
        if self.data["day"] < self.day:
            self.data = {"day": self.day, "spent_ns": 0}
        if "reservation_ns" in self.data:
            self.data["spent_ns"] += self.data.pop("reservation_ns")
            self.data.pop("start_raw_ns", None)
        atomic_json(self.path, self.data)

    @property
    def remaining_ns(self):
        return max(0, 7_200_000_000_000 - self.data["spent_ns"])

    def reserve(self, seconds):
        n = int(seconds * 1e9)
        now=datetime.now(ZoneInfo('America/Chicago'))
        midnight=datetime.combine(now.date()+timedelta(days=1),clock_time(),tzinfo=now.tzinfo)
        if seconds>=midnight.timestamp()-now.timestamp():
            raise RuntimeError('reservation crosses the calendar-day budget boundary')
        if control_state()!='resume':
            raise InterruptedError('campaign is paused or cancelled')
        if n <= 0 or n > self.remaining_ns or "reservation_ns" in self.data:
            raise RuntimeError("daily execution budget unavailable")
        self.data.update(reservation_ns=n, start_raw_ns=raw_ns())
        atomic_json(self.path, self.data)

    def settle(self):
        elapsed = raw_ns() - self.data.pop("start_raw_ns")
        reserved = self.data.pop("reservation_ns")
        self.data["spent_ns"] += elapsed
        self.data["last_overrun_ns"] = max(0, elapsed - reserved)
        atomic_json(self.path, self.data)

    def close(self):
        self.lock.close()


def decode(backend, code):
    try:
        return STATUS[backend][code]
    except KeyError as exc:
        raise ValueError("undocumented backend/status") from exc


def guarded_argv(argv, required=False):
    guard=ROOT/'build/portable/hx1p_exec_guard'
    receipt=guard.parent/'build_identity.json'
    if guard.exists() and receipt.exists():
        expected=json.loads(receipt.read_text()).get('binaries',{}).get(guard.name)
        if expected:
            if hashlib.sha256(guard.read_bytes()).hexdigest()!=expected:raise RuntimeError('corrupted execution guard')
            return [str(guard),*map(str,argv)]
    if required:raise RuntimeError('execution guard is not built and verified')
    return list(map(str,argv))  # Bootstrap of the first guarded build only.


class ProcessFailure(RuntimeError):
    """Retain diagnostics for callers without including arguments or output in repr."""
    def __init__(self,name,code,stdout,stderr):
        super().__init__(f'subprocess failed: {name}, exit {code}')
        self.returncode=code;self.stdout=stdout;self.stderr=stderr


def process_identity(pid):
    try:mask=sorted(os.sched_getaffinity(pid))
    except ProcessLookupError:mask=None
    return {'cpu_affinity_mask':mask,'affinity_observed':mask is not None}


def bounded_process(argv, timeout, input_data=None, process_metadata=None, **kwargs):
    p = subprocess.Popen(guarded_argv(argv), start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    if process_metadata is not None:process_metadata.update(process_identity(p.pid))
    try:
        deadline=time.monotonic()+timeout
        while True:
            if control_state()!='resume':raise InterruptedError('operator stopped campaign')
            remaining=deadline-time.monotonic()
            if remaining<=0:raise subprocess.TimeoutExpired(argv,timeout)
            try:
                stdout, stderr=p.communicate(input=input_data,timeout=min(.1,remaining))
                break
            except subprocess.TimeoutExpired:
                input_data=None
    except BaseException:
        try:os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:pass
        try:
            p.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            try:os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:pass
            p.communicate()
        raise
    if p.returncode:
        raise ProcessFailure(Path(argv[0]).name,p.returncode,stdout,stderr)
    return stdout, stderr


def solve_verified(instance, flags=511, seed=1, propagation_fuel=200000, conflict_fuel=10000,
                   wall_ns=8_000_000, guide=False):
    """Stage a bounded instance on tmpfs and verify its witness in a separate process."""
    source=Path(instance)
    size=source.stat().st_size
    if size<=0 or size>8*1024*1024:raise ValueError('WCNF staging cap is 8 MiB')
    scratch=ram_scratch(size+2*1024*1024)
    with tempfile.TemporaryDirectory(dir=scratch) as temp:
        staged=Path(temp)/'instance.wcnf'
        with source.open('rb') as src,staged.open('xb') as dst:
            # Bound the copy even if another process grows the source file.
            data=src.read(8*1024*1024+1)
            if len(data)>8*1024*1024:raise ValueError('WCNF staging cap exceeded')
            dst.write(data)
        return _solve_staged(staged,flags,seed,propagation_fuel,conflict_fuel,wall_ns,guide)


def ram_scratch(required_bytes):
    if type(required_bytes) is not int or not 0<required_bytes<=16*1024*1024:
        raise ValueError('invalid tmpfs reservation')
    mounts=[line.split() for line in Path('/proc/mounts').read_text().splitlines()]
    if not any(row[1]=='/dev/shm' and row[2]=='tmpfs' for row in mounts):
        raise RuntimeError('tmpfs scratch is required')
    scratch=Path('/dev/shm/hx1p_arena')
    scratch.mkdir(mode=0o700,exist_ok=True)
    if scratch.is_symlink() or scratch.stat().st_uid!=os.getuid():raise RuntimeError('unsafe scratch owner/path')
    scratch.chmod(0o700)
    fs=os.statvfs(scratch)
    if fs.f_bavail*fs.f_frsize<required_bytes:raise RuntimeError('tmpfs quota unavailable')
    return scratch


def _solve_staged(instance,flags,seed,propagation_fuel,conflict_fuel,wall_ns,guide):
    from mission_lab_bridge.build_identity import require_binary
    binary,binary_hash = require_binary('solver_runner')
    metadata={}
    output, _ = bounded_process([str(binary), str(instance), str(flags), str(seed), str(propagation_fuel),
                                str(conflict_fuel), str(wall_ns), str(int(guide))], timeout=5,process_metadata=metadata)
    r = json.loads(output)
    r.update(metadata)
    r["status"] = decode("archive-r4", r["raw_status"])
    r["binary_sha256"] = binary_hash
    if r["status"] in ("feasible", "optimum_reported"):
        if not r["verified"] or not r["model"] or any(x not in "01" for x in r["model"]):
            raise ValueError("invalid witness envelope")
        scratch = ram_scratch(2*1024*1024)
        with tempfile.TemporaryDirectory(dir=scratch) as temp:
            witness = Path(temp)/"witness.log"
            witness.write_text(f"o {r['cost']}\ns SATISFIABLE\nv {r['model']}\n")
            verifier,_=require_binary('hhx_wcnf_verify')
            bounded_process([str(verifier), str(instance), str(witness)], 5)
        r["independent_witness"] = True
    else:
        r["independent_witness"] = False
    return r
