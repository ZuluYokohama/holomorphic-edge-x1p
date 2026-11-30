"""Fetch exact historical inputs and provide the original directed FCC rows."""
import csv
from array import array
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile


DEFAULT_CACHE = Path.home() / ".cache" / "holomorphic-edge" / "fcc-repack-v1"
FILES = {
    "constraints.zip": (
        "https://data.fcc.gov/download/incentive-auctions/Constraint_Files/Updated%20Final%20Constraints%20%28Nov%202015%29.zip",
        "9ce1a937b947fb784f12732f56fd2b2283dd02999174ba06955e1b3a96d9eb14",
    ),
    "reference.csv": (
        "https://opendata.fcc.gov/api/views/42c8-wnh4/rows.csv?accessType=DOWNLOAD",
        "fa19063e8b9ee7062020371f24c7112d613069ee4d495479221705739f03da74",
    ),
}
OFFSETS = {"CO": 0, "ADJ-1": -1, "ADJ+1": 1, "ADJ-2": -2, "ADJ+2": 2}


def fetch(cache=DEFAULT_CACHE):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in FILES.items():
        target = cache / name
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            continue
        with urlopen(url, timeout=60) as stream:
            data = stream.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Source changed: {url}")
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as handle:
            handle.write(data)
            path = Path(handle.name)
        try:
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)


def pinned(cache, name):
    data = (Path(cache) / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != FILES[name][1]:
        raise ValueError(f"Source SHA-256 mismatch: {name}")
    return data


@dataclass
class Source:
    domains: dict
    prior: dict
    rows: list
    incident: dict
    graph: dict


def load(cache=DEFAULT_CACHE):
    """Keep grouped raw rows plus a lossless index over both their endpoints."""
    raw = pinned(cache, "reference.csv")
    ref = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        station, channel = int(r["FacID"]), int(r["Channel"])
        if station in ref:
            raise ValueError(f"Duplicate reference facility {station}")
        ref[station] = channel
    rows, graph, incident = [], defaultdict(set), defaultdict(lambda: array("I"))
    with ZipFile(io.BytesIO(pinned(cache, "constraints.zip"))) as archive:
        domains = {}
        with archive.open("Domain.csv") as stream:
            for r in csv.reader(io.TextIOWrapper(stream, encoding="ascii")):
                if r[0] != "DOMAIN" or int(r[1]) in domains:
                    raise ValueError("Malformed station domain")
                domains[int(r[1])] = frozenset(map(int, r[2:]))
        prior = {s: c for s, c in ref.items() if s in domains}
        if any(c not in domains[s] for s, c in prior.items()):
            raise ValueError("Reference station outside its FCC domain")
        with archive.open("Interference_Paired.csv") as stream:
            for r in csv.reader(io.TextIOWrapper(stream, encoding="ascii")):
                first, second, station = map(int, r[1:4])
                if OFFSETS.get(r[0]) != second - first or station not in domains:
                    raise ValueError("Malformed interference row")
                peers = array("I", map(int, r[4:]))
                row_id = len(rows)
                rows.append((station, first, second, peers))
                incident[station].append(row_id)
                for other in peers:
                    if other not in domains or other == station:
                        raise ValueError("Malformed interference endpoint")
                    if prior.get(station) == first and prior.get(other) == second:
                        raise ValueError("Reference assignment violates an FCC row")
                    incident[other].append(row_id)
                    graph[station].add(other)
                    graph[other].add(station)
    if (len(domains), len(ref), len(prior), len(rows)) != (2990, 2050, 2047, 273131):
        raise ValueError("Unexpected historical data counts")
    return Source(domains, prior, rows, dict(incident), dict(graph))
