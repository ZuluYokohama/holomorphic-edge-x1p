"""Read the static April 2017 FCC technical-parameter and phase-assignment files."""
import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

from experiments.frequency_repack import sources as fcc


DEFAULT_CACHE = fcc.DEFAULT_CACHE
BASE_URL = "https://data.fcc.gov/download/incentive-auctions/Transition_Files/"
FILES = {
    "Post_Auction_Paramters.xlsx": "1d970eea00a85fe72175aaea33413b822d0c09477e21e12ec7dfbb602812def7",
    "Phase_Assignment_Closing_PN.csv": "2cb89015cefe3750fb0a007ee04268ad2bd7f488e00558febfd5f1bb57e386f1",
}
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def get(cache, name):
    raw = (Path(cache) / name).read_bytes()
    if sha256(raw).hexdigest() != FILES[name]:
        raise ValueError(f"Expected FCC source SHA-256 mismatch for {name}")
    return raw


def fetch(cache=DEFAULT_CACHE):
    fcc.fetch(cache)
    for name, digest in FILES.items():
        path = Path(cache) / name
        if path.is_file() and sha256(path.read_bytes()).hexdigest() == digest:
            continue
        with urlopen(BASE_URL + name, timeout=60) as stream:
            raw = stream.read()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Source changed for {name}")
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(raw)
        Path(tmp.name).replace(path)


def technical_records(raw):
    """Official worksheet columns Ch (post), PC (pre) and state. Collapse identical DTS site rows."""
    with ZipFile(BytesIO(raw)) as book:
        strings = [
            "".join(t.text or "" for t in item.iter(X + "t"))
            for item in ElementTree.fromstring(book.read("xl/sharedStrings.xml")).iter(X + "si")
        ]
        rows = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml")).iter(X + "row")
        records = {}
        saw_header = False
        for row in rows:
            cols = {}
            for cell in row.iter(X + "c"):
                val = cell.findtext(X + "v")
                if val is not None:
                    cols[re.sub(r"[0-9]", "", cell.attrib["r"])] = strings[int(val)] if cell.get("t") == "s" else val
            if cols.get("B") == "FacID":
                saw_header = cols.get("E") == "Ch" and cols.get("F") == "PC" and cols.get("H") == "St"
                continue
            if not saw_header or not cols.get("B", "").isdigit():
                continue
            station = int(cols["B"])
            value = (int(cols["F"]), int(cols["E"]), cols["H"])
            if records.setdefault(station, value) != value:
                raise ValueError(f"Conflicting site assignments for facility {station}")
    if not saw_header or len(records) != 2050:
        raise ValueError("Unexpected April technical-parameter file")
    return records


def phase_records(raw):
    rows = csv.DictReader(StringIO(raw.decode("ascii")))
    result = {}
    for row in rows:
        s = int(row["FACILITY_ID"])
        data = int(row["FROM_CHANNEL"]), int(row["TO_CHANNEL"]), int(row["PHASE"])
        if s in result:
            raise ValueError(f"Duplicate facility in FCC transition-phase file: {s}")
        result[s] = data
    if len(result) != 1049:
        raise ValueError("Unexpected transition-phase row count")
    return result
