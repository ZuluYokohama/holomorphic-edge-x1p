"""Session-only before/after measurement on independently observed 2.4 GHz surveys."""
from dataclasses import dataclass, replace
from math import ceil
import json

from model import MAX_AGE_SECONDS, compare, points, write_local


@dataclass(frozen=True)
class Before:
    point: dict
    taken: float
    generation: int
    # The live identity is needed only while matching the second reading.
    home_key: str | None


def retry_hint(source):
    if source == "NetworkManager":
        return "Wait for NetworkManager to refresh, then choose Read local cache again."
    return "Choose Enter after survey… and enter newly observed radios with their actual ages."


def point(survey, allowed, own_key, current, now, since=None):
    if survey.source == "example":
        raise ValueError("Read local Wi-Fi or enter a manual survey to compare your own router.")
    if not own_key and survey.source == "NetworkManager":
        raise ValueError("Select your home access point so both local reads can identify the same radio.")
    own = next((r for r in survey.radios if r.key == own_key), None)
    if own and own.width not in (None, 20):
        raise ValueError("The home radio reports a width other than 20 MHz. This comparison requires 20 MHz.")
    if since is not None and own:
        if own.seen is None or own.seen > now:
            raise ValueError("The home reading has an unknown age. " + retry_hint(survey.source))
        if own.seen <= since:
            raise ValueError("The home reading predates or matches the first capture. " + retry_hint(survey.source))
    reused = 0
    if since is not None:
        usable = tuple(r for r in survey.radios if r.seen is None or r.seen > since)
        reused = len(survey.radios) - len(usable)
        survey = replace(survey, radios=usable)
    if own_key and not own:
        raise ValueError("Select the home radio in the current survey.")
    report = compare(survey, allowed, own_key, current, now)
    if since is not None and report["status"] in ("no_neighbors", "no_observations"):
        counts = report["counts"]
        reasons = []
        if counts["expired"]:
            reasons.append(f"{counts['expired']} older than five minutes")
        if counts["unknown_age"]:
            reasons.append(f"{counts['unknown_age']} with an unknown age")
        if reasons:
            reason = "No neighbor has a usable follow-up reading (" + ", ".join(reasons) + ")."
        elif reused:
            source = "cached" if survey.source == "NetworkManager" else "entered"
            reason = f"All {source} neighbor readings are from the first capture or earlier."
        else:
            reason = "The follow-up contains no neighboring 2.4 GHz radios."
        raise ValueError(reason + " " + retry_hint(survey.source))
    if since is not None and report["status"] == "stale_home":
        raise ValueError("The home reading is older than five minutes. " + retry_hint(survey.source))
    if report["status"] != "ranked":
        raise ValueError("A ranked survey with a fresh home channel and neighboring observations is needed. Review the channel comparison.")
    scores = {r["channel"]:r["score_twentieths"] for r in report["scores"]}
    channel = report["current_channel"]
    if channel not in scores:
        raise ValueError("Identify the current router channel and include it among the supported channels.")
    valid_ages = [now-r.seen for r in survey.radios if r.key != own_key and r.seen is not None and 0 <= now-r.seen <= MAX_AGE_SECONDS]
    return {"source":survey.source, "current_channel":channel, "recommended_channel":report["preferred_channel"],
            "allowed_channels":report["allowed_channels"], "scores":report["scores"],
            "current_score_twentieths":scores[channel], "counts":report["counts"],
            "oldest_neighbor_age_seconds":ceil(max(valid_ages)), "earlier_cache_rows_excluded":reused,
            "home_width":("reported 20 MHz" if own and own.width == 20 and survey.source == "NetworkManager"
                          else "entered as 20 MHz" if survey.source == "manual" else "unreported (modeled at 20 MHz)")}


def take_before(survey, allowed, own_key, current, now, generation):
    return Before(point(survey, allowed, own_key, current, now), now, generation,
                  own_key if survey.source == "NetworkManager" else None)


def take_after(before, survey, allowed, own_key, current, now, generation):
    if generation <= before.generation:
        raise ValueError("Take a second survey after the before capture.")
    if survey.source != before.point["source"]:
        action = "Read local cache again" if before.point["source"] == "NetworkManager" else "Enter after survey…"
        raise ValueError(f"Use the same source as before ({before.point['source']}). Choose {action}.")
    if before.home_key is not None and before.home_key != own_key:
        raise ValueError("Select the same home access point used in the before survey.")
    if sorted(set(allowed)) != before.point["allowed_channels"]:
        raise ValueError("Use the same supported-channel selection as in the before survey.")
    after = point(survey, allowed, own_key, current, now, since=before.taken)
    old_channel = before.point["current_channel"]
    old_at_after = next(r["score_twentieths"] for r in after["scores"] if r["channel"] == old_channel)
    return {"schema":"home-wifi-planner/before-after/1", "model":"20 MHz rectangular overlap × signal quality",
            "same_router_and_location_confirmed":True, "elapsed_seconds":int(now-before.taken),
            "before":before.point, "after":after,
            "change_twentieths":after["current_score_twentieths"]-before.point["current_score_twentieths"],
            "before_channel_in_after_survey_twentieths":old_at_after,
            "matched_before_recommendation":before.point["recommended_channel"] == after["current_channel"]}


def change_text(report):
    value = report["change_twentieths"]
    if value == 0:
        return "Modeled overlap was unchanged"
    direction = "fell" if value < 0 else "rose"
    return f"Modeled overlap {direction} by {points(abs(value))} points"


def comparison_lines(report):
    before, after = report["before"], report["after"]
    source = "Local NetworkManager readings" if before["source"] == "NetworkManager" else "Manually entered readings"
    lines = [change_text(report), f"{source}, {report['elapsed_seconds']} seconds apart."]
    for name, p in (("Before",before),("After",after)):
        lines.append(f"{name}  ·  Channel {p['current_channel']}  ·  {points(p['current_score_twentieths'])} points")
    matched = "matched" if report["matched_before_recommendation"] else "differed from"
    lines += [f"The after channel {matched} the before recommendation of channel {before['recommended_channel']}.",
              f"In the after survey, the original channel {before['current_channel']} scored {points(report['before_channel_in_after_survey_twentieths'])} points."]
    for name, p in (("Before",before),("After",after)):
        c = p["counts"]
        lines.append(f"{name} included {c['neighbors']} neighboring radios. Oldest observation {p['oldest_neighbor_age_seconds']} s. Home width {p['home_width']}.")
        if c["unknown_width"]:
            lines.append(f"{name} assumed 20 MHz for {c['unknown_width']} neighboring radios with unreported widths.")
    if after["earlier_cache_rows_excluded"]:
        lines.append(f"After excluded {after['earlier_cache_rows_excluded']} cached observations from before the capture.")
    lines.append("Neighbor activity and signal can change between surveys. These scores do not measure throughput or establish the cause of a change.")
    return lines


def comparison_text(report):
    return "HOME WI-FI BEFORE AND AFTER\n\n" + "\n".join(comparison_lines(report)) + "\n"


def export_comparison(path, report, file_format):
    if file_format == "txt":
        content = comparison_text(report)
    elif file_format == "json":
        content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    else:
        raise ValueError("Unknown comparison format")
    write_local(path, content)
