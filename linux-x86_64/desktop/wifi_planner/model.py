"""Integer, fully enumerated 20 MHz channel comparison for a single radio survey."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
import time


MAX_AGE_SECONDS = 300
CHANNELS = tuple(range(1, 14))
SOURCES = {"example", "manual", "NetworkManager"}


def clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def frequency(channel):
    if channel == 14:
        return 2484
    if channel in CHANNELS:
        return 2407 + 5 * channel
    raise ValueError("Unsupported 2.4 GHz channel")


def channel_for_frequency(mhz):
    return next((ch for ch in range(1, 15) if frequency(ch) == mhz), None)


@dataclass(frozen=True)
class Radio:
    key: str                     # Local identity. Never serialize this object.
    label: str
    channel: int
    signal: int                  # NetworkManager signal quality, 0–100.
    seen: float | None           # CLOCK_BOOTTIME seconds.
    width: int | None = 20
    connected: bool = False

    def __post_init__(self):
        frequency(self.channel)
        if not self.key or type(self.signal) is not int or not 0 <= self.signal <= 100:
            raise ValueError("A radio requires a local identity and signal from 0 to 100")


@dataclass(frozen=True)
class Survey:
    source: str
    radios: tuple[Radio, ...]
    unreadable: int = 0
    other_band: int = 0

    def __post_init__(self):
        if self.source not in SOURCES or len({r.key for r in self.radios}) != len(self.radios):
            raise ValueError("Survey requires a known source and unique radio identities")


def example():
    return Survey("example", (
        Radio("home", "Home router", 6, 90, None),
        Radio("a", "Example A", 1, 68, None), Radio("b", "Example B", 2, 32, None),
        Radio("c", "Example C", 6, 85, None), Radio("d", "Example D", 8, 24, None),
        Radio("e", "Example E", 11, 18, None),
    ))


def manual(text, now):
    radios = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            values = [int(value.strip()) for value in line.split(",")]
            if len(values) not in (2, 3):
                raise ValueError()
            channel, signal = values[:2]
            age = values[2] if len(values) == 3 else 0
            if age < 0:
                raise ValueError()
            radios.append(Radio(f"entry-{number}", f"Entry {number}", channel, signal, now - age))
        except ValueError as exc:
            raise ValueError(f"Line {number} needs channel (1–14), signal (0–100), and optionally age in seconds (0 or more).") from exc
    if not radios:
        raise ValueError("Enter at least one radio observation.")
    return Survey("manual", tuple(radios))


def points(numerator):
    return f"{numerator / 20:.2f}".rstrip("0").rstrip(".")


def compare(survey, allowed, own_key, current, now):
    """own_key None means undecided, empty string explicitly means own radio absent."""
    allowed = sorted(set(allowed))
    if any(type(ch) is not int or ch not in CHANNELS for ch in allowed):
        raise ValueError("Choose supported channels from 1 to 13")
    if current is not None and current not in range(1, 15):
        raise ValueError("Unknown current channel")
    own = next((r for r in survey.radios if r.key == own_key), None)
    if own_key and own is None:
        raise ValueError("Unknown home radio selection")
    if own:
        current = own.channel
    counts = dict(neighbors=0, expired=0, unknown_age=0, unknown_width=0, other_width=0,
                  other_band=survey.other_band, unreadable=survey.unreadable)
    fresh = []
    for radio in survey.radios:
        if radio.key == own_key:
            continue
        if survey.source != "example":
            if radio.seen is None or radio.seen > now:
                counts["unknown_age"] += 1
                continue
            if now - radio.seen > MAX_AGE_SECONDS:
                counts["expired"] += 1
                continue
        fresh.append(radio)
        if radio.width is None:
            counts["unknown_width"] += 1
        elif radio.width != 20:
            counts["other_width"] += 1
    counts["neighbors"] = len(fresh)
    report = dict(schema="home-wifi-planner/1", source=survey.source, model="20 MHz rectangular overlap × signal quality",
                  allowed_channels=allowed, current_channel=current, counts=counts, status="", scores=[], best_channels=[],
                  preferred_channel=None, reduction_twentieths=None)
    if not survey.radios:
        report["status"] = "no_observations"
    elif own_key is None:
        report["status"] = "choose_home"
    elif own and survey.source != "example" and (own.seen is None or not 0 <= now - own.seen <= MAX_AGE_SECONDS):
        report["status"] = "stale_home"
    elif not allowed:
        report["status"] = "choose_channels"
    elif not fresh:
        report["status"] = "no_neighbors"
    elif counts["other_width"]:
        report["status"] = "unsupported_width"
    else:
        report["status"] = "ranked"
        totals = {}
        for channel in allowed:
            center = frequency(channel)
            totals[channel] = sum(r.signal * max(0, 20 - abs(center - frequency(r.channel))) for r in fresh)
        low = min(totals.values())
        winners = [ch for ch, score in totals.items() if score == low]
        report["scores"] = [{"channel": ch, "score_twentieths": total} for ch, total in totals.items()]
        report["best_channels"] = winners
        report["preferred_channel"] = current if current in winners else winners[0]
        if current in totals:
            report["reduction_twentieths"] = totals[current] - low
    return report


def export_to(path, report):
    """Atomically replace only the destination selected in the local save dialog."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".wifi-plan-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
