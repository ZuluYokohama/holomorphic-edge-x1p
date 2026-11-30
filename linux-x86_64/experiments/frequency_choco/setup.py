"""Install pinned, unmodified Choco and Temurin releases and compile the worker."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256, file_digest
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

CACHE = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'nw-engine-pro' / 'frequency-choco'
SOURCE = Path(__file__).with_name('FrequencyChoco.java')
JDK_NAME = 'OpenJDK17U-jdk_x64_linux_hotspot_17.0.21.1_2.tar.gz'
JDK_SHA = '0b0ac5eab6db6abaec68c9913bcddb31321e5da411c45073d520d9c125e6f7b4'
JDK_URL = 'https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.21.1%2B2/' + JDK_NAME
JAR_NAME = 'choco-solver-6.0.2-light.jar'
JAR_SHA = 'ed53cc1ca430ee4fe47560dc84783fb60b3cf4d05d9c075db8ad87cc21f8f6d8'
JAR_URL = 'https://github.com/chocoteam/choco-solver/releases/download/v6.0.2/' + JAR_NAME
JVM_FLAGS = ('-XX:ActiveProcessorCount=1', '-XX:+UseSerialGC', '-Xms32m', '-Xmx384m')
JAVAC_FLAGS = ('--release', '17', '-encoding', 'UTF-8', '-g:none')


def _hash(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _asset(cache, tmp, name, url, digest):
    target = cache / name
    if target.is_file() and _hash(target) == digest:
        return target
    staging = tmp / name
    with urlopen(Request(url, headers={'User-Agent': 'nw-engine-pro-source-replay'}), timeout=90) as response, staging.open('wb') as output:
        shutil.copyfileobj(response, output)
    if _hash(staging) != digest:
        raise ValueError(f'Publisher hash mismatch for {name}')
    staging.replace(target)
    return target


@contextmanager
def _locked(cache):
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (cache / 'setup.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with TemporaryDirectory(dir=cache) as tmp:
            yield Path(tmp)


def install(cache=CACHE):
    cache = Path(cache)
    with _locked(cache) as tmp:
        archive = _asset(cache, tmp, JDK_NAME, JDK_URL, JDK_SHA)
        jar = _asset(cache, tmp, JAR_NAME, JAR_URL, JAR_SHA)
        jdk = cache / ('jdk-' + JDK_SHA[:16])
        if not jdk.is_dir():
            unpack = tmp / 'jdk'
            unpack.mkdir()
            with tarfile.open(archive) as stream:
                stream.extractall(unpack, filter='data')
            extracted, = unpack.iterdir()
            if not (extracted / 'bin' / 'javac').is_file():
                raise ValueError('Expected the pinned JDK compiler')
            extracted.replace(jdk)
    return jdk, jar


def build(cache=CACHE):
    jdk, jar = install(cache)
    cache = Path(cache)
    key = sha256(SOURCE.read_bytes() + repr((JDK_SHA, JAR_SHA, JAVAC_FLAGS)).encode()).hexdigest()
    classes = cache / ('classes-' + key)
    with _locked(cache) as tmp:
        if not classes.is_dir():
            staging = tmp / 'classes'
            staging.mkdir()
            subprocess.run([str(jdk / 'bin/javac'), *JAVAC_FLAGS, '-cp', str(jar), '-d', str(staging), str(SOURCE)], check=True)
            staging.replace(classes)
    java = jdk / 'bin/java'
    info = {'java': str(java), 'jar': str(jar), 'classes': str(classes), 'jdk_sha256': JDK_SHA,
            'jar_sha256': JAR_SHA, 'java_source_sha256': _hash(SOURCE), 'jvm_flags': list(JVM_FLAGS),
            'javac_flags': list(JAVAC_FLAGS), 'class_sha256': _hash(classes / 'FrequencyChoco.class'),
            'compiler': subprocess.check_output([str(jdk / 'bin/javac'), '-version'], text=True).strip(),
            'runtime': subprocess.check_output([str(java), '-version'], stderr=subprocess.STDOUT, text=True).strip()}
    return info
