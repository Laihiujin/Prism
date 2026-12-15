"""项目内嵌浏览器解析（唯一来源）。

规则（项目所有者要求）：
- Prism 启动的浏览器必须来自 runtime-data/components/browsers/ 下的组件，
  禁止使用用户本机安装的 Chrome / Edge / Firefox（除非显式设置
  PRISM_ALLOW_LOCAL_BROWSERS=1，默认关闭）。
- chrome-for-testing（patchright 默认下载的 Chrome for Testing build）已禁用：
  不再作为候选、不再被解析，也不允许安装。
- 设置页按平台选择浏览器时，选项只来自这里列出的已安装组件。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .browser_provider_registry import browsers_root, get_provider, provider_root

DISABLED_PROVIDERS = frozenset({"chrome-for-testing"})
_DISABLED_MARKERS = ("chrome-for-testing",)
# patchright 自己下载的 chromium-* 目录就是 Chrome for Testing build，同样禁用。
_DISABLED_PATCHRIGHT_PREFIXES = ("chromium-", "chromium_headless_shell-", "chrome-for-testing")

_CHROMIUM_NAMES = {
    "chrome.exe",
    "chrome",
    "chromium",
    "chromium.exe",
    "helium.exe",
    "helium",
    "ungoogled-chromium",
    "ungoogled-chromium.exe",
}
_FIREFOX_NAMES = {"firefox.exe", "firefox"}

_FIREFOX_RELATIVE_PATHS = (
    Path("firefox") / "firefox.exe",
    Path("firefox") / "firefox",
    Path("firefox") / "Nightly.app" / "Contents" / "MacOS" / "firefox",
    Path("firefox") / "Contents" / "MacOS" / "firefox",
)

_PLATFORM_DEFAULT_KIND = "chromium"
# 设置页逐个平台展示浏览器偏好；channels 对应 tencent
_PLATFORM_KEYS = ("douyin", "kuaishou", "xiaohongshu", "channels", "bilibili", "tiktok", "youtube")
# 创作者中心浏览器是「统一全局」的一个切换，与下列平台发布偏好分开：默认 firefox。
_CREATOR_CENTER_KEY = "creator_center"
_CREATOR_CENTER_DEFAULT = "firefox"


def allow_local_browsers() -> bool:
    """本机系统浏览器是否被允许（默认禁止）。"""
    return str(os.getenv("PRISM_ALLOW_LOCAL_BROWSERS", "0")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _normalized(path: Any) -> str:
    return str(path or "").replace("/", "\\").lower()


def _is_disabled_path(path: Path) -> bool:
    if any(marker in _normalized(path) for marker in _DISABLED_MARKERS):
        return True
    # patchright 自带的 chromium-* / headless shell 就是 Chrome for Testing，不能当项目组件。
    return any(part.lower().startswith(_DISABLED_PATCHRIGHT_PREFIXES) for part in Path(path).parts)


def is_project_executable(path: Any) -> bool:
    """路径是否为项目内组件目录下的可执行文件（且不是被禁用的 Chrome for Testing）。"""
    if not path:
        return False
    try:
        candidate = Path(str(path)).expanduser()
        if not candidate.is_file():
            return False
        candidate = candidate.resolve()
        root = browsers_root().resolve()
    except (OSError, ValueError):
        return False
    if root != candidate and root not in candidate.parents:
        return False
    return not _is_disabled_path(candidate)


def _kind_of(executable: Path) -> str:
    return "firefox" if executable.name.lower() in _FIREFOX_NAMES else "chromium"


def _entry(*, provider: str, version: Optional[str], executable: Path, name: Optional[str] = None) -> Dict[str, Any]:
    kind = _kind_of(executable)
    version_part = version or ""
    identifier = f"{provider}@{version_part}" if version_part else provider
    return {
        "id": identifier,
        "provider": provider,
        "version": version_part,
        "name": name or provider,
        "kind": kind,
        "executablePath": str(executable),
    }


def _provider_entries() -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    root = browsers_root()
    if not root.exists():
        return entries
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.name in DISABLED_PROVIDERS:
            continue
        versions_dir = directory / "versions"
        if not versions_dir.exists():
            continue
        provider_info = get_provider(directory.name) or {}
        for version_dir in sorted(versions_dir.iterdir(), reverse=True):
            if not version_dir.is_dir() or version_dir.name.endswith(".staging"):
                continue
            manifest_path = version_dir / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            relative = manifest.get("executableRelativePath")
            if not relative:
                continue
            executable = (version_dir / str(relative)).resolve()
            if not is_project_executable(executable):
                continue
            base_name = provider_info.get("name") or directory.name
            entries.append(
                _entry(
                    provider=directory.name,
                    version=version_dir.name,
                    executable=executable,
                    name=f"{base_name} {version_dir.name}",
                )
            )
    return entries


def _patchright_entries() -> List[Dict[str, Any]]:
    """patchright 自身下载的 Firefox（项目组件，不是系统 Firefox）。"""
    entries: List[Dict[str, Any]] = []
    current = provider_root("patchright") / "versions" / "current"
    if not current.exists():
        return entries
    for directory in sorted(current.iterdir()):
        if not directory.is_dir():
            continue
        if directory.name.startswith(_DISABLED_PATCHRIGHT_PREFIXES):
            continue
        if not directory.name.startswith("firefox-"):
            continue
        for relative in _FIREFOX_RELATIVE_PATHS:
            executable = (directory / relative).resolve()
            if is_project_executable(executable):
                entries.append(
                    _entry(
                        provider="patchright-firefox",
                        version=directory.name,
                        executable=executable,
                        name=f"Patchright Firefox {directory.name}",
                    )
                )
                break
    return entries


def installed_browsers(kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """全部已安装的项目内浏览器组件。"""
    entries = _patchright_entries() + _provider_entries()
    if kind:
        entries = [item for item in entries if item["kind"] == kind]

    def _sort_key(item: Dict[str, Any]):
        provider_info = get_provider(item["provider"]) or {}
        os_key = {"win32": "win32", "darwin": "darwin"}.get(sys.platform, "linux")
        recommended = os_key in (provider_info.get("recommendedFor") or [])
        return (
            0 if recommended else 1,
            0 if item["kind"] == "chromium" else 1,
            item["provider"],
        )

    return sorted(entries, key=_sort_key)


def active_state() -> Dict[str, Any]:
    try:
        return json.loads((browsers_root() / "active.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}


def resolve_browser_id(identifier: Optional[str], kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """按 provider@version / provider 找到已安装组件。"""
    if not identifier:
        return None
    target = str(identifier).strip()
    candidates = installed_browsers(kind)
    for item in candidates:
        if item["id"] == target:
            return item
    for item in candidates:
        if item["provider"] == target:
            return item
    return None


def active_executable() -> Optional[Dict[str, Any]]:
    """当前 active 组件（active.json 里那个），不关心引擎。

    平台偏好留空（"该平台还没单独设置"）时用它：设置页按平台选了什么，没设置的平台就
    跟着它走，而不是各平台悄悄各自挑一个"引擎默认组件"。
    """
    state = active_state()
    executable = state.get("executablePath")
    entries = installed_browsers()
    if executable:
        try:
            resolved = Path(str(executable)).resolve()
        except (OSError, ValueError):
            resolved = None
        if resolved is not None:
            for entry in entries:
                if Path(entry["executablePath"]).resolve() == resolved:
                    return entry
    provider = str(state.get("provider") or "")
    for entry in entries:
        if provider and entry["provider"] == provider:
            return entry
    if is_project_executable(executable):
        resolved = Path(str(executable)).resolve()
        return {
            "id": str(state.get("provider") or "active"),
            "provider": str(state.get("provider") or "active"),
            "version": str(state.get("version") or ""),
            "name": str(state.get("name") or state.get("provider") or "active"),
            "kind": _kind_of(resolved),
            "executablePath": str(resolved),
        }
    return None


def default_executable(kind: str) -> Optional[Dict[str, Any]]:
    """某引擎默认使用的项目内浏览器：active.json 优先，其后按推荐顺序。"""
    entries = installed_browsers(kind)
    state = active_state()
    executable = state.get("executablePath")
    if state.get("kind") == kind and is_project_executable(executable):
        resolved = Path(str(executable)).resolve()
        for entry in entries:
            if Path(entry["executablePath"]).resolve() == resolved:
                return entry
        if _kind_of(resolved) == kind:
            return {
                "id": str(state.get("provider") or "active"),
                "provider": str(state.get("provider") or "active"),
                "version": str(state.get("version") or ""),
                "name": str(state.get("name") or state.get("provider") or "active"),
                "kind": kind,
                "executablePath": str(resolved),
            }
    return entries[0] if entries else None


def _platform_preferences() -> Dict[str, Any]:
    try:
        from .browser_provider_registry import runtime_data_root

        path = runtime_data_root() / "platform-browser-preferences.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def creator_center_preference() -> str:
    """创作者中心浏览器偏好原值；未设置时默认 firefox（发布偏好不影响它）。"""
    value = _platform_preferences().get(_CREATOR_CENTER_KEY)
    return str(value).strip() if isinstance(value, str) and str(value).strip() else _CREATOR_CENTER_DEFAULT


def has_explicit_creator_center_preference() -> bool:
    """创作者中心是否被显式设置过（用于区分"没设置"与"设为 auto"）。"""
    return _CREATOR_CENTER_KEY in _platform_preferences()


class PlatformBrowserUnavailable(RuntimeError):
    """平台显式选择的浏览器组件解析不到（未安装 / 引擎不符 / 取值无效）。

    显式选择时宁可报错也不悄悄换成别的组件或别的引擎，保证设置页显示的就是实际启动的。
    """


def _platform_key(platform: Optional[str]) -> str:
    normalized = str(platform or "").strip().lower()
    return "channels" if normalized == "tencent" else normalized


def _env_platform_preference(key: str) -> Optional[str]:
    """桌面端启动时注入的 PRISM_PLATFORM_BROWSER_<PLATFORM>（视频号兼容 TENCENT）。"""
    names = [f"PRISM_PLATFORM_BROWSER_{key.upper()}"]
    if key == "channels":
        names.append("PRISM_PLATFORM_BROWSER_TENCENT")
    for name in names:
        value = str(os.environ.get(name) or "").strip()
        if value:
            return value
    return None


def preference_source(platform: Optional[str]) -> str:
    """偏好来源：file（设置页 / agent 工具写入的 platform-browser-preferences.json）、
    env（桌面端注入的环境变量，仅在文件没设置该平台时生效）、unset。"""
    key = _platform_key(platform)
    prefs = _platform_preferences()
    if key in prefs or (key == "channels" and "tencent" in prefs):
        return "file"
    if _env_platform_preference(key) is not None:
        return "env"
    return "unset"


def platform_preference(platform: Optional[str]) -> str:
    """平台偏好原值；文件优先，其次桌面端环境变量；都没有时返回 "auto"。"""
    key = _platform_key(platform)
    prefs = _platform_preferences()
    value = prefs.get(key)
    if value is None and key == "channels":
        value = prefs.get("tencent")
    if isinstance(value, str):
        return value.strip()
    if value is None:
        env_value = _env_platform_preference(key)
        if env_value is not None:
            return env_value
    return "auto"


def _has_explicit_platform_preference(platform: Optional[str]) -> bool:
    """该平台是否被显式设置过（含空字符串等无效值，用于区分"没设置"与"设为 auto"）。"""
    return preference_source(platform) != "unset"


def is_strict_platform_preference(platform: Optional[str]) -> bool:
    """显式且非 auto 的平台选择：必须精确解析，解析不到就报错，不允许回退。"""
    if not platform or not _has_explicit_platform_preference(platform):
        return False
    return platform_preference(platform).lower() != "auto"


def _strict_resolve(platform: Optional[str], preference: str, kind_hint: Optional[str]) -> Dict[str, Any]:
    key = _platform_key(platform)
    lowered = preference.lower()
    if lowered.startswith("browser:"):
        identifier = preference.split(":", 1)[1].strip()
        entries = installed_browsers()
        entry = next((item for item in entries if item["id"] == identifier), None)
        if entry is None and "@" not in identifier:
            # 只写了 provider（没带版本）时才按 provider 匹配；带版本必须精确命中
            entry = next((item for item in entries if item["provider"] == identifier), None)
        if entry is None:
            raise PlatformBrowserUnavailable(
                f"平台 {key} 选择的浏览器组件 {identifier} 未安装或已被禁用；"
                "请在 设置 → 平台浏览器偏好 重新选择，或先安装该组件（不会自动换成其他组件）。"
            )
    elif lowered in {"chromium", "firefox"}:
        entry = default_executable(lowered)
        if entry is None:
            raise PlatformBrowserUnavailable(
                f"平台 {key} 选择了 {lowered}，但没有已安装的项目内 {lowered} 组件；"
                "请先下载组件或改选其他浏览器（不会自动换成其他引擎）。"
            )
    else:
        raise PlatformBrowserUnavailable(
            f"平台 {key} 的浏览器偏好取值无效：{preference!r}；"
            "可选 auto / chromium / firefox / browser:<组件id>。"
        )
    if kind_hint and entry.get("kind") != kind_hint:
        raise PlatformBrowserUnavailable(
            f"平台 {key} 选择的是 {entry.get('kind')} 组件 {entry.get('id')}，"
            f"但调用方要求 {kind_hint}；拒绝悄悄换引擎。"
        )
    return entry


def resolve_for_platform(platform: Optional[str], kind_hint: Optional[str] = None) -> Dict[str, Any]:
    """按平台偏好解析要启动的项目内浏览器。

    偏好取值：
    - browser:<provider@version>：固定到某个已安装组件；解析不到直接报错
    - chromium / firefox：该引擎的默认组件；没有该引擎组件直接报错
    - auto / 未设置：该平台从没被设置过时沿用当前组件（active.json），不再"另起一个
      默认组件"；显式设为 auto 表示不固定引擎，按引擎默认组件解析。

    显式选择（非 auto）解析失败抛 PlatformBrowserUnavailable，不做任何回退。
    """
    preference = platform_preference(platform)
    lowered = preference.lower()
    if is_strict_platform_preference(platform):
        return _strict_resolve(platform, preference, kind_hint)
    if lowered == "auto" and not _has_explicit_platform_preference(platform):
        entry = active_executable()
        # 调用方给了引擎提示（如 automation_context_factory 已按引擎建 launcher）时，
        # 跨引擎返回可执行文件会被 _sanitize_launch_options 丢掉，导致静默换浏览器。
        if entry and (not kind_hint or entry.get("kind") == kind_hint):
            return entry
    if kind_hint:
        entry = default_executable(kind_hint)
        if entry:
            return entry
    entry = default_executable(_PLATFORM_DEFAULT_KIND)
    if entry:
        return entry
    entries = installed_browsers()
    if entries:
        return entries[0]
    raise RuntimeError(
        "没有可用的项目内浏览器组件：请在 设置 → 浏览器管理 或 开发者工具 中下载 "
        "Chromium / Firefox 组件（本项目禁止使用本机安装的浏览器）。"
    )


def resolve_for_creator_center() -> Dict[str, Any]:
    """创作者中心统一浏览器（与平台发布偏好分开）：默认 firefox，可切 chromium 或固定组件。

    显式设置（非 auto）解析失败抛 PlatformBrowserUnavailable，不做任何回退。
    """
    preference = creator_center_preference()
    lowered = preference.lower()
    if lowered == "auto":
        lowered = _CREATOR_CENTER_DEFAULT  # auto → 默认 firefox
    if lowered.startswith("browser:"):
        identifier = preference.split(":", 1)[1].strip()
        entries = installed_browsers()
        entry = next((item for item in entries if item["id"] == identifier), None)
        if entry is None and "@" not in identifier:
            entry = next((item for item in entries if item["provider"] == identifier), None)
        if entry is None:
            raise PlatformBrowserUnavailable(
                f"创作者中心选择的浏览器组件 {identifier} 未安装或已被禁用；"
                "请在 设置 → 浏览器管理 重新选择，或先安装该组件（不会自动换成其他组件）。"
            )
        return entry
    if lowered in {"chromium", "firefox"}:
        entry = default_executable(lowered)
        if entry is None:
            raise PlatformBrowserUnavailable(
                f"创作者中心选择了 {lowered}，但没有已安装的项目内 {lowered} 组件；"
                "请先下载组件或改选其他浏览器（不会自动换成其他引擎）。"
            )
        return entry
    raise PlatformBrowserUnavailable(
        f"创作者中心的浏览器偏好取值无效：{preference!r}；"
        "可选 auto / chromium / firefox / browser:<组件id>。"
    )


def effective_creator_center_browser() -> Dict[str, Any]:
    """创作者中心真正会启动的组件（与 resolve_for_creator_center 同源），供设置页显示。"""
    preference = creator_center_preference()
    explicit = has_explicit_creator_center_preference()
    try:
        entry = resolve_for_creator_center()
    except RuntimeError as exc:
        return {"preference": preference, "explicit": explicit,
                "id": "", "name": "", "provider": "", "kind": "", "executablePath": "",
                "matchesPreference": False, "error": str(exc)}
    resolved_id = str(entry.get("id") or "")
    return {
        "preference": preference,
        "explicit": explicit,
        "id": resolved_id,
        "name": entry.get("name") or resolved_id,
        "provider": entry.get("provider") or "",
        "kind": entry.get("kind") or "",
        "executablePath": str(entry.get("executablePath") or ""),
        "matchesPreference": True,
    }


def effective_browsers_by_platform() -> Dict[str, Dict[str, Any]]:
    """每个平台真正会启动的组件（与实际启动走同一个 resolve_for_platform）。

    显式选择解析不到时给 error，不再显示一个"回退后"的组件——实际启动也会报同样的错。
    """
    result: Dict[str, Dict[str, Any]] = {}
    for platform in _PLATFORM_KEYS:
        preference = platform_preference(platform)
        explicit = _has_explicit_platform_preference(platform)
        source = preference_source(platform)
        try:
            entry = resolve_for_platform(platform)
        except RuntimeError as exc:
            result[platform] = {"preference": preference, "explicit": explicit, "source": source,
                                "id": "", "name": "", "provider": "", "kind": "", "executablePath": "",
                                "matchesPreference": False, "error": str(exc)}
            continue
        resolved_id = str(entry.get("id") or "")
        result[platform] = {
            "preference": preference,
            "explicit": explicit,
            "source": source,
            "id": resolved_id,
            "name": entry.get("name") or resolved_id,
            "provider": entry.get("provider") or "",
            "kind": entry.get("kind") or "",
            "executablePath": str(entry.get("executablePath") or ""),
            # 显式选择要么精确解析、要么报错；auto / 未设置沿用当前组件，视为一致
            "matchesPreference": True,
        }
    return result


def available_browsers() -> Dict[str, Any]:
    """设置页用：已安装组件 + 平台当前选择 + 每个平台实际生效的组件。"""
    entries = installed_browsers()
    return {
        "browsers": entries,
        "platformPreferences": _platform_preferences(),
        "platformEffective": effective_browsers_by_platform(),
        "creatorCenter": {
            "preference": creator_center_preference(),
            "effective": effective_creator_center_browser(),
        },
        "active": active_state(),
        "allowLocalBrowsers": allow_local_browsers(),
        "disabledProviders": sorted(DISABLED_PROVIDERS),
        "storageRoot": str(browsers_root()),
    }
