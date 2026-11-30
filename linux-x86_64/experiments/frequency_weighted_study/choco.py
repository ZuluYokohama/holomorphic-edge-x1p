"""Weighted payload on the pinned Choco engine's persistent transport.

A benchmark worker owns exactly one JVM. This adapter prepares its own Java
classes, then uses the existing parent-death handling and nonblocking I/O.
"""
from array import array
from hashlib import sha256
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from time import monotonic_ns

from experiments.frequency_choco import engine as transport
from experiments.frequency_choco import setup

SOURCE = Path(__file__).with_name('FrequencyChoco.java')
JVM_FLAGS = ('-XX:ActiveProcessorCount=1', '-XX:+UseSerialGC', '-Xms32m', '-Xmx2g')


def prepare():
    jdk, jar = setup.install()
    key = sha256(SOURCE.read_bytes() + repr((setup.JDK_SHA, setup.JAR_SHA, setup.JAVAC_FLAGS)).encode()).hexdigest()
    classes = setup.CACHE / ('weighted-classes-' + key)
    with setup._locked(setup.CACHE) as tmp:
        if not classes.is_dir():
            staging = tmp / 'classes'
            staging.mkdir()
            subprocess.run([str(jdk/'bin/javac'), *setup.JAVAC_FLAGS, '-cp', str(jar), '-d', str(staging), str(SOURCE)], check=True)
            staging.replace(classes)
    info = {'java':str(jdk/'bin/java'), 'jar':str(jar), 'classes':str(classes), 'jdk_sha256':setup.JDK_SHA,
            'jar_sha256':setup.JAR_SHA, 'java_source_sha256':sha256(SOURCE.read_bytes()).hexdigest(),
            'jvm_flags':list(JVM_FLAGS), 'javac_flags':list(setup.JAVAC_FLAGS),
            'class_sha256':sha256((classes/'FrequencyChoco.class').read_bytes()).hexdigest(),
            'setpriv':shutil.which('setpriv')}
    if not info['setpriv']:
        raise RuntimeError('The Choco worker requires setpriv for parent-death handling')
    transport._prepared = info
    return dict(info)


start, close, is_running = transport.start, transport.close, transport.is_running


def payload(case, deadline_ns):
    body = bytearray(struct.pack('>iiiq', len(case['domains']), len(case['rules']), len(case['costs']), case['budget']))
    for row in case['domains']:
        words = array('i', [len(row), *row])
        if sys.byteorder == 'little':
            words.byteswap()
        body.extend(words.tobytes())
    for i, (u, v, op, gap) in enumerate(case['rules']):
        if i % 64 == 0 and monotonic_ns() >= deadline_ns:
            raise TimeoutError
        body.extend(struct.pack('>iiii', u, v, {'eq':0, 'gt':1, 'ne':2}[op], gap))
    for i, (u, v, w0, w1) in enumerate(case['costs']):
        if i % 64 == 0 and monotonic_ns() >= deadline_ns:
            raise TimeoutError
        body.extend(struct.pack('>iiqq', u, v, w0, w1))
    if len(body) + 8 > transport.MAX_FRAME:
        raise ValueError('Weighted request exceeds the Choco frame limit')
    return body


def solve(case, deadline_ns, publish):
    if not is_running():
        raise RuntimeError('Start Choco before the measured request')
    try:
        body = payload(case, deadline_ns)
        remaining = deadline_ns - monotonic_ns()
        if remaining <= 0:
            return 'UNKNOWN'
        transport._send(struct.pack('>Iq', len(body) + 8, remaining) + body, deadline_ns)
        status, = struct.unpack('>i', transport._read(4, deadline_ns))
        if status == 1:
            count, = struct.unpack('>i', transport._read(4, deadline_ns))
            if count != len(case['domains']):
                raise ValueError('Unexpected answer length')
            plan = [x[0] for x in struct.iter_unpack('>i', transport._read(4 * count, deadline_ns))]
        elif status not in (2, 3):
            raise ValueError('Unexpected Choco response')
    except TimeoutError:
        close()
        return 'UNKNOWN'
    except (BrokenPipeError, EOFError, ValueError):
        close()
        raise
    if monotonic_ns() >= deadline_ns:
        return 'UNKNOWN'
    if status == 1:
        publish(plan)
        return 'FEASIBLE'
    return 'INFEASIBLE' if status == 2 else 'UNKNOWN'
