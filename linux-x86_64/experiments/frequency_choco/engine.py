"""One persistent, single-request Choco worker per benchmark Python process."""
import atexit
from array import array
import os
import select
import shutil
import struct
import subprocess
import sys
from time import monotonic_ns

from . import setup

WARMUP = {'domains': [[1, 3], [2, 4]], 'prior': [1, 2], 'max_retunes': 2, 'rules': [[0, 1, 'eq', 1]]}
MAX_FRAME = 16 * 1024 * 1024
_prepared = None
_process = None


def prepare():
    global _prepared
    if _prepared is None:
        _prepared = setup.build()
        setpriv = shutil.which('setpriv')
        if not setpriv:
            raise RuntimeError('This Linux worker needs util-linux setpriv for its parent-death signal')
        _prepared['setpriv'] = setpriv
        _prepared['setpriv_version'] = subprocess.check_output([setpriv, '--version'], text=True).strip()
    return dict(_prepared)


def is_running():
    return _process is not None and _process.poll() is None


def close():
    global _process
    child, _process = _process, None
    if child is None:
        return
    if child.poll() is None:
        child.kill()
    child.wait()
    child.stdin.close()
    child.stdout.close()


def _ready(fd, write, deadline_ns):
    remaining = (deadline_ns - monotonic_ns()) / 1e9
    if remaining <= 0:
        raise TimeoutError
    readers, writers, _ = select.select([] if write else [fd], [fd] if write else [], [], remaining)
    if not (readers or writers):
        raise TimeoutError


def _send(data, deadline_ns):
    fd = _process.stdin.fileno()
    view = memoryview(data)
    while view:
        _ready(fd, True, deadline_ns)
        try:
            view = view[os.write(fd, view):]
        except BlockingIOError:
            continue


def _read(size, deadline_ns):
    fd = _process.stdout.fileno()
    result = bytearray()
    while len(result) < size:
        _ready(fd, False, deadline_ns)
        try:
            data = os.read(fd, size - len(result))
        except BlockingIOError:
            continue
        if not data:
            raise EOFError('Choco worker exited before completing its response')
        result.extend(data)
    return result


def start():
    global _process
    if is_running():
        raise RuntimeError('A Choco worker is already running')
    if _prepared is None:
        raise RuntimeError('Prepare Choco before starting a JVM')
    close()
    info = _prepared
    jvm_flags = list(info.get('jvm_flags', setup.JVM_FLAGS))
    command = [info['setpriv'], '--pdeathsig', 'KILL', '--', info['java'], *jvm_flags, '-cp',
               os.pathsep.join((info['classes'], info['jar'])), 'FrequencyChoco', str(os.getpid())]
    started = monotonic_ns()
    _process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    try:
        os.set_blocking(_process.stdin.fileno(), False)
        os.set_blocking(_process.stdout.fileno(), False)
        if _read(4, started + 15_000_000_000) != b'CHO6':
            raise RuntimeError('Invalid Choco version handshake')
    except BaseException:
        close()
        raise
    return {'startup_ns': monotonic_ns() - started, 'pid': _process.pid, 'jvm_flags': jvm_flags}


def _payload(case, deadline_ns):
    domains, rules = case['domains'], case['rules']
    if len(case['prior']) != len(domains) or case['max_retunes'] < len(domains):
        raise ValueError('Expected a neutral retune objective')
    data = array('i', [len(domains), len(rules)])
    if data.itemsize != 4:
        raise RuntimeError('Expected 32-bit C int payload words')
    for row in domains:
        data.append(len(row))
        data.extend(row)
    for i, (u, v, op, gap) in enumerate(rules):
        if i % 128 == 0 and monotonic_ns() >= deadline_ns:
            raise TimeoutError
        if op not in ('eq', 'gt') or gap < 0 or not 0 <= u < len(domains) or not 0 <= v < len(domains):
            raise ValueError('Unsupported RLFAP distance rule')
        data.extend((u, v, int(op == 'gt'), gap))
    if sys.byteorder == 'little':
        data.byteswap()
    payload = data.tobytes()
    if len(payload) + 8 > MAX_FRAME:
        raise ValueError('Request exceeds the Choco frame limit')
    return payload


def solve(case, deadline_ns, publish):
    if not is_running():
        raise RuntimeError('Start a Choco worker outside the measured request')
    if monotonic_ns() >= deadline_ns:
        return 'UNKNOWN'
    try:
        payload = _payload(case, deadline_ns)
    except TimeoutError:
        return 'UNKNOWN'
    remaining = deadline_ns - monotonic_ns()
    if remaining <= 0:
        return 'UNKNOWN'
    try:
        _send(struct.pack('>Iq', len(payload) + 8, remaining) + payload, deadline_ns)
        status, = struct.unpack('>i', _read(4, deadline_ns))
        if status == 1:
            n, = struct.unpack('>i', _read(4, deadline_ns))
            if n != len(case['domains']):
                raise ValueError('Unexpected Choco assignment length')
            answer = [v[0] for v in struct.iter_unpack('>i', _read(n * 4, deadline_ns))]
        elif status not in (2, 3, 4):
            raise ValueError('Invalid Choco response code')
    except TimeoutError:
        close()  # An incomplete response can never be reused for another request.
        return 'UNKNOWN'
    except (BrokenPipeError, EOFError, ValueError):
        close()
        raise
    if monotonic_ns() >= deadline_ns:
        return 'UNKNOWN'
    if status == 1:
        publish(answer)
        return 'FEASIBLE'
    return {2: 'INFEASIBLE', 3: 'UNKNOWN', 4: 'INVALID'}[status]


def warmup():
    plans = []
    began = monotonic_ns()
    status = solve(WARMUP, began + 5_000_000_000, plans.append)
    if status != 'FEASIBLE' or len(plans) != 1:
        raise RuntimeError('Choco failed the fixed synthetic warmup')
    left, right = plans[0]
    if left not in (1, 3) or right not in (2, 4) or abs(left - right) != 1:
        raise ValueError('Choco warmup witness failed verification')
    return {'warmup_ns': monotonic_ns() - began, 'warmup_status': status, 'warmup_requests': 1}


atexit.register(close)
