"""Replay public competition witnesses against the pinned CSP release. Recorder side only."""
import argparse
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from .benchmark import DEFAULT_CACHE, XmlOracle, check, fetch, iter_xml, parse_case

HERE = Path(__file__).resolve().parent


def _source_plan(page, index, base_ids, target_ids):
    stdout = unescape(page.decode('utf-8', 'replace'))
    lines = re.findall(r'^\s*[\d.]+/[\d.]+\s+v\s+(.*)$', stdout, re.MULTILINE)
    statements = ' '.join(lines)
    matches = re.findall(r'<instantiation\b[^>]*>.*?</instantiation>', statements, re.DOTALL)
    solution = ET.fromstring(matches[index])
    variable_ids = solution.findtext('list').split()
    values = []
    for token in solution.findtext('values').split():
        if token == '*':
            values.append(None)
        else:
            number, _, repetitions = token.partition('x')
            values.extend([int(number)] * int(repetitions or 1))
    if variable_ids == ['x[]']:
        variable_ids = [f'x[{i}]' for i in range(len(base_ids))]
    mapped = {}
    for name, value in zip(variable_ids, values, strict=True):
        idx = re.fullmatch(r'x\[(\d+)\]', name)
        source_id = base_ids[int(idx[1])] if idx and int(idx[1]) < len(base_ids) else name
        if source_id in mapped:
            raise ValueError(f'Duplicate witness variable {source_id}')
        mapped[source_id] = value
    return [mapped[name] for name in target_ids]


def verify_certificate(name, row, xmls, page):
    rec = row['witness']
    base_name = 'Rlfap-%s-%s' % re.search(r'(graph|scen)-?(\d+)', rec['trace_instance']).groups()
    base_ids = list(XmlOracle(xmls[base_name]).domains)
    oracle = XmlOracle(xmls[name])
    plan = _source_plan(page, rec['instantiation'], base_ids, list(oracle.domains))
    digest = sha256(' '.join(map(str, plan)).encode('ascii')).hexdigest()
    if digest != rec['certificate_sha256']:
        raise ValueError(f'Historical certificate hash mismatch for {name}')
    oracle.verify(plan)
    check(parse_case(xmls[name]), plan)


def replay(cache=DEFAULT_CACHE, split=None):
    manifest = json.loads((HERE / 'census.json').read_text())
    fetch(cache)
    xmls = dict(iter_xml(cache))
    pages = Path(cache) / 'competition-traces'
    pages.mkdir(parents=True, exist_ok=True)
    count = 0
    for name, row in manifest['cases'].items():
        if row['status'] != 'witnessed' or split is not None and row['split'] != split:
            continue
        url = row['witness']['trace']
        job = re.search(r'idjob=(\d+)$', url)[1]
        path = pages / f'{job}.html'
        if not path.is_file():
            with urlopen(url, timeout=45) as data:
                page = data.read(10_000_000)
            verify_certificate(name, row, xmls, page)
            with NamedTemporaryFile(dir=pages, delete=False) as tmp:
                tmp.write(page)
            Path(tmp.name).replace(path)
        else:
            verify_certificate(name, row, xmls, path.read_bytes())
        count += 1
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=DEFAULT_CACHE)
    parser.add_argument('--split', choices=('development', 'confirmation'))
    args = parser.parse_args()
    print(f'Checked {replay(args.cache, args.split)} historical witness assignments.')
