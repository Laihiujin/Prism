"""Verified project-private temporary space for Python, Node and browsers."""
from __future__ import annotations
import os
import tempfile
import uuid
from pathlib import Path

# Filesystems that are usable but slow for browser scratch IO (hundreds of small
# files per page load). runtime-data is bind-mounted from a Windows drive in the
# dev Docker stack, so it shows up as 9p/drvfs inside the container.
_SLOW_TEMP_FSTYPES = frozenset({
    "9p", "cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.drvfs", "drvfs",
    "virtiofs", "sshfs", "fuse.sshfs", "fuse.osxfs", "davfs",
})


def _is_slow_temp_fs(folder: Path) -> bool:
    """True when the folder lives on a network/slow-fs mount (best effort)."""
    if os.name != "posix":
        return False
    try:
        target = str(folder.resolve())
    except Exception:
        target = str(folder)
    try:
        with open("/proc/mounts", encoding="utf-8", errors="replace") as stream:
            lines = stream.readlines()
    except OSError:
        return False
    best_mount, best_type = "", ""
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mount_point, fstype = parts[1], parts[2]
        mount_point = mount_point.replace("\\040", " ")
        if target == mount_point or target.startswith(mount_point.rstrip("/") + "/"):
            if len(mount_point) >= len(best_mount):
                best_mount, best_type = mount_point, fstype
    return best_type in _SLOW_TEMP_FSTYPES


def _usable_system_temp(project_folder: Path) -> Path | None:
    """First writable system temp dir that is not the project folder itself."""
    candidates: list[str] = []
    for name in ("TMPDIR", "TEMP", "TMP"):
        candidates.append(os.environ.get(name) or "")
    try:
        candidates.append(tempfile.gettempdir())
    except Exception:
        pass
    candidates.extend(["/tmp", "/var/tmp"])
    seen: set[str] = set()
    for raw in candidates:
        if not raw:
            continue
        candidate = Path(raw)
        try:
            if candidate.resolve() == project_folder.resolve():
                continue
        except Exception:
            pass
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        probe = candidate / (".prism-temp-probe-" + uuid.uuid4().hex)
        try:
            with probe.open("xb") as stream:
                stream.write(b"prism-temp-probe")
            ok = probe.read_bytes() == b"prism-temp-probe"
        except OSError:
            ok = False
        finally:
            probe.unlink(missing_ok=True)
        if ok:
            return candidate
    return None


def ensure_project_temp(app_root: Path | None = None) -> Path:
    root = app_root or Path(__file__).resolve().parents[2]
    data = Path(os.getenv("PRISM_RUNTIME_DATA_DIR") or root / "runtime-data")
    folder = data / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    probe = folder / (".prism-temp-" + uuid.uuid4().hex)
    try:
        with probe.open("xb") as stream:
            stream.write(b"prism-temp-probe")
        if probe.read_bytes() != b"prism-temp-probe":
            raise OSError("runtime temp read-back mismatch")
    finally:
        probe.unlink(missing_ok=True)

    # The project folder is the default: it is private to the app and stays
    # writable on locked-down hosts. Two exceptions hand it back to the system:
    #
    # 1. PRISM_PROJECT_TEMP=1 forces the project folder explicitly.
    # 2. The folder sits on a network/9p mount. Chromium puts its profile
    #    scratch dir under TEMP and does heavy small-file IO while rendering the
    #    Douyin QR login. Measured in the dev Docker stack: 9p -> page load
    #    9-11s and QR after 50-95s (times out the 30s wait), local overlay ->
    #    1.1s and QR after 3-5s. Same code, only TEMP differs.
    force_project = str(os.getenv("PRISM_PROJECT_TEMP", "")).strip().lower() in {
        "1", "true", "yes", "y", "on", "force",
    }
    chosen: Path = folder
    if not force_project and _is_slow_temp_fs(folder):
        fallback = _usable_system_temp(folder)
        if fallback is not None:
            chosen = fallback

    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(chosen)
    # Imported libraries may have cached an unusable host temp directory.
    tempfile.tempdir = str(chosen)
    return folder