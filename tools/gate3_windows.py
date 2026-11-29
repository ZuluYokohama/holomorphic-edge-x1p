"""Native Windows ARM64 supervision and SYS meter evidence for Gate 3."""

from __future__ import annotations

import _winapi
import argparse
import copy
import ctypes as ct
import hashlib
import json
import math
import msvcrt
import os
import struct
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from ctypes import wintypes as wt
from datetime import UTC, datetime
from pathlib import Path

ARM64 = 0xAA64
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_NO_WINDOW = 0x08000000
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
PROCESS_POWER_THROTTLING = 4
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 1
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_MORE_DATA = 0x800007D2
VALID_PDH_DATA = {0, 1}
PWH_TO_JOULES = 3.6e-9
METER_PHASE_TOLERANCE_S = 1.25
SUSPEND_BIAS_LIMIT_100NS = 1_000_000
EMI_INTERFACE = "45BD8344-7ED6-49CF-A440-C276C933B053"
IOCTL_EMI_GET_VERSION = 0x224000
IOCTL_EMI_GET_METADATA_SIZE = 0x224004
IOCTL_EMI_GET_METADATA = 0x224008
IOCTL_EMI_GET_MEASUREMENT = 0x22400C
EMI_SAMPLE = struct.Struct("<QQ")
EMI_MAX_METADATA = 65536
EMI_MAX_CHANNELS = 1024
EXPECTED_RAILS = ("SYS", "CPU_CLUSTER_0", "CPU_CLUSTER_1", "PSU_USB", "USBC_TOTAL", "_Total")


class BasicLimits(ct.Structure):
    _fields_ = [
        ("process_user_time", ct.c_int64), ("job_user_time", ct.c_int64), ("flags", wt.DWORD),
        ("minimum_working_set", ct.c_size_t), ("maximum_working_set", ct.c_size_t),
        ("active_process_limit", wt.DWORD), ("affinity", ct.c_size_t),
        ("priority_class", wt.DWORD), ("scheduling_class", wt.DWORD),
    ]


class ExtendedLimits(ct.Structure):
    _fields_ = [("basic", BasicLimits), ("io_counters", ct.c_uint64 * 6),
                ("process_memory", ct.c_size_t), ("job_memory", ct.c_size_t),
                ("peak_process_memory", ct.c_size_t), ("peak_job_memory", ct.c_size_t)]


class StartupInfo(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR), ("title", wt.LPWSTR),
        ("x", wt.DWORD), ("y", wt.DWORD), ("x_size", wt.DWORD), ("y_size", wt.DWORD),
        ("x_count_chars", wt.DWORD), ("y_count_chars", wt.DWORD), ("fill_attribute", wt.DWORD),
        ("flags", wt.DWORD), ("show_window", wt.WORD), ("reserved_count", wt.WORD),
        ("reserved_data", ct.c_void_p), ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE),
    ]


class StartupInfoEx(ct.Structure):
    _fields_ = [("startup", StartupInfo), ("attributes", ct.c_void_p)]


class ProcessInfo(ct.Structure):
    _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE), ("pid", wt.DWORD), ("tid", wt.DWORD)]


class PowerStatus(ct.Structure):
    _fields_ = [("ac_line", ct.c_uint8), ("battery_flag", ct.c_uint8), ("battery_percent", ct.c_uint8),
                ("battery_saver", ct.c_uint8), ("battery_seconds", wt.DWORD), ("full_seconds", wt.DWORD)]


class BatteryState(ct.Structure):
    _fields_ = [("ac_line", ct.c_uint8), ("present", ct.c_uint8), ("charging", ct.c_uint8),
                ("discharging", ct.c_uint8), ("reserved", ct.c_uint8 * 4), ("max_capacity", wt.DWORD),
                ("remaining_capacity", wt.DWORD), ("rate", ct.c_int32), ("estimated_seconds", wt.DWORD),
                ("alert_1", wt.DWORD), ("alert_2", wt.DWORD)]


class ProcessorPower(ct.Structure):
    _fields_ = [(field, wt.ULONG) for field in ("number", "max_mhz", "current_mhz", "mhz_limit",
                                               "max_idle_state", "current_idle_state")]


class ProcessThrottling(ct.Structure):
    _fields_ = [("version", wt.ULONG), ("control_mask", wt.ULONG), ("state_mask", wt.ULONG)]


class DeviceInterface(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("guid", ct.c_byte * 16), ("flags", wt.DWORD), ("reserved", ct.c_size_t)]


class PdhRaw(ct.Structure):
    _fields_ = [("status", wt.DWORD), ("timestamp", wt.FILETIME), ("first", ct.c_int64),
                ("second", ct.c_int64), ("count", wt.DWORD)]


class PdhFormatted(ct.Structure):
    _fields_ = [("status", wt.DWORD), ("double_value", ct.c_double)]


def bind(dll, name, result, *parameters):
    function = getattr(dll, name)
    function.argtypes = parameters
    function.restype = result
    return function


kernel = ct.WinDLL("kernel32", use_last_error=True)
realtime = ct.WinDLL("api-ms-win-core-realtime-l1-1-0", use_last_error=True)
pdh = ct.WinDLL("pdh", use_last_error=True)
powrprof = ct.WinDLL("powrprof", use_last_error=True)
setupapi = ct.WinDLL("setupapi", use_last_error=True)

is_wow64 = bind(kernel, "IsWow64Process2", wt.BOOL, wt.HANDLE, ct.POINTER(wt.USHORT), ct.POINTER(wt.USHORT))
get_current_process = bind(kernel, "GetCurrentProcess", wt.HANDLE)
create_job = bind(kernel, "CreateJobObjectW", wt.HANDLE, ct.c_void_p, wt.LPCWSTR)
job_set = bind(kernel, "SetInformationJobObject", wt.BOOL, wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
job_get = bind(kernel, "QueryInformationJobObject", wt.BOOL, wt.HANDLE, ct.c_int, ct.c_void_p,
               wt.DWORD, ct.POINTER(wt.DWORD))
in_job = bind(kernel, "IsProcessInJob", wt.BOOL, wt.HANDLE, wt.HANDLE, ct.POINTER(wt.BOOL))
terminate_job = bind(kernel, "TerminateJobObject", wt.BOOL, wt.HANDLE, wt.UINT)
attributes_init = bind(kernel, "InitializeProcThreadAttributeList", wt.BOOL, ct.c_void_p, wt.DWORD,
                       wt.DWORD, ct.POINTER(ct.c_size_t))
attributes_add = bind(kernel, "UpdateProcThreadAttribute", wt.BOOL, ct.c_void_p, wt.DWORD, ct.c_size_t,
                      ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_void_p)
attributes_delete = bind(kernel, "DeleteProcThreadAttributeList", None, ct.c_void_p)
create_process = bind(kernel, "CreateProcessW", wt.BOOL, wt.LPCWSTR, wt.LPWSTR, ct.c_void_p, ct.c_void_p,
                      wt.BOOL, wt.DWORD, ct.c_void_p, wt.LPCWSTR, ct.POINTER(StartupInfo), ct.POINTER(ProcessInfo))
resume_thread = bind(kernel, "ResumeThread", wt.DWORD, wt.HANDLE)
set_process_information = bind(kernel, "SetProcessInformation", wt.BOOL, wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
get_process_information = bind(kernel, "GetProcessInformation", wt.BOOL, wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
read_qpc = bind(kernel, "QueryPerformanceCounter", wt.BOOL, ct.POINTER(ct.c_int64))
read_qpf = bind(kernel, "QueryPerformanceFrequency", wt.BOOL, ct.POINTER(ct.c_int64))
read_utc_filetime = bind(kernel, "GetSystemTimePreciseAsFileTime", None, ct.POINTER(wt.FILETIME))
thread_execution_state = bind(kernel, "SetThreadExecutionState", wt.DWORD, wt.DWORD)
power_status = bind(kernel, "GetSystemPowerStatus", wt.BOOL, ct.POINTER(PowerStatus))
read_interrupt_time = bind(realtime, "QueryInterruptTimePrecise", None, ct.POINTER(ct.c_uint64))
read_unbiased_time = bind(realtime, "QueryUnbiasedInterruptTimePrecise", None, ct.POINTER(ct.c_uint64))
read_processor_groups = bind(kernel, "GetActiveProcessorGroupCount", wt.WORD)
read_processors = bind(kernel, "GetActiveProcessorCount", wt.DWORD, wt.WORD)
power_information = bind(powrprof, "CallNtPowerInformation", wt.LONG, ct.c_int, ct.c_void_p, wt.ULONG,
                         ct.c_void_p, wt.ULONG)
device_sets_get = bind(setupapi, "SetupDiGetClassDevsW", wt.HANDLE, ct.c_void_p, wt.LPCWSTR, wt.HWND, wt.DWORD)
device_sets_close = bind(setupapi, "SetupDiDestroyDeviceInfoList", wt.BOOL, wt.HANDLE)
device_enumerate = bind(setupapi, "SetupDiEnumDeviceInterfaces", wt.BOOL, wt.HANDLE, ct.c_void_p, ct.c_void_p,
                        wt.DWORD, ct.POINTER(DeviceInterface))
device_detail = bind(setupapi, "SetupDiGetDeviceInterfaceDetailW", wt.BOOL, wt.HANDLE,
                     ct.POINTER(DeviceInterface), ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD), ct.c_void_p)
open_device = bind(kernel, "CreateFileW", wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p,
                   wt.DWORD, wt.DWORD, wt.HANDLE)
device_control = bind(kernel, "DeviceIoControl", wt.BOOL, wt.HANDLE, wt.DWORD, ct.c_void_p, wt.DWORD,
                      ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD), ct.c_void_p)
pdh_open = bind(pdh, "PdhOpenQueryW", wt.LONG, wt.LPCWSTR, ct.c_size_t, ct.POINTER(wt.HANDLE))
pdh_add = bind(pdh, "PdhAddEnglishCounterW", wt.LONG, wt.HANDLE, wt.LPCWSTR, ct.c_size_t, ct.POINTER(wt.HANDLE))
pdh_collect = bind(pdh, "PdhCollectQueryDataWithTime", wt.LONG, wt.HANDLE, ct.POINTER(ct.c_int64))
pdh_raw = bind(pdh, "PdhGetRawCounterValue", wt.LONG, wt.HANDLE, ct.POINTER(wt.DWORD), ct.POINTER(PdhRaw))
pdh_format = bind(pdh, "PdhGetFormattedCounterValue", wt.LONG, wt.HANDLE, wt.DWORD, ct.POINTER(wt.DWORD),
                  ct.POINTER(PdhFormatted))
pdh_close = bind(pdh, "PdhCloseQuery", wt.LONG, wt.HANDLE)
pdh_expand = bind(pdh, "PdhExpandWildCardPathW", wt.LONG, wt.LPCWSTR, wt.LPCWSTR, wt.LPWSTR,
                  ct.POINTER(wt.DWORD), wt.DWORD)


def check_win32(ok, operation):
    if not ok:
        error = ct.get_last_error()
        raise OSError(error, f"{operation}: {ct.FormatError(error).strip()}")


def windows_identity():
    process = wt.USHORT()
    native = wt.USHORT()
    check_win32(is_wow64(get_current_process(), ct.byref(process), ct.byref(native)), "IsWow64Process2")
    return {"process_machine": process.value, "native_machine": native.value,
            "native_arm64": process.value == 0 and native.value == ARM64}


def require_native():
    identity = windows_identity()
    if not identity["native_arm64"]:
        raise RuntimeError(f"A native Windows ARM64 interpreter is required: {identity}")
    return identity


def qpc():
    ticks = ct.c_int64()
    check_win32(read_qpc(ct.byref(ticks)), "QueryPerformanceCounter")
    return ticks.value


def qpc_frequency():
    frequency = ct.c_int64()
    check_win32(read_qpf(ct.byref(frequency)), "QueryPerformanceFrequency")
    return frequency.value


@contextmanager
def execution_state():
    """Prevent idle system sleep on the calling thread until context exit."""
    require_native()
    previous = thread_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    check_win32(previous, "SetThreadExecutionState")
    evidence = {"previous_flags": previous, "requested_flags": ES_CONTINUOUS | ES_SYSTEM_REQUIRED,
                "restored": False}
    try:
        yield evidence
    finally:
        check_win32(thread_execution_state(previous | ES_CONTINUOUS), "Restore thread execution state")
        evidence["restored"] = True


def settle(seconds=1.25):
    """Quiet time measured separately from trial release and solver latency."""
    if not math.isfinite(seconds) or not 0 <= seconds <= 60:
        raise ValueError("Invalid settle duration")
    start = qpc()
    time.sleep(seconds)
    end = qpc()
    frequency = qpc_frequency()
    return {"requested_s": seconds, "start_qpc": start, "end_qpc": end,
            "qpc_hz": frequency, "elapsed_s": (end - start) / frequency}


def pe_machine(path):
    with Path(path).open("rb") as file:
        header = file.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ValueError("Trial executable is missing the PE DOS header")
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        if offset < 64 or offset > 1024 * 1024:
            raise ValueError("Trial executable has an invalid PE header offset")
        file.seek(offset)
        signature = file.read(6)
        if len(signature) != 6 or signature[:4] != b"PE\0\0":
            raise ValueError("Trial executable is missing the PE signature")
        return struct.unpack_from("<H", signature, 4)[0]


class NativeTrial:
    def __init__(self, process, job, pid, launch_qpc, qos):
        self._process = process
        self._job = job
        self.pid = pid
        self.launch_qpc = launch_qpc
        self.qos = qos

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def poll(self):
        if self._process is None:
            raise RuntimeError("Trial is closed")
        if _winapi.WaitForSingleObject(self._process, 0) == _winapi.WAIT_TIMEOUT:
            return None
        return _winapi.GetExitCodeProcess(self._process)

    def wait(self, timeout_s=None):
        if self._process is None:
            raise RuntimeError("Trial is closed")
        if timeout_s is None:
            millis = _winapi.INFINITE
        elif not math.isfinite(timeout_s) or not 0 <= timeout_s < 4_294_967:
            raise ValueError("Invalid wait timeout")
        else:
            millis = math.ceil(timeout_s * 1000)
        if _winapi.WaitForSingleObject(self._process, millis) == _winapi.WAIT_TIMEOUT:
            raise TimeoutError(f"Native trial {self.pid} exceeded its wait interval")
        return _winapi.GetExitCodeProcess(self._process)

    def terminate(self, exit_code=1):
        if self._job is None:
            raise RuntimeError("Trial is closed")
        check_win32(terminate_job(self._job, exit_code), "TerminateJobObject")
        return self.wait(5.0)

    def member_pids(self):
        """Snapshot the operating system's current process IDs in this Job."""
        if self._job is None:
            raise RuntimeError("Trial is closed")
        for capacity in (16, 64, 256, 1024):
            size = 2 * ct.sizeof(wt.DWORD) + capacity * ct.sizeof(ct.c_size_t)
            buffer = ct.create_string_buffer(size)
            if job_get(self._job, JOB_OBJECT_BASIC_PROCESS_ID_LIST, buffer, size, None):
                assigned, listed = struct.unpack_from("<II", buffer)
                if listed <= capacity and listed == assigned:
                    return list(struct.unpack_from(f"<{listed}Q", buffer, 8))
            elif ct.get_last_error() != 234:
                check_win32(False, "Query Job process IDs")
        raise RuntimeError("Job process list exceeded its evidence limit")

    def close(self):
        if self._job is None:
            return
        try:
            _winapi.CloseHandle(self._job)
        finally:
            self._job = None
            try:
                self.wait(5.0)
            finally:
                _winapi.CloseHandle(self._process)
                self._process = None


def make_job():
    job = create_job(None, None)
    check_win32(job, "CreateJobObjectW")
    try:
        limits = ExtendedLimits()
        limits.basic.flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        check_win32(job_set(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ct.byref(limits), ct.sizeof(limits)),
                    "SetInformationJobObject")
        observed = ExtendedLimits()
        check_win32(job_get(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ct.byref(observed), ct.sizeof(observed), None),
                    "QueryInformationJobObject")
        if observed.basic.flags & JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0:
            raise RuntimeError("Job does not retain kill-on-close")
        return job
    except BaseException:
        _winapi.CloseHandle(job)
        raise


def environment_block(env):
    if env is None:
        return None
    pairs = []
    for key, value in sorted(env.items(), key=lambda item: item[0].casefold()):
        if not key or "=" in key or "\0" in key or "\0" in value:
            raise ValueError("Invalid Windows environment entry")
        pairs.append(f"{key}={value}")
    return ct.create_unicode_buffer("\0".join(pairs) + "\0\0")


def create_job_child(argv, cwd, job, handles, env):
    size = ct.c_size_t()
    if attributes_init(None, 2, 0, ct.byref(size)) or ct.get_last_error() != 122 or not size.value:
        raise RuntimeError("Cannot size Windows process-attribute list")
    attributes = ct.create_string_buffer(size.value)
    check_win32(attributes_init(attributes, 2, 0, ct.byref(size)), "InitializeProcThreadAttributeList")
    try:
        jobs = (wt.HANDLE * 1)(job)
        stdio = (wt.HANDLE * 3)(*handles)
        check_win32(attributes_add(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST, jobs, ct.sizeof(jobs), None, None),
                    "PROC_THREAD_ATTRIBUTE_JOB_LIST")
        check_win32(attributes_add(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, stdio, ct.sizeof(stdio), None, None),
                    "PROC_THREAD_ATTRIBUTE_HANDLE_LIST")
        info = StartupInfoEx()
        info.startup.size = ct.sizeof(info)
        info.startup.flags = subprocess.STARTF_USESTDHANDLES
        info.startup.stdin, info.startup.stdout, info.startup.stderr = handles
        info.attributes = ct.addressof(attributes)
        child = ProcessInfo()
        command = ct.create_unicode_buffer(subprocess.list2cmdline(argv))
        block = environment_block(env)
        flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW
        check_win32(create_process(argv[0], command, None, None, True, flags, block, str(cwd),
                                  ct.byref(info.startup), ct.byref(child)), "CreateProcessW with atomic Job assignment")
        return child
    finally:
        attributes_delete(attributes)


def configure_qos(process, eco_qos):
    speed = PROCESS_POWER_THROTTLING_EXECUTION_SPEED
    setting = ProcessThrottling(1, speed, speed if eco_qos else 0)
    check_win32(set_process_information(process, PROCESS_POWER_THROTTLING, ct.byref(setting), ct.sizeof(setting)),
                "SetProcessInformation(ProcessPowerThrottling)")
    observed = ProcessThrottling(1, 0, 0)
    check_win32(get_process_information(process, PROCESS_POWER_THROTTLING, ct.byref(observed), ct.sizeof(observed)),
                "GetProcessInformation(ProcessPowerThrottling)")
    controlled = bool(observed.control_mask & speed)
    enabled = bool(observed.state_mask & speed)
    verified = observed.version == 1 and controlled and enabled == eco_qos
    if not verified:
        raise RuntimeError("Windows process power throttling did not retain the requested execution-speed policy")
    return {"requested_eco_qos": eco_qos, "version": observed.version, "control_mask": observed.control_mask,
            "state_mask": observed.state_mask, "execution_speed_controlled": controlled,
            "eco_qos_enabled": enabled, "verified": verified}


def launch_trial(argv: Sequence[str | os.PathLike], *, cwd: Path, stdout_path: Path, stderr_path: Path,
                 env: Mapping[str, str] | None = None, eco_qos: bool = False) -> NativeTrial:
    """Launch the native executable suspended inside a non-inheritable kill-on-close Job."""
    require_native()
    if not argv:
        raise ValueError("A native trial executable is required")
    if not isinstance(eco_qos, bool):
        raise TypeError("The EcoQoS request must be a boolean")
    path = Path(argv[0]).resolve(strict=True)
    if pe_machine(path) != ARM64:
        raise ValueError("Trial executable is not Windows ARM64")
    command = [str(path), *map(os.fspath, argv[1:])]
    cwd = Path(cwd).resolve(strict=True)
    job = make_job()
    child = None
    try:
        with (open(os.devnull, "rb") as null_input, Path(stdout_path).open("xb") as stdout,
              Path(stderr_path).open("xb") as stderr):
            handles = []
            try:
                current = _winapi.GetCurrentProcess()
                for stream in (null_input, stdout, stderr):
                    handles.append(_winapi.DuplicateHandle(current, msvcrt.get_osfhandle(stream.fileno()), current,
                                                          0, True, _winapi.DUPLICATE_SAME_ACCESS))
                child = create_job_child(command, cwd, job, handles, env)
            finally:
                for handle in handles:
                    _winapi.CloseHandle(handle)
        member = wt.BOOL()
        check_win32(in_job(child.process, job, ct.byref(member)), "IsProcessInJob")
        if not member.value:
            raise RuntimeError("Windows did not assign the suspended child to its Job")
        qos = configure_qos(child.process, eco_qos)
        launch_qpc = qpc()
        previous_suspend_count = resume_thread(child.thread)
        check_win32(previous_suspend_count != 0xFFFFFFFF, "ResumeThread")
        if previous_suspend_count != 1:
            raise RuntimeError("Unexpected initial suspension count for native trial")
        return NativeTrial(child.process, job, child.pid, launch_qpc, qos)
    except BaseException:
        _winapi.CloseHandle(job)
        if child:
            try:
                if _winapi.WaitForSingleObject(child.process, 5000) == _winapi.WAIT_TIMEOUT:
                    _winapi.TerminateProcess(child.process, 1)
                    _winapi.WaitForSingleObject(child.process, 5000)
            finally:
                _winapi.CloseHandle(child.process)
        raise
    finally:
        if child:
            _winapi.CloseHandle(child.thread)


def system_sample():
    status = PowerStatus()
    ok = bool(power_status(ct.byref(status)))
    unbiased = ct.c_uint64()
    interrupt = ct.c_uint64()
    read_unbiased_time(ct.byref(unbiased))
    read_interrupt_time(ct.byref(interrupt))
    battery = BatteryState()
    battery_rc = power_information(5, None, 0, ct.byref(battery), ct.sizeof(battery)) & 0xFFFFFFFF
    return {
        "ac_line_status": status.ac_line if ok else None,
        "ac_connected": bool(status.ac_line) if ok and status.ac_line in (0, 1) else None,
        "battery_percent": status.battery_percent if ok and status.battery_percent <= 100 else None,
        "interrupt_time_100ns": interrupt.value, "unbiased_interrupt_time_100ns": unbiased.value,
        "suspend_bias_100ns": interrupt.value - unbiased.value,
        "battery": {
            "status": battery_rc, "present": bool(battery.present) if battery_rc == 0 else None,
            "charging": bool(battery.charging) if battery_rc == 0 else None,
            "discharging": bool(battery.discharging) if battery_rc == 0 else None,
            "remaining_mwh": battery.remaining_capacity if battery_rc == 0 and battery.present else None,
            "rate_mw": battery.rate if battery_rc == 0 and battery.present and battery.rate != -0x80000000 else None,
        },
    }


def processor_context():
    cpus = read_processors(0xffff)
    if not 0 < cpus <= 4096:
        return {"status": None, "processors": []}
    processor_states = (ProcessorPower * cpus)()
    rc = power_information(11, None, 0, ct.byref(processor_states), ct.sizeof(processor_states)) & 0xFFFFFFFF
    return {"status": rc, "processors": [{field: getattr(row, field) for field, _ in row._fields_}
                                         for row in processor_states] if rc == 0 else []}


def discover_emi_rails():
    path = r"\Energy Meter(*)\*"
    count = wt.DWORD()
    rc = pdh_expand(None, path, None, ct.byref(count), 0) & 0xFFFFFFFF
    if rc != PDH_MORE_DATA or not 0 < count.value <= 65536:
        return {"status": rc, "rails": {}}
    buffer = ct.create_unicode_buffer(count.value)
    rc = pdh_expand(None, path, buffer, ct.byref(count), 0) & 0xFFFFFFFF
    rails = {}
    if rc == 0:
        for entry in ct.wstring_at(buffer, count.value).split("\0"):
            parts = entry.rsplit("\\", 2)
            if len(parts) >= 2 and parts[-2].casefold().startswith("energy meter(") and parts[-2].endswith(")"):
                rail = parts[-2][len("Energy Meter("):-1]
                rails.setdefault(rail, []).append(parts[-1])
    return {"status": rc, "rails": rails}


def ioctl_emi(handle, code, capacity):
    output = ct.create_string_buffer(capacity)
    used = wt.DWORD()
    if not device_control(handle, code, None, 0, output, capacity, ct.byref(used), None):
        return ct.get_last_error(), b""
    if used.value > capacity:
        raise ValueError("EMI driver returned an invalid byte count")
    return 0, output.raw[:used.value]


def emi_name(raw):
    if len(raw) < 2 or len(raw) % 2:
        raise ValueError("Invalid EMI name byte length")
    name, separator, _ = raw.decode("utf-16-le").partition("\0")
    if not separator:
        raise ValueError("EMI name has no UTF-16 terminator")
    return name


def emi_channel(unit, name):
    if unit != 0:
        raise ValueError(f"Unsupported EMI measurement unit: {unit}")
    return {"name": emi_name(name), "energy_unit": "pWh", "time_unit": "100ns"}


def parse_emi_metadata(version, raw):
    if version == 1:
        if len(raw) < 72:
            raise ValueError("Short EMI v1 metadata")
        unit, oem, model, revision, name_bytes = struct.unpack_from("<I32s32sHH", raw)
        if 72 + name_bytes > len(raw):
            raise ValueError("EMI v1 channel name overflows metadata")
        channels = [emi_channel(unit, raw[72:72 + name_bytes])]
    elif version == 2:
        if len(raw) < 68:
            raise ValueError("Short EMI v2 metadata")
        oem, model, revision, count = struct.unpack_from("<32s32sHH", raw)
        if not 0 < count <= EMI_MAX_CHANNELS:
            raise ValueError("Invalid EMI v2 channel count")
        channels = []
        position = 68
        for _ in range(count):
            if position + 6 > len(raw):
                raise ValueError("Short EMI v2 channel header")
            unit, name_bytes = struct.unpack_from("<IH", raw, position)
            end = position + 6 + name_bytes
            if end > len(raw):
                raise ValueError("EMI v2 channel name overflows metadata")
            channels.append(emi_channel(unit, raw[position + 6:end]))
            position = end
    else:
        raise ValueError(f"Unsupported EMI version: {version}")
    return {"hardware_oem": emi_name(oem), "hardware_model": emi_name(model), "hardware_revision": revision,
            "channels": channels}


def parse_emi_measurement(channels, raw):
    if len(raw) != EMI_SAMPLE.size * len(channels):
        raise ValueError("EMI measurement byte count differs from channel metadata")
    return [{**channel, "absolute_energy_pwh": energy, "absolute_time_100ns": ticks}
            for channel, (energy, ticks) in zip(channels, EMI_SAMPLE.iter_unpack(raw), strict=True)]


def read_emi_metadata(handle, evidence):
    rc, version = ioctl_emi(handle, IOCTL_EMI_GET_VERSION, 2)
    evidence["version_ioctl_status"] = rc
    if rc:
        return None
    if len(version) != 2:
        raise ValueError("Invalid EMI version byte count")
    evidence["version"], = struct.unpack("<H", version)
    if evidence["version"] not in (1, 2):
        raise ValueError("Unsupported EMI version")
    rc, raw_size = ioctl_emi(handle, IOCTL_EMI_GET_METADATA_SIZE, 4)
    evidence["metadata_size_ioctl_status"] = rc
    if rc:
        return None
    if len(raw_size) != 4:
        raise ValueError("Invalid EMI metadata-size byte count")
    size, = struct.unpack("<I", raw_size)
    evidence["metadata_size_bytes"] = size
    if not 0 < size <= EMI_MAX_METADATA:
        raise ValueError("EMI metadata size exceeds its bounds")
    rc, raw = ioctl_emi(handle, IOCTL_EMI_GET_METADATA, size)
    evidence["metadata_ioctl_status"] = rc
    if rc:
        return None
    evidence["metadata_returned_bytes"] = len(raw)
    return parse_emi_metadata(evidence["version"], raw)


def open_direct_emi(meters):
    identifier = ct.create_string_buffer(uuid.UUID(EMI_INTERFACE).bytes_le)
    devices = device_sets_get(identifier, None, None, 0x12)
    invalid = ct.c_void_p(-1).value
    evidence = {"interface_class": EMI_INTERFACE, "enumeration_status": 0, "interfaces": []}
    if devices == invalid or not devices:
        evidence["enumeration_status"] = ct.get_last_error()
        return evidence
    try:
        for index in range(32):
            interface = DeviceInterface()
            interface.size = ct.sizeof(interface)
            if not device_enumerate(devices, None, identifier, index, ct.byref(interface)):
                error = ct.get_last_error()
                evidence["enumeration_status"] = 0 if error == 259 else error
                break
            line = {"index": index, "open_status": None, "version_ioctl_status": None, "version": None,
                    "metadata_size_ioctl_status": None, "metadata_ioctl_status": None, "metadata": None}
            evidence["interfaces"].append(line)
            size = wt.DWORD()
            device_detail(devices, ct.byref(interface), None, 0, ct.byref(size), None)
            if ct.get_last_error() != 122 or not 8 <= size.value <= 65536:
                line["detail_status"] = ct.get_last_error()
                continue
            detail = ct.create_string_buffer(size.value)
            struct.pack_into("<I", detail, 0, 8)
            if not device_detail(devices, ct.byref(interface), detail, size.value, None, None):
                line["detail_status"] = ct.get_last_error()
                continue
            path = ct.wstring_at(ct.addressof(detail) + 4, (size.value - 4) // 2).split("\0", 1)[0]
            meter = open_device(path, 0x80000000, 3, None, 3, 0, None)
            if meter == invalid or not meter:
                line["open_status"] = ct.get_last_error()
                continue
            try:
                line["open_status"] = 0
                line["metadata"] = read_emi_metadata(meter, line)
                if line["metadata"]:
                    meters.append((index, meter, line["metadata"]["channels"]))
                    meter = None
            except ValueError as error:
                line["metadata_error"] = str(error)
            finally:
                if meter:
                    _winapi.CloseHandle(meter)
        else:
            evidence["enumeration_status"] = "interface_limit"
    finally:
        check_win32(device_sets_close(devices), "SetupDiDestroyDeviceInfoList")
    return evidence


class DirectEmi:
    """Enumerate EMI once and retain handles for bounded reads on each sample."""

    def __init__(self):
        self.meters = []
        self.session_id = uuid.uuid4().hex
        self.sequence = 0
        self.frequency = qpc_frequency()
        try:
            self.inventory = open_direct_emi(self.meters)
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def sample(self):
        self.sequence += 1
        readings = []
        for index, handle, channels in self.meters:
            before = qpc()
            rc, raw = ioctl_emi(handle, IOCTL_EMI_GET_MEASUREMENT, EMI_SAMPLE.size * len(channels))
            after = qpc()
            entry = {"index": index, "measure_ioctl_status": rc, "qpc_before": before, "qpc_after": after,
                     "bytes_returned": len(raw), "channels": []}
            if rc == 0:
                try:
                    entry["channels"] = parse_emi_measurement(channels, raw)
                except ValueError as error:
                    entry["measurement_error"] = str(error)
            readings.append(entry)
        return {"schema": "hhx.gate3.direct-emi-sample.v1", "session_id": self.session_id,
                "sequence": self.sequence, "qpc_hz": self.frequency,
                "available": any(row["channels"] for row in readings), "devices": readings}

    def close(self):
        while self.meters:
            _, handle, _ = self.meters.pop()
            _winapi.CloseHandle(handle)


def direct_emi_inventory():
    with DirectEmi() as direct:
        return direct.inventory


def evaluate_direct_energy(start, end):
    """Compare paired `sample()['direct_emi']` records from one handle session."""
    result = {"schema": "hhx.gate3.direct-emi-interval.v1", "available": False, "reason": "no_measurements",
              "units": {"energy": "pWh", "meter_time": "100ns", "power": "mW", "energy_j": "J"},
              "devices": []}
    frequency = start["qpc_hz"]
    if (frequency <= 0 or end["qpc_hz"] != frequency or start["session_id"] != end["session_id"] or
            end["sequence"] <= start["sequence"]):
        result["reason"] = "direct_emi_session_discontinuity"
        return result
    last_by_index = {device["index"]: device for device in end["devices"]}
    for first in start["devices"]:
        last = last_by_index.get(first["index"])
        device = {"index": first["index"], "qpc_elapsed_s": None, "channels": [], "reason": "measurement_unavailable"}
        result["devices"].append(device)
        if (last is None or first["measure_ioctl_status"] != 0 or last["measure_ioctl_status"] != 0 or
                not first["channels"] or len(first["channels"]) != len(last["channels"])):
            continue
        qpc_elapsed = ((last["qpc_before"] + last["qpc_after"]) - (first["qpc_before"] + first["qpc_after"])) / (
            2 * frequency)
        device["qpc_elapsed_s"] = qpc_elapsed
        if qpc_elapsed <= 0:
            device["reason"] = "qpc_discontinuity"
            continue
        device["reason"] = None
        for index, (left, right) in enumerate(zip(first["channels"], last["channels"], strict=True)):
            channel = {"index": index, "name": left["name"], "available": False, "energy_j": None,
                       "average_power_mw": None, "delta_energy_pwh": None, "delta_time_100ns": None,
                       "meter_qpc_coverage_ratio": None, "reason": "channel_metadata_changed"}
            device["channels"].append(channel)
            keys = ("name", "energy_unit", "time_unit")
            if tuple(left[k] for k in keys) != (right["name"], "pWh", "100ns") or (
                    right["energy_unit"], right["time_unit"]) != ("pWh", "100ns"):
                continue
            d_energy = right["absolute_energy_pwh"] - left["absolute_energy_pwh"]
            d_time = right["absolute_time_100ns"] - left["absolute_time_100ns"]
            channel.update(delta_energy_pwh=d_energy, delta_time_100ns=d_time)
            if d_energy < 0 or d_time < 0:
                channel["reason"] = "meter_reset_or_wrap"
            elif d_energy == 0 or d_time == 0:
                channel["reason"] = "meter_stale_or_no_full_tick"
            else:
                seconds = d_time * 1e-7
                channel["meter_qpc_coverage_ratio"] = seconds / qpc_elapsed
                if abs(seconds - qpc_elapsed) > METER_PHASE_TOLERANCE_S:
                    channel["reason"] = "meter_clock_disagreement"
                    continue
                channel.update(available=True, energy_j=d_energy * PWH_TO_JOULES,
                               average_power_mw=d_energy * 36.0 / d_time, reason=None)
                result.update(available=True, reason=None)
        if not any(channel["available"] for channel in device["channels"]):
            device["reason"] = "no_usable_channel_delta"
            if result["reason"] == "no_measurements":
                result["reason"] = device["reason"]
    return result


class WindowsTelemetry:
    def __init__(self, *, context_counters=True):
        require_native()
        self.query = wt.HANDLE()
        result = pdh_open(None, 0, ct.byref(self.query)) & 0xFFFFFFFF
        if result:
            raise OSError(f"PdhOpenQueryW: 0x{result:08x}")
        self.query_id = uuid.uuid4().hex
        self.sequence = 0
        self.frequency = qpc_frequency()
        self.add_results = {}
        self.rail_inventory = discover_emi_rails()
        self.context_counters = context_counters
        self._direct_emi = None
        self.clocks = self.thermal = {}
        try:
            self._direct_emi = DirectEmi()
            names = dict.fromkeys((*EXPECTED_RAILS, *self.rail_inventory["rails"]))
            self.rails = {rail: {name: self._add(rf"\Energy Meter({rail})\{name.title()}")
                          for name in ("energy", "time", "power")} for rail in names}
            if context_counters:
                self.clocks = {
                    f"{group},{cpu}": {
                        "actual_frequency_mhz": self._add(rf"\Processor Information({group},{cpu})\Actual Frequency"),
                        "processor_frequency_mhz": self._add(rf"\Processor Information({group},{cpu})\Processor Frequency"),
                        "performance_limit_flags": self._add(rf"\Processor Information({group},{cpu})\Performance Limit Flags"),
                    }
                    for group in range(read_processor_groups()) for cpu in range(read_processors(group))
                }
                self.clocks["_Total"] = {"processor_performance_percent": self._add(
                    r"\Processor Information(_Total)\% Processor Performance")}
                self.thermal = {
                    zone: {
                        "temperature_deci_kelvin": self._add(rf"\Thermal Zone Information({zone})\High Precision Temperature"),
                        "throttle_reasons": self._add(rf"\Thermal Zone Information({zone})\Throttle Reasons"),
                        "passive_limit_percent": self._add(rf"\Thermal Zone Information({zone})\% Passive Limit"),
                    }
                    for zone in (r"\_SB.TZ0", r"\_SB.TZ1", r"\_SB.TZ11")
                }
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @property
    def direct_emi_inventory(self):
        return self._direct_emi.inventory

    def _add(self, path):
        handle = wt.HANDLE()
        result = pdh_add(self.query, path, 0, ct.byref(handle)) & 0xFFFFFFFF
        self.add_results[path] = result
        return handle if not result else None

    @staticmethod
    def _read(handle, *, formatted=False, nocap=False):
        if handle is None:
            return None
        counter_type = wt.DWORD()
        raw = PdhRaw()
        rc = pdh_raw(handle, ct.byref(counter_type), ct.byref(raw)) & 0xFFFFFFFF
        row = {"read_status": rc, "status": raw.status if rc == 0 else None, "counter_type": counter_type.value,
               "first_value": raw.first if rc == 0 else None, "second_value": raw.second if rc == 0 else None,
               "filetime": (raw.timestamp.dwHighDateTime << 32) | raw.timestamp.dwLowDateTime if rc == 0 else None,
               "count": raw.count if rc == 0 else None}
        if formatted:
            value = PdhFormatted()
            flags = PDH_FMT_DOUBLE | (PDH_FMT_NOCAP100 if nocap else 0)
            rc = pdh_format(handle, flags, ct.byref(counter_type), ct.byref(value)) & 0xFFFFFFFF
            row["formatted_read_status"] = rc
            row["formatted_status"] = value.status
            row["formatted_value"] = (value.double_value if not rc and value.status in VALID_PDH_DATA and
                                      math.isfinite(value.double_value) else None)
        return row

    def sample(self):
        stamp = ct.c_int64()
        wall = wt.FILETIME()
        before = qpc()
        read_utc_filetime(ct.byref(wall))
        status = pdh_collect(self.query, ct.byref(stamp)) & 0xFFFFFFFF
        after = qpc()
        self.sequence += 1
        rails = {rail: {key: self._read(handle, formatted=key == "power") for key, handle in counters.items()}
                 for rail, counters in self.rails.items()}
        system = system_sample()
        if self.context_counters:
            system["nt_processor_information"] = processor_context()
        return {
            "schema": "hhx.gate3.windows-snapshot.v1", "query_id": self.query_id, "sequence": self.sequence,
            "qpc_before": before, "qpc_after": after, "qpc_hz": self.frequency, "pdh_filetime": stamp.value,
            "utc_filetime": wall.dwHighDateTime << 32 | wall.dwLowDateTime,
            "emi": {"collect_status": status, **rails["SYS"]}, "emi_rails": rails, "system": system,
            "direct_emi": self._direct_emi.sample(),
            "clocks": {core: {metric: self._read(handle, formatted=metric in ("actual_frequency_mhz",
                               "processor_performance_percent"), nocap=metric == "processor_performance_percent")
                               for metric, handle in counters.items()} for core, counters in self.clocks.items()},
            "thermal": {zone: {metric: self._read(handle) for metric, handle in counters.items()}
                        for zone, counters in self.thermal.items()},
        }

    def close(self):
        try:
            if self._direct_emi is not None:
                self._direct_emi.close()
        finally:
            if self.query.value:
                result = pdh_close(self.query) & 0xFFFFFFFF
                self.query = wt.HANDLE()
                if result:
                    raise OSError(f"PdhCloseQuery: 0x{result:08x}")


def assess_windows_interval(start, end, *, require_ac=True):
    duration_s = ((end["qpc_before"] + end["qpc_after"]) - (start["qpc_before"] + start["qpc_after"])) / (
        2 * start["qpc_hz"])
    first, last = start["system"], end["system"]
    bias_delta = last["suspend_bias_100ns"] - first["suspend_bias_100ns"]
    suspended = bias_delta >= SUSPEND_BIAS_LIMIT_100NS
    known_ac = first["ac_connected"] is not None and last["ac_connected"] is not None
    ac_changed = known_ac and first["ac_connected"] != last["ac_connected"]
    ac_available = first["ac_connected"] is True and last["ac_connected"] is True
    time_ok = (duration_s > 0 and start["qpc_hz"] == end["qpc_hz"] and
               last["interrupt_time_100ns"] >= first["interrupt_time_100ns"] and
               last["unbiased_interrupt_time_100ns"] >= first["unbiased_interrupt_time_100ns"])
    return {"valid": time_ok and not suspended and known_ac and not ac_changed and (ac_available or not require_ac),
            "qpc_elapsed_s": duration_s, "qpc_valid": time_ok, "suspend_detected": suspended,
            "suspend_bias_delta_100ns": bias_delta, "ac_status_known": known_ac, "ac_changed": ac_changed,
            "ac_available": ac_available, "ac_required": require_ac}


def evaluate_energy(start, end, *, require_power_agreement=False):
    """Convert one observed meter window without attributing idle or sample age to solver time."""
    facts = assess_windows_interval(start, end, require_ac=False)
    interval = {"available": False, "reason": "invalid_pdh_data", "scope": "sys_meter_window",
                "energy_j": None, "delta_energy_pwh": None, "delta_meter_ms": None,
                "derived_power_mw": None, "cooked_power_mw": None, "power_agreement": None,
                "meter_qpc_coverage_ratio": None, "meter_phase_difference_s": None,
                "qpc_elapsed_s": facts["qpc_elapsed_s"], "units": {"energy": "pWh", "meter_time": "ms",
                "power": "mW", "energy_j": "J"}}
    if not facts["valid"]:
        interval["reason"] = "ac_suspend_or_qpc_discontinuity"
        return interval
    em0, em1 = start["emi"], end["emi"]
    raw = [record.get(key) for record in (em0, em1) for key in ("energy", "time", "power")]
    if (start["query_id"] != end["query_id"] or start["sequence"] >= end["sequence"] or
            any(record["collect_status"] for record in (em0, em1)) or
            any(not row or row["read_status"] or row["status"] not in VALID_PDH_DATA for row in raw)):
        return interval
    energy0, meter0, power0, energy1, meter1, power1 = (row["first_value"] for row in raw)
    d_energy, d_meter = energy1 - energy0, meter1 - meter0
    interval.update(delta_energy_pwh=d_energy, delta_meter_ms=d_meter)
    if min(energy0, energy1, meter0, meter1) < 0 or d_energy < 0 or d_meter < 0:
        interval["reason"] = "meter_reset_or_wrap"
        return interval
    if d_energy <= 0 or d_meter <= 0:
        interval["reason"] = "meter_stale_or_no_full_tick"
        return interval
    meter_elapsed_s = d_meter / 1000.0
    phase = abs(interval["qpc_elapsed_s"] - meter_elapsed_s)
    interval.update(meter_qpc_coverage_ratio=meter_elapsed_s / interval["qpc_elapsed_s"],
                    meter_phase_difference_s=phase)
    if phase > METER_PHASE_TOLERANCE_S:
        interval["reason"] = "meter_clock_disagreement"
        return interval
    derived_mw = d_energy * 0.0036 / d_meter
    adjacent = end["sequence"] == start["sequence"] + 1
    cooked_mw = em1["power"]["formatted_value"] if adjacent else None
    agreed = None if not adjacent else (cooked_mw is not None and cooked_mw > 0 and energy0 == power0 and
                                         energy1 == power1 and abs(cooked_mw - derived_mw) <= max(100.0, .05 * derived_mw))
    interval.update(derived_power_mw=derived_mw, cooked_power_mw=cooked_mw, power_agreement=agreed)
    if require_power_agreement and agreed is not True:
        interval["reason"] = "energy_power_disagreement"
        return interval
    interval.update(available=True, reason=None, energy_j=d_energy * PWH_TO_JOULES)
    return interval


JOB_TREE_SCRIPT = (
    "import subprocess, sys, time\n"
    "p = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(60)'], "
    "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
    "print(p.pid, flush=True)\n"
    "time.sleep(60)\n"
)


def process_handle(pid):
    return _winapi.OpenProcess(0x00100000 | 0x1000, False, pid)


def verify_job_kill(output):
    stdout = output / "job-tree.stdout.log"
    stderr = output / "job-tree.stderr.log"
    with launch_trial([sys.executable, "-B", "-c", JOB_TREE_SCRIPT], cwd=output,
                      stdout_path=stdout, stderr_path=stderr) as trial:
        deadline = time.monotonic() + 10.0
        grandchild = None
        while time.monotonic() < deadline and trial.poll() is None:
            raw = stdout.read_bytes().strip()
            if raw.isdigit():
                grandchild = int(raw)
                break
            time.sleep(.025)
        if not grandchild:
            raise RuntimeError("Job test grandchild did not start")
        pids = trial.member_pids()
        handles = []
        try:
            for pid in pids:
                handles.append(process_handle(pid))
            memberships = []
            active = []
            for handle in handles:
                member = wt.BOOL()
                check_win32(in_job(handle, trial._job, ct.byref(member)), "Verify Job process membership")
                memberships.append(bool(member.value))
                active.append(_winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT)
            trial.close()
            exited = [_winapi.WaitForSingleObject(handle, 5000) == _winapi.WAIT_OBJECT_0 for handle in handles]
            exit_codes = [_winapi.GetExitCodeProcess(handle) if done else None for handle, done in zip(handles, exited)]
        finally:
            for handle in handles:
                _winapi.CloseHandle(handle)
        return {"passed": all(memberships + active + exited) and {trial.pid, grandchild} <= set(pids),
                "atomic_job_list": True, "stdio_handle_list": True, "job_process_ids_before_close": pids,
                "child_pid": trial.pid, "grandchild_pid": grandchild, "memberships": memberships,
                "active_before_close": active, "exited_after_close": exited, "exit_codes": exit_codes, "qos": trial.qos,
                "stdout": stdout.name, "stderr": stderr.name}


def rail_availability(start, end):
    rows = {}
    for rail, initial in start["emi_rails"].items():
        later = end["emi_rails"][rail]
        counters = [record.get(key) for record in (initial, later) for key in ("energy", "time", "power")]
        exposed = all(row is not None for row in counters)
        valid = exposed and all(not row["read_status"] and row["status"] in VALID_PDH_DATA for row in counters)
        delta_pwh = later["energy"]["first_value"] - initial["energy"]["first_value"] if valid else None
        delta_time_ms = later["time"]["first_value"] - initial["time"]["first_value"] if valid else None
        ready = valid and delta_pwh > 0 and delta_time_ms > 0
        reason = None if ready else ("not_exposed" if not exposed else "invalid_pdh_data" if not valid else "stale_or_zero")
        rows[rail] = {"available": ready, "reason": reason, "delta_energy_pwh": delta_pwh,
                      "delta_time_ms": delta_time_ms, "used_for_gate_energy": rail == "SYS"}
    return rows


def build_meter_controls(preflight_raw):
    """Exercise rejection of synthetic counter faults on the preserved SYS endpoints."""
    source = json.loads(preflight_raw)
    if source.get("schema") != "hhx.gate3.windows-preflight.v1" or source.get("passed") is not True:
        raise ValueError("The source Windows preflight must have passed")
    start, end = source["start"], source["end"]
    baseline = evaluate_energy(start, end, require_power_agreement=True)
    if baseline != source["energy"] or baseline["available"] is not True:
        raise ValueError("The source SYS interval disagrees with recomputation")
    energy = start["emi"]["energy"]["first_value"]
    meter_time = start["emi"]["time"]["first_value"]
    reset, stale = "meter_reset_or_wrap", "meter_stale_or_no_full_tick"
    cases = (
        ("backwards_energy", {"energy": energy - 1, "power": energy - 1}, reset, -1, None),
        ("backwards_meter_time", {"time": meter_time - 1}, reset, None, -1),
        ("same_meter_timestamp", {"time": meter_time}, stale, None, 0),
        ("zero_energy_delta", {"energy": energy, "power": energy}, stale, 0, None),
        ("same_timestamp_and_zero_delta", {"time": meter_time, "energy": energy, "power": energy}, stale, 0, 0),
    )
    controls = []
    for name, changes, reason, delta_energy, delta_time in cases:
        changed = copy.deepcopy(end)
        edits = []
        for counter, value in changes.items():
            record = changed["emi"][counter]
            edits.append({"path": f"/end/emi/{counter}/first_value", "original": record["first_value"], "synthetic": value})
            record["first_value"] = value
        observed = evaluate_energy(start, changed, require_power_agreement=True)
        expected = {"available": False, "reason": reason, "energy_j": None,
                    "delta_energy_pwh": baseline["delta_energy_pwh"] if delta_energy is None else delta_energy,
                    "delta_meter_ms": baseline["delta_meter_ms"] if delta_time is None else delta_time}
        controls.append({"name": name, "synthetic_mutation": True, "changed_endpoint_fields": edits,
                         "expected": expected, "observed": observed,
                         "passed": all(observed[key] == value for key, value in expected.items())})
    return {"schema": "hhx.gate3.meter-controls.v1", "source_preflight_sha256": hashlib.sha256(preflight_raw).hexdigest(),
            "source_preflight_bytes": len(preflight_raw), "source_endpoint_fields": "start.emi,end.emi",
            "energy_source": "windows_pdh_emi_sys", "counter_delta_arithmetic": "signed_subtraction",
            "observed_baseline": baseline, "controls": controls, "passed": all(row["passed"] for row in controls)}


def evidence_bytes(report):
    return (json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def validate_meter_controls(preflight_path, controls_path):
    """Reproduce and verify the complete control artifact from the original preflight bytes."""
    expected = build_meter_controls(Path(preflight_path).read_bytes())
    if not expected["passed"] or Path(controls_path).read_bytes() != evidence_bytes(expected):
        raise ValueError("Meter controls disagree with the source preflight and current interval evaluator")
    return expected


def capture_meter_controls(output):
    identity = require_native()
    output = Path(output).resolve()
    preflight_raw = (output / "preflight.json").read_bytes()
    controls = build_meter_controls(preflight_raw)
    paths = [output / name for name in ("meter-controls.json", "direct-emi-probe.json")]
    for path in paths:
        if path.exists():
            raise FileExistsError(path)
    with DirectEmi() as direct:
        sample = direct.sample()
        probe = {"schema": "hhx.gate3.direct-emi-probe.v1", "generated_at_utc": datetime.now(UTC).isoformat(),
                 "identity": identity, "source_preflight_sha256": controls["source_preflight_sha256"],
                 "inventory": direct.inventory, "sample": sample}
    for path, data in zip(paths, (controls, probe), strict=True):
        with path.open("xb") as file:
            file.write(evidence_bytes(data))
    return controls, probe


def preflight(output):
    identity = require_native()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema": "hhx.gate3.windows-preflight.v1", "generated_at_utc": datetime.now(UTC).isoformat(),
              "identity": identity, "passed": False}
    try:
        with execution_state() as execution:
            report["execution_state"] = execution
            with WindowsTelemetry() as telemetry:
                report["direct_emi"] = telemetry.direct_emi_inventory
                report["counter_add_status"] = telemetry.add_results
                report["rail_inventory"] = telemetry.rail_inventory
                report["start"] = telemetry.sample()
                report["sample_wait"] = settle(2.0)
                report["end"] = telemetry.sample()
                report["interval"] = assess_windows_interval(report["start"], report["end"])
                report["energy"] = evaluate_energy(report["start"], report["end"], require_power_agreement=True)
                report["rail_availability"] = rail_availability(report["start"], report["end"])
            report["job"] = verify_job_kill(output)
        report["passed"] = all((report["interval"]["valid"], report["energy"]["available"],
                               report["job"]["passed"], report["execution_state"]["restored"]))
    except (OSError, RuntimeError, ValueError) as error:
        report["error"] = str(error)
    with (output / "preflight.json").open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, sort_keys=True, indent=2, allow_nan=False)
        file.write("\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--preflight-out", type=Path)
    actions.add_argument("--meter-controls", type=Path, help="Preserved preflight directory")
    args = parser.parse_args()
    if args.meter_controls:
        controls, probe = capture_meter_controls(args.meter_controls)
        print(json.dumps({"passed": controls["passed"], "controls": len(controls["controls"]),
                          "report": str(args.meter_controls / "meter-controls.json"),
                          "direct_emi_probe": str(args.meter_controls / "direct-emi-probe.json"),
                          "direct_emi_sample_available": probe["sample"]["available"]}, sort_keys=True, allow_nan=False))
        return 0 if controls["passed"] else 1
    report = preflight(args.preflight_out)
    print(json.dumps({"passed": report["passed"], "report": str(args.preflight_out / "preflight.json"),
                      "energy": report.get("energy"), "job": report.get("job"), "error": report.get("error")},
                     sort_keys=True, allow_nan=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
