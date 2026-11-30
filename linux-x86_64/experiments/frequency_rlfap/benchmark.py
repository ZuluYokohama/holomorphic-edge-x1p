"""Lossless compact input for the 69 XCSP3 RLFAP CSPs, with an XML-level verifier."""
from hashlib import sha256
from io import BytesIO
import json
import lzma
from pathlib import Path
import tarfile
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from xml.etree import ElementTree as ET

ARCHIVE = 'Rlfap.tgz'
URL = 'https://www.cril.univ-artois.fr/~lecoutre/seriesSiteXCSP/Rlfap.tgz'
DIGEST = '2d8851aa35f4797ec7053b2bf8fd269e7890911238c33f55baa037adc1a464d9'
DEFAULT_CACHE = Path.home() / '.cache' / 'nw-engine-pro' / 'rlfap'
EXPRESSIONS = {'eq(dist(%0,%1),%2)': 'eq', 'gt(dist(%0,%1),%2)': 'gt'}


def fetch(cache=DEFAULT_CACHE):
    directory = Path(cache)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ARCHIVE
    if path.exists() and sha256(path.read_bytes()).hexdigest() == DIGEST:
        return path
    with urlopen(URL, timeout=45) as stream:
        data = stream.read(560000)
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError('RLFAP archive digest mismatch')
    with NamedTemporaryFile(dir=directory, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(path)
    return path


def iter_xml(cache=DEFAULT_CACHE):
    """Yield each original uncompressed XML as bytes without extracting an archive path."""
    data = (Path(cache) / ARCHIVE).read_bytes()
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError('RLFAP archive digest mismatch')
    with tarfile.open(fileobj=BytesIO(data), mode='r:gz') as archive:
        members = sorted((m for m in archive if m.isfile()), key=lambda m: m.name)
        if len(members) != 69:
            raise ValueError('Unexpected XCSP3 release size')
        for member in members:
            if not member.name.endswith('.xml.lzma'):
                raise ValueError(f'Unexpected XCSP3 member {member.name}')
            yield Path(member.name).name.removesuffix('.xml.lzma'), lzma.decompress(archive.extractfile(member).read())


def parse_case(xml):
    root = ET.fromstring(xml)
    if root.tag != 'instance' or root.attrib != {'format': 'XCSP3', 'type': 'CSP'}:
        raise ValueError('Expected an XCSP3 CSP')
    if [x.tag for x in root] != ['variables', 'constraints']:
        raise ValueError('Unexpected XCSP3 section')
    indexes, domains = {}, []
    for var in root[0]:
        if var.tag != 'var' or set(var.attrib) not in ({'id'}, {'id', 'as'}) or len(var):
            raise ValueError('Unexpected XCSP3 variable')
        name = var.attrib['id']
        if name in indexes:
            raise ValueError(f'Duplicate variable {name}')
        alias = var.get('as')
        if alias is None:
            values = list(map(int, var.text.split()))
        elif alias in indexes and not (var.text or '').strip():
            values = domains[indexes[alias]].copy()
        else:
            raise ValueError(f'Invalid domain alias for {name}')
        if not values or len(values) != len(set(values)):
            raise ValueError(f'Invalid domain for {name}')
        indexes[name] = len(domains)
        domains.append(values)
    rules = []
    for group in root[1]:
        if group.tag != 'group' or group.attrib or not len(group) or group[0].tag != 'intension':
            raise ValueError('Unsupported XCSP3 constraint')
        op = EXPRESSIONS[group[0].text.strip()]
        for arg in group[1:]:
            if arg.tag != 'args' or arg.attrib or len(arg):
                raise ValueError('Unsupported XCSP3 group arguments')
            left, right, threshold = arg.text.split()
            rules.append([indexes[left], indexes[right], op, int(threshold)])
    return {'domains': domains, 'prior': [d[0] for d in domains], 'max_retunes': len(domains), 'rules': rules}


def check(case, channels):
    """Return the constant feasibility objective, raising for an invalid plan."""
    if type(channels) not in (list, tuple) or len(channels) != len(case['domains']):
        raise ValueError('Expected one channel per source variable')
    for value, domain in zip(channels, case['domains'], strict=True):
        if type(value) is not int or value not in domain:
            raise ValueError('Value outside discrete domain')
    for left, right, op, bound in case['rules']:
        distance = abs(channels[left] - channels[right])
        if (op == 'eq' and distance != bound) or (op == 'gt' and distance <= bound):
            raise ValueError('Frequency separation violated')
        if op not in ('eq', 'gt'):
            raise ValueError('Unknown frequency rule')
    return 0


class XmlOracle:
    """Read source identifiers, domain aliases and original predicates without the adapter."""

    def __init__(self, xml, label='unlabelled'):
        self.label = label
        root = ET.fromstring(xml)
        self.domains = {}
        for var in root.findall('variables/var'):
            name = var.attrib['id']
            self.domains[name] = (self.domains[var.attrib['as']] if 'as' in var.attrib
                                  else frozenset(map(int, var.text.split())))
        self.equality, self.separation = [], []
        for group in root.findall('constraints/group'):
            expression = group.findtext('intension').strip()
            if expression == 'gt(dist(%0,%1),%2)':
                target = self.separation
            elif expression == 'eq(dist(%0,%1),%2)':
                target = self.equality
            else:
                raise ValueError(f'Unsupported source expression {expression}')
            for arg in group.findall('args'):
                a, b, bound = arg.text.split()
                target.append((a, b, int(bound)))

    def verify(self, channels):
        if type(channels) not in (list, tuple) or len(channels) != len(self.domains):
            raise ValueError('Source variable count mismatch')
        values = dict(zip(self.domains, channels, strict=True))
        for name, domain in self.domains.items():
            if type(values[name]) is not int or values[name] not in domain:
                raise ValueError('Source variable domain violated')
        for a, b, gap in self.equality:
            if values[a] - values[b] not in (-gap, gap):
                raise ValueError('Source equality violated')
        for a, b, minimum in self.separation:
            if values[b] - minimum <= values[a] <= values[b] + minimum:
                raise ValueError('Source strict separation violated')
        return 0


def verify_xml(xml, channels):
    oracle = XmlOracle(xml)
    try:
        oracle.verify(channels)
    except ValueError:
        return False
    return True


def build_cases(cache=DEFAULT_CACHE, split='development'):
    """Stream one case and its original-source verifier; never include a certificate."""
    if split not in ('development', 'confirmation'):
        raise ValueError('Use development or confirmation')
    manifest = json.loads(Path(__file__).with_name('census.json').read_text())
    for name, xml in iter_xml(cache):
        row = manifest['cases'][name]
        if row['split'] != split:
            continue
        if sha256(xml).hexdigest() != row['xml_sha256']:
            raise ValueError(f'Unexpected source XML for {name}')
        yield {'id': name, **parse_case(xml)}, XmlOracle(xml, row['status'])


def solver_input(case):
    return {key: case[key] for key in ('domains', 'rules', 'prior', 'max_retunes')}
