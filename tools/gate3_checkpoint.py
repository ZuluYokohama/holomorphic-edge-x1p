"""Run the live study checkpoint inside an owned pair of Windows Jobs."""

import _winapi
import ctypes as ct
import msvcrt
import os
import sys
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as wt
from pathlib import Path

from jovin.__main__ import authenticate, envelope, write_head
from jovin.evidence import canonical, check_reference, digest, reference, strict_json
from jovin.gate1 import require
from tools.gate3_ledger import scan_events
from tools.gate3_windows import (
    ARM64,
    bind,
    check_win32,
    create_job_child,
    get_current_process,
    in_job,
    kernel,
    make_job,
    pe_machine,
    qpc,
    qpc_frequency,
    require_native,
    resume_thread,
    settle,
)

SLOT = 385
BREAK_CODE = 0x48583349
ENV_TOKEN = "HX1P_GATE3_CONTROLLER_TOKEN"
ACTIVE_SCHEMA = "hhx-edge-x1p.gate3-checkpoint-active.v1"
INTENT_SCHEMA = "hhx-edge-x1p.gate3-checkpoint-intent.v1"
OBSERVATION_SCHEMA = "hhx-edge-x1p.gate3-checkpoint-observation.v1"

get_pid = bind(kernel, "GetProcessId", wt.DWORD, wt.HANDLE)
get_times = bind(kernel, "GetProcessTimes", wt.BOOL, wt.HANDLE, *([ct.POINTER(wt.FILETIME)] * 4))
open_process = bind(kernel, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)


def process_identity(handle):
    pid = get_pid(handle)
    check_win32(pid, "GetProcessId")
    creation, exited, system, user = (wt.FILETIME() for _ in range(4))
    check_win32(
        get_times(handle, ct.byref(creation), ct.byref(exited), ct.byref(system), ct.byref(user)),
        "GetProcessTimes",
    )
    timestamp = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    require(timestamp > 0, "Process creation timestamp unavailable")
    return {"pid": pid, "creation_filetime": timestamp}


def is_member(process, job):
    result = wt.BOOL()
    check_win32(in_job(process, job, ct.byref(result)), "IsProcessInJob")
    return bool(result.value)


def running(handle):
    return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT


def supervisor_token():
    token = os.environ.get(ENV_TOKEN)
    require(token and is_member(get_current_process(), None), "Checkpoint supervisor has no outer Job")
    return token


class OuterWorker:
    def __init__(self, process, job, token):
        self.process = process
        self.job = job
        self.token = token
        self.identity = process_identity(process)

    def poll(self):
        return None if running(self.process) else _winapi.GetExitCodeProcess(self.process)

    def break_supervisor(self):
        if not running(self.process):
            return False
        try:
            _winapi.TerminateProcess(self.process, BREAK_CODE)
        except PermissionError:
            if not running(self.process):
                return False
            raise
        require(
            _winapi.WaitForSingleObject(self.process, 5000) == _winapi.WAIT_OBJECT_0,
            "Owned supervisor did not exit after interruption",
        )
        return _winapi.GetExitCodeProcess(self.process) == BREAK_CODE


@contextmanager
def launch_worker(argv, cwd, token):
    """Assign the suspended supervisor atomically. Only the controller owns this Job handle."""
    require_native()
    command = [str(Path(argv[0]).resolve(strict=True)), *map(os.fspath, argv[1:])]
    require(pe_machine(Path(command[0])) == ARM64, "Study supervisor is not Windows ARM64")
    env = dict(os.environ, **{ENV_TOKEN: token})
    job = make_job()
    child = None
    try:
        with ExitStack() as stack:
            null = stack.enter_context(open(os.devnull, "rb"))
            handles = []
            current = _winapi.GetCurrentProcess()
            for stream in (null, sys.stdout, sys.stderr):
                handle = _winapi.DuplicateHandle(
                    current,
                    msvcrt.get_osfhandle(stream.fileno()),
                    current,
                    0,
                    True,
                    _winapi.DUPLICATE_SAME_ACCESS,
                )
                stack.callback(_winapi.CloseHandle, handle)
                handles.append(handle)
            child = create_job_child(command, cwd, job, handles, env)
        require(is_member(child.process, job), "Supervisor was not assigned to the outer Job")
        worker = OuterWorker(child.process, job, token)
        require(resume_thread(child.thread) == 1, "Could not start the owned supervisor")
        yield worker
    finally:
        try:
            _winapi.CloseHandle(job)
        finally:
            if child is not None:
                try:
                    require(
                        _winapi.WaitForSingleObject(child.process, 5000) == _winapi.WAIT_OBJECT_0,
                        "Owned supervisor survived closing its outer Job",
                    )
                finally:
                    _winapi.CloseHandle(child.thread)
                    _winapi.CloseHandle(child.process)


def authenticated_write(path, body, key, *, flat=False):
    signed = envelope(body, key)
    payload = {**body, "hmac_sha256": signed["hmac_sha256"]} if flat else signed
    write_head(path, canonical(payload) + b"\n", replace=True)


def read_resume(base, key, study):
    path = base / "interrupt-resume.json"
    if not path.exists():
        return None
    payload = strict_json(path.read_bytes())
    check = {
        "body": {k: v for k, v in payload.items() if k != "hmac_sha256"},
        "hmac_sha256": payload["hmac_sha256"],
    }
    observation = authenticate(check, key)
    require(
        observation["schema"] == OBSERVATION_SCHEMA and observation["study"] == study,
        "Checkpoint confirmation belongs to another study",
    )
    return observation


def note_active(base, key, study, trial, attempt):
    """The inner Job owner attests the identities while the native trial is active."""
    token = supervisor_token()
    if not running(trial._process):
        return False
    coordinator = process_identity(trial._process)
    require(is_member(trial._process, trial._job), "Native coordinator is outside its inner Job")
    members = [coordinator]
    for pid in sorted(set(trial.member_pids()) - {coordinator["pid"]}):
        handle = open_process(0x101000, False, pid)
        if handle:
            try:
                if running(handle) and is_member(handle, trial._job):
                    members.append(process_identity(handle))
            finally:
                _winapi.CloseHandle(handle)
    event = {
        "schema": ACTIVE_SCHEMA,
        "study": study,
        "token": token,
        "slot": SLOT,
        "attempt": attempt,
        "supervisor": process_identity(get_current_process()),
        "coordinator": coordinator,
        "members": members,
        "launch_qpc": trial.launch_qpc,
        "observed_qpc": qpc(),
        "qpc_hz": qpc_frequency(),
        "active_start_signaled": True,
        "inner_job_membership": True,
    }
    authenticated_write(base / "interrupt-active.json", event, key)
    return True


def matching_member(identity, job, stack):
    handle = open_process(0x101000, False, identity["pid"])
    if not handle:
        return None
    stack.callback(_winapi.CloseHandle, handle)
    if not running(handle) or process_identity(handle) != identity or not is_member(handle, job):
        return None
    return handle


def active_interruption(base, key, study, worker):
    """Act only on this worker and its live, creation-time-verified Job members."""
    marker = base / "interrupt-active.json"
    if not marker.exists():
        return False
    event = authenticate(strict_json(marker.read_bytes()), key)
    if event["token"] != worker.token or event["supervisor"] != worker.identity:
        return False
    require(
        event["schema"] == ACTIVE_SCHEMA
        and event["study"] == study
        and event["slot"] == SLOT
        and event["active_start_signaled"]
        and event["inner_job_membership"]
        and event["launch_qpc"] < event["observed_qpc"]
        and event["qpc_hz"] == qpc_frequency(),
        "Checkpoint active marker is invalid",
    )
    raw = (base / "trials.jsonl").read_bytes()
    # A worker can finish this attempt while the controller has its previous active marker.
    if not raw.endswith(b"\n"):
        return False
    events, tip = scan_events(raw, key, study)
    current = events[-1]
    if (current["kind"], current["slot"], current["attempt"]) != ("started", SLOT, event["attempt"]):
        return False
    committed = sum(row["kind"] == "committed" for row in events)
    require(
        committed == SLOT - 1 and current["supervisor_pid"] == worker.identity["pid"],
        "Checkpoint active marker disagrees with the authenticated ledger",
    )

    with ExitStack() as stack:
        handles = [(item, matching_member(item, worker.job, stack)) for item in event["members"]]
        observed = [(item, handle) for item, handle in handles if handle]
        if not any(item == event["coordinator"] for item, _ in observed):
            return False
        attempt = base / "trials" / f"{SLOT:03d}-{event['attempt']:02d}"
        intent_path = attempt / "checkpoint-intent.json"
        intent = {
            "schema": INTENT_SCHEMA,
            "study": study,
            "active": event,
            "ledger_tip": tip,
            "completed_before": committed,
            "controller": process_identity(get_current_process()),
            "observed_members": [item for item, _ in observed],
            "intent_qpc": qpc(),
        }
        authenticated_write(intent_path, intent, key)
        coordinator_handle = next(handle for item, handle in observed if item == event["coordinator"])
        if not running(coordinator_handle):
            return False
        break_qpc = qpc()
        if not worker.break_supervisor():
            return False
        signaled = []
        for item, handle in observed:
            require(
                _winapi.WaitForSingleObject(handle, 5000) == _winapi.WAIT_OBJECT_0,
                "An observed descendant did not exit while the outer Job was still open",
            )
            signaled.append(item)
        coordinator_exit = _winapi.GetExitCodeProcess(coordinator_handle)
        stopped_qpc = qpc()
        quiet = settle(1.25)
        observation = {
            "schema": OBSERVATION_SCHEMA,
            "study": study,
            "slot": SLOT,
            "attempt": event["attempt"],
            "intent": reference(intent_path, base),
            "supervisor_pid": worker.identity["pid"],
            "coordinator_pid": event["coordinator"]["pid"],
            "completed_before": committed,
            "supervisor_exit_code": BREAK_CODE,
            "signaled": sorted(item["pid"] for item in signaled),
            "signaled_identities": signaled,
            "coordinator_exit_code": coordinator_exit,
            "break_qpc": break_qpc,
            "stopped_qpc": stopped_qpc,
            "outer_job_open_until_signaled": True,
            "settle_s": 1.25,
            "quiet_interval": quiet,
        }
        authenticated_write(base / "interrupt-resume.json", observation, key, flat=True)
        return True


def validate_resume(base, key, study, events):
    observed = read_resume(base, key, study)
    require(observed is not None, "Missing durable live interruption confirmation")
    intent_path = check_reference(base, observed["intent"])
    intent = authenticate(strict_json(intent_path.read_bytes()), key)
    event = intent["active"]
    identities = observed["signaled_identities"]
    quiet = observed["quiet_interval"]
    offset = next(
        (
            i
            for i, row in enumerate(events)
            if row["kind"] == "started" and (row["slot"], row["attempt"]) == (SLOT, observed["attempt"])
        ),
        None,
    )
    require(
        offset is not None and offset + 2 < len(events),
        "Checkpoint attempt is missing from the durable ledger",
    )
    start_line = (base / "trials.jsonl").read_bytes().splitlines(keepends=True)[offset]
    require(
        intent_path == base / "trials" / f"{SLOT:03d}-{observed['attempt']:02d}" / "checkpoint-intent.json"
        and event["schema"] == ACTIVE_SCHEMA
        and event["study"] == study
        and event["slot"] == SLOT
        and event["active_start_signaled"] is True
        and event["inner_job_membership"] is True
        and intent["schema"] == INTENT_SCHEMA
        and intent["study"] == study
        and intent["ledger_tip"] == digest(start_line)
        and intent["completed_before"] == observed["completed_before"] == SLOT - 1
        and sum(row["kind"] == "committed" for row in events[:offset]) == SLOT - 1
        and observed["slot"] == SLOT
        and event["attempt"] == observed["attempt"]
        and events[offset]["supervisor_pid"] == event["supervisor"]["pid"] == observed["supervisor_pid"]
        and event["coordinator"]["pid"] == observed["coordinator_pid"]
        and event["coordinator"] in identities
        and intent["observed_members"] == identities
        and all(item in event["members"] for item in identities)
        and observed["signaled"] == sorted({item["pid"] for item in identities})
        and observed["supervisor_exit_code"] == BREAK_CODE
        and observed["outer_job_open_until_signaled"] is True
        and type(observed["coordinator_exit_code"]) is int
        and event["launch_qpc"] < event["observed_qpc"] <= intent["intent_qpc"] <= observed["break_qpc"]
        and observed["break_qpc"] <= observed["stopped_qpc"]
        and quiet["qpc_hz"] == event["qpc_hz"]
        and quiet["start_qpc"] >= observed["stopped_qpc"]
        and observed["settle_s"] == quiet["requested_s"] == 1.25
        and quiet["end_qpc"] - quiet["start_qpc"] >= quiet["qpc_hz"] * 1.24
        and events[offset + 1]["kind"] == "interrupted"
        and events[offset + 1]["reason"] == "deliberate live checkpoint"
        and events[offset + 2]["kind"] == "started"
        and events[offset + 2]["slot"] == SLOT
        and events[offset + 2]["attempt"] == observed["attempt"] + 1,
        "Live checkpoint evidence did not replay",
    )
    return observed
