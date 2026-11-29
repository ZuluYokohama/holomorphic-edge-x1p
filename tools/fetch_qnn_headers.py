"""Stage pinned QAIRT 2.51 headers and notices using bounded HTTPS ZIP ranges."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

VERSION = "2.51.0.260929"
SOURCE = (
    "https://softwarecenter.qualcomm.com/api/download/software/sdks/"
    f"Qualcomm_AI_Runtime_Community/All/{VERSION}/v{VERSION}.zip"
)
ARCHIVE_BYTES = 2_971_497_940
PREFIX = f"qairt/{VERSION}/"
MAX_TRANSFER = 16 * 1024 * 1024
MAX_EXPANDED = 8 * 1024 * 1024
BLOCK_BYTES = 1024 * 1024
MANIFEST_SHA256 = "711454889c910a1870caa57699113a98177d04170ae52ecc1e56c8df1d625ee1"
PINS = {
    "include/QNN/QnnInterface.h": "30328de582036b2ce31e38a5efb4c6aceb8f8c19c37fc0c69bab3686986097b5",
    "include/QNN/QnnCommon.h": "dbbf0ae66fd07f71e7cb44afcb66f87734e8db6ba19b8165d9bf995f3d2516af",
    "LICENSE.pdf": "ec1dccfdcba5c6e64126e84199b8362bf4999107bfa567ebe831dbb4c461692b",
    "NOTICE_WINDOWS.txt": "effcb274b3ed1316af67253f728a35e42dc277b2c46005ebba12b5277e35f00b",
}


class RangeArchive(io.RawIOBase):
    def __init__(self) -> None:
        self.position = 0
        self.blocks: dict[int, bytes] = {}
        self.transferred = 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = (0, self.position, ARCHIVE_BYTES)[whence]
        if base + offset < 0:
            raise ValueError("Negative archive offset")
        self.position = base + offset
        return self.position

    def read(self, size: int = -1) -> bytes:
        remaining = max(0, ARCHIVE_BYTES - self.position)
        remaining = remaining if size < 0 else min(size, remaining)
        if remaining > MAX_TRANSFER:
            raise ValueError("Archive read exceeds the transfer limit")
        pieces = []
        while remaining:
            block_id, offset = divmod(self.position, BLOCK_BYTES)
            block = self.blocks[block_id] if block_id in self.blocks else self._fetch(block_id)
            part = block[offset:offset + remaining]
            pieces.append(part)
            self.position += len(part)
            remaining -= len(part)
        return b"".join(pieces)

    def _fetch(self, block_id: int) -> bytes:
        start = block_id * BLOCK_BYTES
        count = min(BLOCK_BYTES, ARCHIVE_BYTES - start)
        end = start + count - 1
        if self.transferred + count > MAX_TRANSFER:
            raise ValueError("QAIRT header extraction exceeded its transfer limit")
        request = urllib.request.Request(SOURCE, headers={"Range": f"bytes={start}-{end}"})
        with urllib.request.urlopen(request, timeout=30) as response:
            expected = f"bytes {start}-{end}/{ARCHIVE_BYTES}"
            if response.status != 206 or response.headers.get("Content-Range") != expected:
                raise ValueError("Qualcomm did not return the pinned archive byte range")
            data = response.read(count + 1)
        if len(data) != count:
            raise ValueError("Incomplete Qualcomm archive range")
        self.blocks[block_id] = data
        self.transferred += count
        return data


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_digest(hashes: dict[str, str]) -> str:
    return digest(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def verify_staged(destination: Path) -> None:
    manifest_path = destination / "headers-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("version") != VERSION or manifest.get("source") != SOURCE:
        raise ValueError("QAIRT header manifest identity differs from the pinned package")
    hashes = manifest.get("sha256")
    if not isinstance(hashes, dict) or manifest_digest(hashes) != MANIFEST_SHA256:
        raise ValueError("QAIRT header manifest content differs from the pinned package")
    found = {
        path.relative_to(destination).as_posix(): path
        for path in destination.rglob("*")
        if path.is_file() and path != manifest_path
    }
    if found.keys() != hashes.keys() or sum(path.stat().st_size for path in found.values()) > MAX_EXPANDED:
        raise ValueError("QAIRT header files differ from the pinned package")
    for relative, path in found.items():
        if digest(path.read_bytes()) != hashes[relative]:
            raise ValueError(f"Unexpected SHA-256 for {relative}")


def stage(destination: Path) -> None:
    archive = RangeArchive()
    with zipfile.ZipFile(archive) as sdk:
        files = {}
        for member in sdk.infolist():
            if not member.filename.startswith(PREFIX) or member.is_dir():
                continue
            relative = member.filename.removeprefix(PREFIX)
            if relative not in PINS and not (relative.startswith("include/QNN/") and relative.endswith(".h")):
                continue
            parts = PurePosixPath(relative).parts
            if any(part in {".", ".."} or "\\" in part or ":" in part for part in parts) or relative in files:
                raise ValueError("Unexpected SDK archive member")
            files[relative] = member
        if not PINS.keys() <= files.keys() or sum(member.file_size for member in files.values()) > MAX_EXPANDED:
            raise ValueError("QAIRT header selection differs from the pinned package")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="qairt-stage-", dir=destination.parent) as temporary:
            staged = Path(temporary) / "sdk"
            hashes = {}
            for relative, member in files.items():
                data = sdk.read(member)
                hashes[relative] = digest(data)
                if relative in PINS and hashes[relative] != PINS[relative]:
                    raise ValueError(f"Unexpected SHA-256 for {relative}")
                output = staged / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(data)
            if manifest_digest(hashes) != MANIFEST_SHA256:
                raise ValueError("QAIRT header selection differs from the pinned manifest")
            manifest = {"version": VERSION, "source": SOURCE, "sha256": hashes}
            (staged / "headers-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            os.rename(staged, destination)
    print(f"Staged {len(files)} QAIRT members from {archive.transferred} network bytes into {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    destination = args.out.resolve()
    try:
        if destination.exists():
            verify_staged(destination)
            print(f"Verified QAIRT {VERSION} headers at {destination}")
        else:
            stage(destination)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"QAIRT headers unavailable: {error}\n")


if __name__ == "__main__":
    main()
