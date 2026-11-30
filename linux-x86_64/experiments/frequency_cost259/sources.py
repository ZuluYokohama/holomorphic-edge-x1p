"""Decode the published COST259 scenario and assignment files from a pinned private cache."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import gzip
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
DEFAULT_CACHE = Path.home() / '.cache' / 'nw-engine-pro' / 'cost259'
URL = 'https://fap.zib.de/problems/COST259/'
SOURCES = json.loads((HERE / 'sources.json').read_text())


def raw(cache, path, digest):
    data = (Path(cache) / path).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f'Source digest mismatch for {path}')
    return gzip.decompress(data).decode('latin1')


def fetch(cache=DEFAULT_CACHE):
    for rec in SOURCES.values():
        for name, digest in {rec['source']: rec['sha256'], **rec['plans']}.items():
            target = Path(cache) / name
            if target.is_file() and sha256(target.read_bytes()).hexdigest() == digest:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with urlopen(URL + name, timeout=45) as stream:
                data = stream.read()
            if sha256(data).hexdigest() != digest:
                raise ValueError(f'Unexpected publisher response for {name}')
            with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                tmp.write(data)
            Path(tmp.name).replace(target)


def _sections(text):
    # Published annotations contain punctuation, including delimiters for other fields.
    text = re.sub(r'\|[^|]*\|', 'annotation', text)
    text = re.sub(r'#[^\n]*', '', text)
    sections = re.split(r'(?m)^\s*(FORMAT|GENERAL_INFORMATION|CELLS|CELL_RELATIONS)\s*\{', text)
    if sections[0].strip():
        raise ValueError('Unexpected text before the COST format header')
    return {k: v.strip().removesuffix('}').strip() for k, v in zip(sections[1::2], sections[2::2], strict=True)}


def _fields(text):
    result = {}
    for part in text.split(';'):
        tokens = part.split()
        if tokens:
            name = tokens[0]
            if name in result:
                raise ValueError(f'Duplicate field {name}')
            result[name] = tokens[1:]
    return result


def _records(text, ids):
    pattern = re.compile((r'\s*(\d+)\s+' if ids == 2 else r'\s*') + r'(\d+)\s*\{([^{}]*)\}')
    position = 0
    for match in pattern.finditer(text):
        if text[position:match.start()].strip():
            raise ValueError('Unrecognized COST record')
        yield match.groups()
        position = match.end()
    if text[position:].strip():
        raise ValueError('Unrecognized COST record suffix')


@dataclass
class Source:
    identifier: str
    channels: frozenset
    cosite: int
    cocell: int
    handover: tuple
    significant: Decimal
    maximum: Decimal
    cells: dict
    relations: dict
    fixed: dict


def scenario(text):
    sections = _sections(text)
    if set(sections) != {'FORMAT', 'GENERAL_INFORMATION', 'CELLS', 'CELL_RELATIONS'}:
        raise ValueError('Unexpected scenario sections')
    gen = _fields(sections['GENERAL_INFORMATION'])
    if gen['DEMAND_MODEL'] != ['ABSOLUTE']:
        raise ValueError('Expected explicit carrier demand')
    low, high = map(int, re.findall(r'\d+', ''.join(gen['SPECTRUM'])))
    channels = frozenset(range(low, high + 1)) - set(map(int, gen.get('GLOBALLY_BLOCKED_CHANNELS', [])))
    cells = {}
    for idx, body in _records(sections['CELLS'], 1):
        site, sector, demand, extras = body.split(';', 3)
        info = _fields(extras)
        if info.keys() - {'LOC', 'LBC', 'CCS'} or int(idx) in cells:
            raise ValueError('Unknown or duplicate COST cell')
        cells[int(idx)] = (site.strip(), int(demand), frozenset(map(int, info.get('LBC', []))),
                           int(info['CCS'][0]) if 'CCS' in info else None)
    relations = {}
    for a, b, body in _records(sections['CELL_RELATIONS'], 2):
        key = (int(a), int(b))
        if key in relations or key[0] not in cells or key[1] not in cells:
            raise ValueError(f'Duplicate or unknown directed relation {key}')
        fields = _fields(body)
        if fields.keys() - {'DA', 'H', 'S'}:
            raise ValueError('Unsupported source interference metric')
        costs = tuple(map(Decimal, fields.get('DA', ())))
        if len(costs) > 2 or any(not 0 <= c <= 1 for c in costs):
            raise ValueError('Unexpected downlink rating')
        separation = int(fields['S'][0]) if 'S' in fields else None
        relations[key] = (separation, fields.get('H') == ['1'], costs)
    return Source(gen['SCENARIO_ID'][0], channels, int(gen['CO_SITE_SEPARATION'][0]),
                  int(gen['DEFAULT_CO_CELL_SEPARATION'][0]), tuple(map(int, gen['HANDOVER_SEPARATION'])),
                  Decimal(gen.get('MINIMAL_SIGNIFICANT_INTERFERENCE', ['0'])[0]),
                  Decimal(gen.get('MAXIMAL_TOLERABLE_INTERFERENCE', ['1'])[0]), cells, relations, {})


def plan(text):
    s = _sections(text)
    identifier = _fields(s['GENERAL_INFORMATION'])['SCENARIO_ID'][0]
    result = {}
    for i, body in _records(s['CELLS'], 1):
        if int(i) in result:
            raise ValueError('Duplicate cell in assignment')
        token = r'\(\s*(-|\d+)\s*,\s*([+01])\s*\)'
        found = re.findall(token, body)
        if re.sub(token, '', body).replace(';', '').strip():
            raise ValueError(f'Invalid channel assignment for cell {i}')
        result[int(i)] = [(None if n == '-' else int(n), status) for n, status in found]
    return identifier, result


def load(cache, name):
    rec = SOURCES[name]
    src = scenario(raw(cache, rec['source'], rec['sha256']))
    if name == 'SWISSCOM':
        path = next(p for p in rec['plans'] if p.endswith('/Swisscom.ass.gz'))
        _, original = plan(raw(cache, path, rec['plans'][path]))
        src.fixed = {(i, k): ch for i, row in original.items() for k, (ch, flag) in enumerate(row)
                     if flag == '0' and ch is not None}
    return src
