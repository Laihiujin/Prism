"""项目 skill 同步工具（MCP / CLI / tool-catalog 共用）。

唯一权威来源是 `docs/hermes-skills/<name>/`；Hermes 各运行时目录下的同名 skill
都是自动生成的副本。改完 docs 后调用本工具即可立即同步，不必手工复制。

副本有两种布局，都会更新并纳入 mismatched 校验：
- 分类布局：`<skills 根>/<category>/<skill>/SKILL.md`（核心同步目标）
- 扁平布局：`<skills 根>/<skill>/SKILL.md`（飞书 hermes-home 及其 profiles 里已有的副本）
扁平副本只就地更新已存在的目录，不会新建。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from fastapi_app.services.tool_catalog import prism_tool

_RESOURCE_SUFFIXES = {".md", ".txt", ".yaml", ".yml", ".json"}


def _maintained_relatives(source: Path) -> List[Path]:
    """docs 里会被同步的相对路径（SKILL.md、LICENSE、文本资源和 scripts/*.py）。"""
    root = source.parent
    relatives: List[Path] = []
    for resource in root.rglob("*"):
        if not resource.is_file() or resource.is_symlink():
            continue
        relative = resource.relative_to(root)
        keep = resource.name == "LICENSE" or resource.suffix.lower() in _RESOURCE_SUFFIXES or (
            resource.suffix.lower() == ".py" and relative.parts[:1] == ("scripts",)
        )
        if keep:
            relatives.append(relative)
    return relatives


def _copy_skill_resources(hermes_config, source: Path, target_dir: Path) -> None:
    """把 docs 里该 skill 目录下的文本资源同步到 target_dir（不删除副本里的其他文件）。"""
    root = source.parent
    for relative in _maintained_relatives(source):
        hermes_config._sync_project_skill_file(root / relative, target_dir / relative)


def _flat_skill_dirs(root: Path, name: str) -> List[Path]:
    """扁平布局副本 `<root>/<name>/`：只认已存在且带 SKILL.md 的目录。"""
    candidate = Path(root) / name
    return [candidate] if (candidate / "SKILL.md").is_file() else []


@prism_tool(
    name="sync_project_skills",
    category="system",
    description="把 docs/hermes-skills 按字节同步到各 Hermes 运行时目录（含 PM2 的 runtime-data/hermes-home）。success 仅在 mismatched 为空时为真。只更新磁盘，不重载已打开的会话或后端进程。",
    parameters={"type": "object", "properties": {}, "additionalProperties": False},
)
async def sync_project_skills() -> Dict[str, Any]:
    from fastapi_app.agent import hermes_config

    layout_source: Path = hermes_config.sync_prism_project_skill()
    repo_root = hermes_config.get_repo_root()
    # 相对根必须落到仓库里再比较。用进程 cwd 解析会在后端工作目录下对空目录报「已同步」。
    roots = [str((repo_root / root).resolve()) for root in hermes_config._PROJECT_SKILL_ROOTS]
    try:
        active = str((hermes_config.get_hermes_home_path() / "skills").resolve())
        if active not in roots:
            roots.append(active)
    except Exception:
        pass
    # 项目飞书 bot 使用独立 home（runtime-data/feishu/hermes-home[/profiles/*]），
    # 不在核心同步目标里，这里一并覆盖，保证「改 docs 一处即可」。
    feishu_root = repo_root / "runtime-data" / "feishu" / "hermes-home"
    extra_roots = []
    if feishu_root.is_dir():
        extra_roots.append(feishu_root / "skills")
        extra_roots.extend(sorted(feishu_root.glob("profiles/*/skills")))
    core_roots = list(roots)
    for skill in hermes_config._PROJECT_SKILLS:
        source = hermes_config._skill_source_path(skill["source_rel"])
        if not source.is_file():
            continue
        for root in extra_roots:
            # 已有的副本可能装在别的分类目录下，先就地更新，避免留下不同步的旧副本
            existing = [p for p in root.glob(f"*/{skill['name']}") if p.is_dir()]
            target_dirs = existing or [root / skill["category"] / skill["name"]]
            for target_dir in target_dirs:
                _copy_skill_resources(hermes_config, source, target_dir)
        # 扁平布局副本（<根>/<skill>/SKILL.md）：所有根都就地更新已存在的目录
        for root in [*core_roots, *extra_roots]:
            for target_dir in _flat_skill_dirs(Path(root), skill["name"]):
                _copy_skill_resources(hermes_config, source, target_dir)
    roots.extend(str(root) for root in extra_roots)

    names = [skill["name"] for skill in hermes_config._PROJECT_SKILLS]
    mismatched = []
    for skill in hermes_config._PROJECT_SKILLS:
        name = skill["name"]
        source = hermes_config._skill_source_path(skill["source_rel"])
        if not source.is_file():
            mismatched.append(f"{name}: 源文件缺失")
            continue
        relatives = _maintained_relatives(source)
        seen: set[str] = set()
        for root in roots:
            root_path = Path(root)
            target_dirs = [root_path / skill["category"] / name]
            target_dirs.extend(
                path for path in root_path.glob(f"*/{name}") if path.is_dir() and path not in target_dirs
            )
            target_dirs.extend(_flat_skill_dirs(root_path, name))
            for target_dir in target_dirs:
                for relative in relatives:
                    candidate = target_dir / relative
                    key = str(candidate)
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        actual = candidate.read_bytes()
                    except OSError:
                        mismatched.append(key)
                        continue
                    if actual != (source.parent / relative).read_bytes():
                        mismatched.append(key)
    return {
        "success": not mismatched,
        "source": "docs/hermes-skills",
        "layoutSource": str(layout_source),
        "skills": names,
        "targets": roots,
        "mismatched": mismatched,
    }
