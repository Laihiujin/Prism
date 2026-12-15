"""Install a pinned, local-only TryCua driver without running its setup script."""
from __future__ import annotations

import hashlib
import io
import os
import platform
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path


VERSION = "0.67.0"
ASSETS = {
    "x86_64": "1271252f549111658f1156b854411ca55e981e87a38d037ea2c31e2489552aa8",
    "arm64": "c5b8dffb508a1f14fd95991254597d3eabad1d5d6d3376f13286e46cc9441f37",
}
MAX_BYTES = 48 * 1024 * 1024


def unpack_driver(archive: bytes, sha256: str) -> bytes:
    if len(archive) > MAX_BYTES or hashlib.sha256(archive).hexdigest() != sha256:
        raise ValueError("TryCua release archive failed SHA-256 validation")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        member = tar.getmember("cua-driver")
        if not member.isfile() or not 0 < member.size <= 128 * 1024 * 1024:
            raise ValueError("Unexpected driver archive layout")
        binary = tar.extractfile(member)
        if binary is None:
            raise ValueError("Missing driver binary")
        return binary.read()


def install(target: Path, archive_file: Path | None = None) -> Path:
    arch = {"aarch64": "arm64", "amd64": "x86_64"}.get(platform.machine(), platform.machine())
    if sys.platform != "linux" or arch not in ASSETS:
        raise RuntimeError("This packaged installer is for glibc Linux amd64 or arm64")
    asset = f"cua-driver-rs-{VERSION}-linux-{arch}-binary.tar.gz"
    url = f"https://github.com/trycua/cua/releases/download/cua-driver-rs-v{VERSION}/{asset}"
    with (archive_file.open("rb") if archive_file else urllib.request.urlopen(url, timeout=60)) as src:
        binary = unpack_driver(src.read(MAX_BYTES + 1), ASSETS[arch])
    target.mkdir(parents=True, exist_ok=True)
    dest = target / "cua-driver"
    if dest.is_symlink():
        raise RuntimeError("Unexpected symlink at the driver destination")
    with tempfile.NamedTemporaryFile(dir=target, delete=False) as tmp:
        name = Path(tmp.name)
        tmp.write(binary)
    try:
        name.chmod(0o755)
        os.replace(name, dest)
    finally:
        name.unlink(missing_ok=True)
    return dest


if __name__ == "__main__":
    source = Path(sys.argv[2]) if len(sys.argv) == 3 else None
    print(install(Path(sys.argv[1]), source))
