"""Install the verified desktop package for the current user without administrator access."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

HERE = Path(__file__).resolve().parent
VERSION = '0.1.5'
PACKAGE = HERE / 'build' / f'home-wifi-planner_{VERSION}_all.deb'
PACKAGE_SHA256 = 'bbd56d687f64b4bce4cb189ba1f55010731bdabff14911a6af46e38a0f0db8e6'
MARKER = 'Managed by Home Wi-Fi Planner local installer'
DESKTOP_ID = 'org.missionlab.HomeWifiPlanner.desktop'


def desktop_argument(value):
    """Apply both Desktop Entry string escaping and Exec argument quoting."""
    if any(c in value for c in '\x00\n\r\t'):
        raise ValueError('Installation paths cannot contain control characters')
    quoted = ''.join('\\' + c if c in '"`$\\' else c for c in value.replace('%', '%%'))
    return '"' + quoted.replace('\\', '\\\\') + '"'


def verify_package(package):
    data = package.read_bytes()
    if sha256(data).hexdigest() != PACKAGE_SHA256:
        raise ValueError(f'Package differs from the verified {VERSION} build')
    return data


def verify_identity(package):
    info = subprocess.check_output(['dpkg-deb', '-f', str(package), 'Package', 'Version', 'Architecture'], text=True)
    expected = {'Package: home-wifi-planner', f'Version: {VERSION}', 'Architecture: all'}
    if set(info.splitlines()) != expected:
        raise ValueError('Unexpected package identity')


def regular_text(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'r') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise FileExistsError(f'Refusing to read a special output file: {path}')
        return stream.read()


def managed(path):
    if path.is_symlink():
        raise FileExistsError(f'Refusing to replace a symbolic link: {path}')
    if path.exists():
        line = 'X-MissionLab-Managed=' + MARKER if path.suffix == '.desktop' else '# ' + MARKER
        if line not in regular_text(path).splitlines():
            raise FileExistsError(f'An existing file is not managed by this installer: {path}')


def managed_receipt(path):
    if path.is_symlink():
        raise FileExistsError(f'Refusing a symbolic receipt: {path}')
    if path.exists():
        try:
            receipt = json.loads(regular_text(path))
        except (ValueError, UnicodeError):
            receipt = None
        if not isinstance(receipt, dict) or receipt.get('installer') != MARKER:
            raise FileExistsError(f'An existing receipt is not managed by this installer: {path}')


def release_inventory(root):
    result = {}
    for path in (root, *root.rglob('*')):
        info = path.lstat()
        name = str(path.relative_to(root))
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISDIR(info.st_mode):
            result[name] = ('directory', mode)
        elif stat.S_ISREG(info.st_mode):
            result[name] = ('file', mode, sha256(path.read_bytes()).hexdigest())
        else:
            raise FileExistsError(f'The release contains a link or special entry: {path}')
    return result


def atomic_managed(path, content, mode):
    managed(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(content.encode())
        stream.flush()
        os.fchmod(stream.fileno(), mode)
    try:
        managed(path)
        if path.exists():
            temporary.replace(path)
        else:
            os.link(temporary, path)  # No existing user file can be replaced here.
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def installation_lock(prefix):
    prefix.mkdir(parents=True, exist_ok=True)
    fd = os.open(prefix / '.install.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise FileExistsError('The installation lock is not a single user-owned regular file')
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def install(prefix, bin_dir, applications, package=PACKAGE):
    prefix, bin_dir, applications = (Path(p).expanduser().absolute() for p in (prefix, bin_dir, applications))
    launcher = bin_dir / 'home-wifi-planner'
    entry = applications / DESKTOP_ID
    for path in (prefix, launcher, entry):
        desktop_argument(str(path))
    package_data = verify_package(package)
    subprocess.run(['/usr/bin/python3', '-EsB', '-c',
                    "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk"], check=True)
    managed(launcher)
    managed(entry)
    receipt_path = prefix / 'installed.json'
    managed_receipt(receipt_path)
    release = prefix / f'{VERSION}-{PACKAGE_SHA256[:12]}'
    if release.is_symlink():
        raise FileExistsError(f'Refusing a symbolic release directory: {release}')
    script = release / 'usr/share/home-wifi-planner/wifi_planner.py'
    with installation_lock(prefix):
        managed_receipt(receipt_path)
        with TemporaryDirectory(prefix='.staging-', dir=prefix) as folder:
            verified_package = Path(folder) / 'verified.deb'
            verified_package.write_bytes(package_data)
            verify_identity(verified_package)
            staging = Path(folder) / 'release'
            staging.mkdir()
            subprocess.run(['dpkg-deb', '-x', str(verified_package), str(staging)], check=True)
            if release.exists():
                # A repeated install must not accept modified or extra release files.
                if release_inventory(staging) != release_inventory(release):
                    raise FileExistsError(f'The installed release has local changes: {release}')
            else:
                # Rename the complete extraction before exposing either launcher.
                staging.rename(release)
        command = '#!/bin/sh\n# ' + MARKER + '\nexec /usr/bin/python3 -EsB ' + shlex.quote(str(script)) + ' "$@"\n'
        desktop = '\n'.join(('[Desktop Entry]', 'Type=Application', 'Name=Home Wi-Fi Planner',
            'Comment=Compare supported 2.4 GHz channels using a local radio survey',
            'Exec=/usr/bin/python3 -EsB ' + desktop_argument(str(script)), 'Icon=network-wireless', 'Terminal=false',
            'Categories=Network;', 'Keywords=Wi-Fi;Wireless;Router;Channel;', 'StartupNotify=true',
            'X-MissionLab-Managed=' + MARKER, ''))
        if shutil.which('desktop-file-validate'):
            with NamedTemporaryFile(suffix='.desktop', mode='w') as candidate:
                candidate.write(desktop)
                candidate.flush()
                subprocess.run(['desktop-file-validate', candidate.name], check=True)
        atomic_managed(launcher, command, 0o755)
        atomic_managed(entry, desktop, 0o644)
        receipt = {'installer':MARKER, 'version':VERSION, 'package_sha256':PACKAGE_SHA256, 'release':str(release),
                   'launcher':str(launcher), 'desktop_entry':str(entry)}
        with NamedTemporaryFile(dir=prefix, mode='w', delete=False) as output:
            temporary = Path(output.name)
            json.dump(receipt, output, indent=2)
            output.write('\n')
        try:
            managed_receipt(receipt_path)
            if receipt_path.exists():
                temporary.replace(receipt_path)
            else:
                os.link(temporary, receipt_path)
        finally:
            temporary.unlink(missing_ok=True)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    share = Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    parser.add_argument('--prefix', type=Path, default=share/'mission-lab/home-wifi-planner')
    parser.add_argument('--bin-dir', type=Path, default=Path.home()/'.local/bin')
    parser.add_argument('--applications-dir', type=Path, default=share/'applications')
    args = parser.parse_args()
    try:
        receipt = install(args.prefix, args.bin_dir, args.applications_dir)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'Installation failed: {exc}\n')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()
