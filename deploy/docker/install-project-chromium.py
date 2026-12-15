#!/usr/bin/env python3
"""把 Linux 版 Fingerprint Chromium 装进项目组件目录。

登录二维码用的是项目内 Chromium，不是 Playwright 自带的 Chrome for Testing。
Firefox 由 ``python -m playwright install firefox`` 单独装到 patchright 目录。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PROVIDER = "fingerprint-chromium"
REPO = "adryfish/fingerprint-chromium"
ASSET_RE = re.compile(r"[-_]x86_64_linux\.tar\.xz$")
NAMES = {"chrome", "chromium", "ungoogled-chromium"}


def _mirror(url: str) -> str:
    """可选 GitHub 下载代理：国内直连 releases 常被截断。

    只改写下载地址，API 请求仍走官方（代理对 api.github.com 支持不稳定）。
    """
    proxy = os.environ.get("GITHUB_TARBALL_PROXY", "").strip().rstrip("/")
    if not proxy or not url.startswith("https://github.com/"):
        return url
    return f"{proxy}/{url}"


def browsers_root() -> Path:
    base = os.environ.get("PRISM_RUNTIME_DATA_DIR", "").strip()
    if not base:
        raise SystemExit("PRISM_RUNTIME_DATA_DIR is required")
    return Path(base) / "components" / "browsers"


def _download(url: str, destination: Path) -> str:
    digest = hashlib.sha256()
    request = urllib.request.Request(url, headers={"User-Agent": "Prism-docker-browser"})
    with urllib.request.urlopen(request, timeout=300) as source, destination.open("wb") as output:
        expected = source.headers.get("Content-Length")
        written = 0
        while chunk := source.read(1024 * 1024):
            output.write(chunk)
            digest.update(chunk)
            written += len(chunk)
    # 截断的响应在 Content-Length 承诺之后仍然结束流时不报错，te 只会在解压时炸；
    # 这里先按声明长度核对，失败就明确报“下载不完整”而不是把 tarfile 的 EOFError 抛出去。
    if expected is not None and expected.isdigit() and written != int(expected):
        raise RuntimeError(f"incomplete download: got {written} of {expected} bytes from {url}")
    return digest.hexdigest()


def _latest_release() -> dict:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Prism-docker-browser"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
        if any(ASSET_RE.search(str(item.get("name") or "")) for item in payload.get("assets") or []):
            return payload
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 429):
            raise
    except (OSError, ValueError, TimeoutError):
        pass
    latest = urllib.request.Request(
        f"https://github.com/{REPO}/releases/latest",
        headers={"User-Agent": "Prism-docker-browser"},
    )
    with urllib.request.urlopen(latest, timeout=60) as response:
        release_url = response.geturl()
    prefix = f"https://github.com/{REPO}/releases/tag/"
    if not release_url.startswith(prefix):
        raise RuntimeError("chromium release page did not redirect to a tag")
    tag = urllib.parse.unquote(release_url[len(prefix):])
    expanded = urllib.request.Request(
        f"https://github.com/{REPO}/releases/expanded_assets/{tag}",
        headers={"User-Agent": "Prism-docker-browser"},
    )
    with urllib.request.urlopen(expanded, timeout=60) as response:
        markup = response.read().decode("utf-8", "replace")
    links = re.findall(r'href="([^"\s]+)"', markup)
    marker = f"/{REPO}/releases/download/"
    assets = []
    for link in dict.fromkeys(links):
        if marker not in link:
            continue
        name = urllib.parse.unquote(link.split(marker, 1)[1].rsplit("/", 1)[-1])
        url = link if link.startswith("http") else "https://github.com" + link
        assets.append({"name": name, "browser_download_url": url})
    return {"tag_name": tag, "assets": assets}


def main() -> None:
    root = browsers_root()
    release = _latest_release()
    assets = list(release.get("assets") or [])
    asset = next((item for item in assets if ASSET_RE.search(str(item.get("name") or ""))), None)
    if asset is None:
        names = [str(item.get("name") or "") for item in assets]
        raise RuntimeError(f"linux chromium asset missing in {release.get('tag_name')}: {names}")
    version = str(release["tag_name"])
    destination = root / PROVIDER / "versions" / version
    if (destination / "manifest.json").is_file():
        print(f"already installed {version}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="prism-chromium-") as temp:
        archive = Path(temp) / asset["name"]
        url = _mirror(asset["browser_download_url"])
        for attempt in range(1, 4):
            try:
                digest = _download(url, archive)
                break
            except (urllib.error.URLError, OSError, RuntimeError) as exc:
                # 截断/网络中断可重试：长度校验在 _download 里，失败会覆盖同名文件。
                if attempt == 3:
                    raise RuntimeError(f"failed to download {url}: {exc}") from exc
                time.sleep(attempt * 5)
        staged = destination.with_name(destination.name + ".staging")
        if staged.exists():
            shutil.rmtree(staged)
        staged.mkdir(parents=True)
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                target = (staged / member.name).resolve()
                if staged.resolve() not in target.parents and target != staged.resolve():
                    raise RuntimeError("unsafe_browser_archive")
                if member.issym() or member.islnk():
                    link = Path(member.linkname)
                    if link.is_absolute() or ".." in link.parts:
                        raise RuntimeError("unsafe_browser_archive_symlink")
            bundle.extractall(staged)
        executable = next((path for path in staged.rglob("*") if path.name.lower() in NAMES and path.exists()), None)
        if executable is None:
            raise RuntimeError("chromium_executable_missing")
        relative_parts = executable.resolve().relative_to(staged.resolve()).parts
        if any(part.lower().startswith(("chromium-", "chromium_headless_shell-", "chrome-for-testing")) for part in relative_parts):
            raise RuntimeError("refusing chrome-for-testing layout")
        mode = executable.stat().st_mode
        executable.chmod(mode | 0o111)
        manifest = {
            "provider": PROVIDER,
            "repository": REPO,
            "version": version,
            "asset": asset["name"],
            "sha256": digest,
            "installedAt": datetime.now(timezone.utc).isoformat(),
            "executableRelativePath": str(executable.resolve().relative_to(staged.resolve())),
        }
        (staged / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if destination.exists():
            shutil.rmtree(destination)
        staged.rename(destination)
    current = root / PROVIDER / "current.json"
    current.write_text(json.dumps({"version": version}, indent=2), encoding="utf-8")
    print(f"installed {version}")


if __name__ == "__main__":
    main()
