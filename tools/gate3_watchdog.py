"""Capture native Windows GPU watchdog events and correlate their fault clock."""

import argparse
import ctypes as ct
import re
import xml.etree.ElementTree as et
from ctypes import wintypes as wt
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jovin.__main__ import authenticate, envelope, write_exclusive
from jovin.evidence import canonical, reference, strict_json
from tools.gate3_windows import bind, check_win32, kernel, require_native

EVENT_NAMESPACE = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
WER_PROVIDER = "Windows Error Reporting"
GPU_WER_CODES = {"117", "141", "142"}
WER_UPTIME = re.compile(r"(?i)\bWER-(\d+)-\d+\.sysdata\.xml\b")
DEFAULT_LOOKBACK_MS = 120_000
MAX_EVENTS = 128
MAX_XML_BYTES = 64 * 1024
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_NO_MORE_ITEMS = 259
SLOT_010_RECORD_IDS = {67589, 67600}
SLOT_010_SIDECAR = "gate3/hardware-recovery/slot-010-01-watchdog.json"
SLOT_010_TIMEZONE = "gate3/hardware-recovery/slot-010-01-windows-timezone.json"
SLOT_010_TRIAL = ("gate3/campaign-history/a2fa3a5616442c933b0e6bd5736916185532a24e6b8a18ab050b9ed428d0fc4e"
                  "/trials/010-01")
FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=UTC)
TICKS_PER_SECOND = 10_000_000
PUBLICATION_GRACE_MS = 15_000

wevtapi = ct.WinDLL("wevtapi", use_last_error=True, winmode=0x800)
evt_query = bind(wevtapi, "EvtQuery", wt.HANDLE, wt.HANDLE, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD)
evt_next = bind(wevtapi, "EvtNext", wt.BOOL, wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE), wt.DWORD, wt.DWORD,
                ct.POINTER(wt.DWORD))
evt_render = bind(wevtapi, "EvtRender", wt.BOOL, wt.HANDLE, wt.HANDLE, wt.DWORD, wt.DWORD, ct.c_void_p,
                  ct.POINTER(wt.DWORD), ct.POINTER(wt.DWORD))
evt_close = bind(wevtapi, "EvtClose", wt.BOOL, wt.HANDLE)


class SystemTime(ct.Structure):
    _fields_ = [(name, wt.WORD) for name in ("year", "month", "weekday", "day", "hour", "minute", "second", "ms")]


class DynamicTimeZone(ct.Structure):
    _fields_ = [("bias", wt.LONG), ("standard_name", wt.WCHAR * 32), ("standard_date", SystemTime),
                ("standard_bias", wt.LONG), ("daylight_name", wt.WCHAR * 32), ("daylight_date", SystemTime),
                ("daylight_bias", wt.LONG), ("key_name", wt.WCHAR * 128), ("dynamic_disabled", ct.c_ubyte)]


filetime_to_system = bind(kernel, "FileTimeToSystemTime", wt.BOOL, ct.POINTER(wt.FILETIME), ct.POINTER(SystemTime))
local_system_to_utc = bind(kernel, "TzSpecificLocalTimeToSystemTimeEx", wt.BOOL, ct.c_void_p, ct.POINTER(SystemTime),
                           ct.POINTER(SystemTime))
system_to_filetime = bind(kernel, "SystemTimeToFileTime", wt.BOOL, ct.POINTER(SystemTime), ct.POINTER(wt.FILETIME))
get_dynamic_zone = bind(kernel, "GetDynamicTimeZoneInformation", wt.DWORD, ct.POINTER(DynamicTimeZone))


def pdh_local_filetime_to_utc(ticks, zone=None):
    """Convert this host's PDH wall time to UTC, preserving the provider's tick precision."""
    local_ft, utc_ft = wt.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32), wt.FILETIME()
    local, utc = SystemTime(), SystemTime()
    check_win32(filetime_to_system(ct.byref(local_ft), ct.byref(local)), "Decode PDH local FILETIME")
    check_win32(local_system_to_utc(ct.byref(zone) if zone is not None else None, ct.byref(local), ct.byref(utc)),
                "Convert PDH local time to UTC")
    check_win32(system_to_filetime(ct.byref(utc), ct.byref(utc_ft)), "Encode PDH UTC FILETIME")
    return (utc_ft.dwHighDateTime << 32 | utc_ft.dwLowDateTime) + ticks % 10_000


def render_event(handle):
    used, properties = wt.DWORD(), wt.DWORD()
    if evt_render(None, handle, 1, 0, None, ct.byref(used), ct.byref(properties)):
        raise ValueError("Expected a byte count for Windows Event Log XML")
    if ct.get_last_error() != ERROR_INSUFFICIENT_BUFFER:
        raise ct.WinError(ct.get_last_error())
    if not 2 <= used.value <= MAX_XML_BYTES or used.value % 2:
        raise ValueError("Windows Event Log XML byte count outside bounds")
    xml = ct.create_unicode_buffer(used.value // 2)
    if not evt_render(None, handle, 1, ct.sizeof(xml), xml, ct.byref(used), ct.byref(properties)):
        raise ct.WinError(ct.get_last_error())
    return xml.value


def read_events(channel, xpath):
    # EvtQueryChannelPath | EvtQueryReverseDirection.
    query = evt_query(None, channel, xpath, 0x201)
    if not query:
        raise ct.WinError(ct.get_last_error())
    records = []
    try:
        handle, returned = wt.HANDLE(), wt.DWORD()
        while len(records) <= MAX_EVENTS:
            if not evt_next(query, 1, ct.byref(handle), 0, 0, ct.byref(returned)):
                error = ct.get_last_error()
                if error == ERROR_NO_MORE_ITEMS:
                    return records
                raise ct.WinError(error)
            try:
                records.append(parse_event(render_event(handle)))
            finally:
                evt_close(handle)
        raise ValueError("GPU watchdog event scan exceeded its record bound")
    finally:
        evt_close(query)


def parse_event(raw_xml):
    root = et.fromstring(raw_xml)
    system = root.find("e:System", EVENT_NAMESPACE)
    if system is None:
        raise ValueError("Windows Event Log XML has no System record")
    provider = system.find("e:Provider", EVENT_NAMESPACE).attrib["Name"]
    publication = system.find("e:TimeCreated", EVENT_NAMESPACE).attrib["SystemTime"]
    channel, event_id, record_id = (system.findtext(f"e:{key}", namespaces=EVENT_NAMESPACE)
                                    for key in ("Channel", "EventID", "EventRecordID"))
    data = {part.attrib["Name"]: part.text or "" for part in root.findall("e:EventData/e:Data", EVENT_NAMESPACE)
            if "Name" in part.attrib}
    event_id, record_id = int(event_id), int(record_id)
    result = {"channel": channel, "provider": provider, "event_id": event_id, "record_id": record_id,
              "system_time_utc": publication, "published_filetime": event_filetime(publication), "raw_xml": raw_xml}
    if (channel, provider, event_id, data.get("EventName")) == ("Application", WER_PROVIDER, 1001, "LiveKernelEvent"):
        code = data.get("P1", "").lower().removeprefix("0x")
        if code in GPU_WER_CODES:
            attachments = (data.get("AttachedFiles", "") + "\n" + data.get("FileDependencies", "")).splitlines()
            uptime_fields = {int(match[1]) for attachment in attachments
                             if (match := WER_UPTIME.search(attachment))}
            return {**result, "code": f"0x{code}", "fault_uptime_ms": next(iter(uptime_fields), None)
                    if len(uptime_fields) <= 1 else None, "report_id": data.get("ReportId") or None,
                    "report_status": data.get("ReportStatus") or None,
                    "watchdog_dump_path": next((line.strip() for line in attachments
                                                if "\\watchdog\\" in line.lower() and line.lower().endswith(".dmp")), None)}
    if (channel, provider, event_id) == ("System", "Display", 4101):
        return {**result, "code": "display_reset_4101", "fault_uptime_ms": None, "report_id": None,
                "report_status": None, "watchdog_dump_path": None}
    raise ValueError("Unexpected event in Windows GPU watchdog query")


def event_filetime(publication):
    delta = datetime.fromisoformat(publication) - FILETIME_EPOCH
    last_digit = re.search(r"\.(\d{7})", publication)
    return ((delta.days * 86_400 + delta.seconds) * TICKS_PER_SECOND + delta.microseconds * 10
            + (int(last_digit[1][-1]) if last_digit else 0))


def filetime_utc(ticks):
    seconds, fraction = divmod(ticks, TICKS_PER_SECOND)
    return f"{(FILETIME_EPOCH + timedelta(seconds=seconds)):%Y-%m-%dT%H:%M:%S}.{fraction:07d}Z"


def query_watchdog_events(time_filter):
    require_native()
    codes = " or ".join(f"Data[@Name='P1']='{prefix}{code}'" for code in sorted(GPU_WER_CODES) for prefix in ("", "0x"))
    wer = read_events("Application", f"*[System[Provider[@Name='{WER_PROVIDER}'] and EventID=1001 and {time_filter}]]"
                      f" and *[EventData[Data[@Name='EventName']='LiveKernelEvent' and ({codes})]]")
    display = read_events("System", f"*[System[Provider[@Name='Display'] and EventID=4101 and {time_filter}]]")
    return sorted(wer + display, key=lambda row: (row["published_filetime"], row["record_id"]))


def recent_watchdog_events(lookback_ms=DEFAULT_LOOKBACK_MS):
    """Query native logs, including WER publications that arrive after trial exit."""
    if type(lookback_ms) is not int or not 1000 <= lookback_ms <= 600_000:
        raise ValueError("GPU watchdog lookback must be 1–600 seconds")
    return query_watchdog_events(f"TimeCreated[timediff(@SystemTime) <= {lookback_ms}]")


def watchdog_events_between(first_filetime, last_filetime):
    """Query raw timeout/reset events published within a retained FILETIME interval."""
    if not 0 < first_filetime <= last_filetime:
        raise ValueError("Invalid GPU watchdog publication interval")
    return query_watchdog_events(
        f"TimeCreated[@SystemTime >= '{filetime_utc(first_filetime)}' and @SystemTime <= '{filetime_utc(last_filetime)}']"
    )


def fault_qpc_range(uptime_ms, qpc_hz):
    """Return the inclusive ticks that can produce the WER clock's millisecond."""
    return ((uptime_ms * qpc_hz + 999) // 1000, ((uptime_ms + 1) * qpc_hz + 999) // 1000 - 1)


def watchdog_matches(events, start_qpc, end_qpc, qpc_hz):
    """Locate fault-clock matches on the same boot, independent of publication time."""
    if any(type(value) is not int for value in (start_qpc, end_qpc, qpc_hz)) or not (
            qpc_hz > 0 and 0 <= start_qpc <= end_qpc):
        raise ValueError("Invalid QPC watchdog interval")
    matches = []
    for event in events:
        uptime_ms = event["fault_uptime_ms"]
        if uptime_ms is None:
            continue
        first, last = fault_qpc_range(uptime_ms, qpc_hz)
        if first <= end_qpc and last >= start_qpc:
            matches.append({**event, "fault_qpc_first": first, "fault_qpc_last": last})
    return matches


def watchdog_trial_window(slot, clock, telemetry):
    """Retain the native activity clock and its conservative telemetry publication bounds."""
    start_qpc, end_qpc, qpc_hz = (clock[name] for name in ("origin", "finished", "frequency"))
    samples = [*telemetry["samples"], telemetry["after_exit"]]
    if not samples or not 0 < start_qpc <= end_qpc or qpc_hz <= 0 or any(
            row["qpc_hz"] != qpc_hz or not 0 < row["qpc_before"] <= row["qpc_after"] or row["pdh_filetime"] <= 0
            for row in samples):
        raise ValueError("Watchdog audit requires valid native QPC and FILETIME snapshots")
    early, late = samples[0], samples[-1]
    early_utc = early.get("utc_filetime") or pdh_local_filetime_to_utc(early["pdh_filetime"])
    late_utc = late.get("utc_filetime") or pdh_local_filetime_to_utc(late["pdh_filetime"])
    projected_start = early_utc + (start_qpc - early["qpc_after"]) * TICKS_PER_SECOND // qpc_hz
    projected_end = late_utc + (end_qpc - late["qpc_before"]) * TICKS_PER_SECOND // qpc_hz
    return {"slot": slot, "start_qpc": start_qpc, "end_qpc": end_qpc, "qpc_hz": qpc_hz,
            "start_filetime": min(early_utc, projected_start),
            "end_filetime": max(late_utc, projected_end)}


def audit_watchdog_windows(windows, events=None, *, publication_grace_ms=PUBLICATION_GRACE_MS):
    """Check all trial windows for resets, including late publications and unlocated events."""
    if not windows or not 0 <= publication_grace_ms <= DEFAULT_LOOKBACK_MS:
        raise ValueError("Watchdog audit requires trial windows and a bounded publication grace")
    if len({row["slot"] for row in windows}) != len(windows) or len({row["qpc_hz"] for row in windows}) != 1:
        raise ValueError("Watchdog trial windows must identify distinct slots on one QPC clock")
    qpc_hz = windows[0]["qpc_hz"]
    first_qpc = min(row["start_qpc"] for row in windows)
    last_qpc = max(row["end_qpc"] for row in windows)
    first_filetime = min(row["start_filetime"] for row in windows)
    last_filetime = max(row["end_filetime"] for row in windows)
    grace_ticks = publication_grace_ms * (TICKS_PER_SECOND // 1000)
    end_query = last_filetime + grace_ticks
    if events is None:
        if event_filetime(datetime.now(UTC).isoformat()) < end_query:
            raise ValueError("Watchdog publication grace has not elapsed")
        events = watchdog_events_between(first_filetime, end_query)
    evidence = []
    seen = set()
    for event in events:
        identity = event["channel"], event["record_id"]
        if identity in seen or parse_event(event["raw_xml"]) != event:
            raise ValueError("Watchdog event fields disagree with unique native XML")
        seen.add(identity)
        if not first_filetime <= event["published_filetime"] <= end_query:
            raise ValueError("Watchdog event publication is outside the audit query interval")
        linked = watchdog_matches((event,), first_qpc, last_qpc, qpc_hz)
        row = {**event, "location": "outside_campaign_fault_clock", "possible_slots": []}
        if linked:
            row = {**linked[0], "location": "between_trials", "possible_slots": [
                window["slot"] for window in windows if linked[0]["fault_qpc_first"] <= window["end_qpc"]
                and linked[0]["fault_qpc_last"] >= window["start_qpc"]
            ]}
            if row["possible_slots"]:
                row["location"] = "trial_fault_qpc"
        elif event["fault_uptime_ms"] is None:
            row.update(location="unlocated_reset", possible_slots=[
                window["slot"] for window in windows if window["start_filetime"] <= event["published_filetime"]
                <= window["end_filetime"] + grace_ticks
            ])
        evidence.append(row)
    return {"schema": "hhx-edge-x1p.gate3.gpu-watchdog-audit.v1", "windows": len(windows),
            "query_first_filetime": first_filetime, "query_last_filetime": end_query,
            "publication_grace_ms": publication_grace_ms, "events": evidence,
            "passed": all(row["location"] == "outside_campaign_fault_clock" for row in evidence)}


def slot_010_body(run, files):
    stdout = run / SLOT_010_TRIAL / "stdout.log"
    telemetry = run / SLOT_010_TRIAL / "telemetry.json"
    result = strict_json(stdout.read_bytes())
    clock, gpu = result["clock"], result["adreno"]
    first, last, frequency = gpu["first_dispatch"], gpu["last_complete"], clock["frequency"]
    events = watchdog_matches([parse_event(path.read_bytes().decode("utf-8")) for path in files], first, last, frequency)
    if (result["arm"] != "D" or result["passed"] is not False or gpu["stage"] != "execute_adreno_swarm"
            or {row["record_id"] for row in events} != SLOT_010_RECORD_IDS or len(events) != len(SLOT_010_RECORD_IDS)
            or any(row["code"] != "0x141" or not row["fault_qpc_first"] <= last <= row["fault_qpc_last"]
                   for row in events) or len({row["report_id"] for row in events}) != 1
            or not events[0]["report_id"]):
        raise ValueError("Expected two matching published records for the same GPU engine timeout")
    return {"schema": "hhx-edge-x1p.gate3.slot-010-watchdog.v1", "slot_attempt": "010-01", "arm": "D",
            "source": "Windows Event Log Application via Wevtapi EvtQuery/EvtRender",
            "condition": "VIDEO_ENGINE_TIMEOUT_DETECTED", "code": "0x141",
            "stdout": reference(stdout, run), "telemetry": reference(telemetry, run),
            "clock": {"frequency_hz": frequency, "origin_qpc": clock["origin"], "first_dispatch_qpc": first,
                      "last_complete_qpc": last, "finished_qpc": clock["finished"],
                      "last_complete_uptime_ms_floor": last * 1000 // frequency},
            "events": [{**{name: value for name, value in event.items() if name != "raw_xml"},
                        "native_xml": reference(path, run),
                        "last_complete_ticks_from_fault_range_start": last - event["fault_qpc_first"]}
                       for event, path in zip(events, files, strict=True)],
            "adreno": {name: gpu[name] for name in ("dispatches", "chains_completed", "opencl_status", "kernel_ns",
                                                   "ordering_verified", "gpu_buffer_bytes")}}


def slot_010_event_files(run):
    directory = (run / SLOT_010_SIDECAR).parent
    return [directory / f"application-{record_id}.xml" for record_id in sorted(SLOT_010_RECORD_IDS)]


def archive_slot_010(run, key):
    require_native()
    query = " or ".join(f"EventRecordID={record_id}" for record_id in sorted(SLOT_010_RECORD_IDS))
    events = read_events("Application", f"*[System[Provider[@Name='{WER_PROVIDER}'] and EventID=1001 and ({query})]]")
    by_id = {event["record_id"]: event for event in events}
    if by_id.keys() != SLOT_010_RECORD_IDS:
        raise ValueError("Original Windows GPU timeout records are unavailable")
    paths = slot_010_event_files(run)
    paths[0].parent.mkdir(exist_ok=True)
    for record_id, path in zip(sorted(by_id), paths, strict=True):
        raw_xml = by_id[record_id]["raw_xml"].encode("utf-8")
        if not path.exists():
            write_exclusive(path, raw_xml)
        elif path.read_bytes() != raw_xml:
            raise ValueError("Frozen native watchdog event XML differs")
    sidecar = run / SLOT_010_SIDECAR
    if not sidecar.exists():
        payload = envelope(slot_010_body(run, paths), key)
        write_exclusive(sidecar, canonical(payload) + b"\n")
    report = validate_slot_010_archive(run, key)
    archive_slot_010_timezone(run, key)
    return report


def validate_slot_010_archive(run, key):
    report = authenticate(strict_json((run / SLOT_010_SIDECAR).read_bytes()), key)
    if report != slot_010_body(run, slot_010_event_files(run)):
        raise ValueError("Authenticated GPU watchdog evidence differs from the raw events and trial")
    return report


def archive_slot_010_timezone(run, key):
    sidecar = run / SLOT_010_TIMEZONE
    if sidecar.exists():
        return authenticate(strict_json(sidecar.read_bytes()), key)
    zone = DynamicTimeZone()
    zone_status = get_dynamic_zone(ct.byref(zone))
    check_win32(zone_status != 0xFFFFFFFF, "Get Windows dynamic time zone information")
    snapshot = run / SLOT_010_TRIAL / "telemetry.json"
    telemetry = strict_json(snapshot.read_bytes())
    rows = []
    for sample in (telemetry["samples"][0], telemetry["after_exit"]):
        local = sample["pdh_filetime"]
        utc = pdh_local_filetime_to_utc(local, zone)
        rows.append({"sequence": sample["sequence"], "pdh_local_filetime": local, "utc_filetime": utc,
                     "local_to_utc_offset_100ns": utc - local, "utc": filetime_utc(utc)})
    body = {"schema": "hhx-edge-x1p.gate3.slot-010-timezone.v1", "capture_time_utc": datetime.now(UTC).isoformat(),
            "source": "GetDynamicTimeZoneInformation and TzSpecificLocalTimeToSystemTimeEx",
            "incident": reference(run / SLOT_010_SIDECAR, run), "telemetry": reference(snapshot, run),
            "zone": {"key_name": zone.key_name, "status": zone_status, "dynamic_daylight_disabled": bool(zone.dynamic_disabled),
                     "bias_minutes": zone.bias, "standard_bias_minutes": zone.standard_bias,
                     "daylight_bias_minutes": zone.daylight_bias, "standard_name": zone.standard_name,
                     "daylight_name": zone.daylight_name}, "samples": rows}
    write_exclusive(sidecar, canonical(envelope(body, key)) + b"\n")
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--trust", type=Path, required=True)
    args = parser.parse_args()
    report = archive_slot_010(args.run.resolve(), (args.trust / "jovin.key").read_bytes())
    print(canonical({"archive": str(args.run / SLOT_010_SIDECAR),
                     "records": [event["record_id"] for event in report["events"]], "clock": report["clock"]}).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
