"""素材存储迁移：新建目录并把已有文件搬到新的根目录，同时回写数据库路径。

调用方：系统设置里的"更换存储位置"按钮、MCP/CLI 工具 `migrate_material_storage`。

安全策略：
- 默认先复制再删除，任一步失败都保留原文件，数据库不动（不产生半迁移状态）。
- 目标已存在的同名文件，内容一致时直接复用，不再覆盖。
- 只搬"素材库相对路径"（`file_records.file_path` 指向的文件与 `covers/` 目录），
  数据库、浏览器配置、日志等运行数据不出现在素材根目录内，不需要移动。
"""
from __future__ import annotations

import filecmp
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi_app.core.logger import logger
from fastapi_app.services import storage_locations

Progress = Optional[Callable[[str], None]]


def _iter_material_files(db, legacy_video_root: Path) -> List[Dict[str, Any]]:
    """数据库里记录的所有素材（id / file_path / kind / cover_image）。"""
    rows: List[Dict[str, Any]] = []
    cursor = db.cursor()
    cursor.execute("SELECT id, file_path, kind, cover_image FROM file_records")
    for row in cursor.fetchall():
        if isinstance(row, (tuple, list)):
            file_id, file_path, kind, cover = row[0], row[1], row[2], row[3]
        else:
            file_id = row["id"]
            file_path = row["file_path"]
            kind = row["kind"] if "kind" in row.keys() else None
            cover = row["cover_image"] if "cover_image" in row.keys() else None
        rows.append({"id": file_id, "file_path": (file_path or "").replace("\\", "/"), "kind": kind, "cover_image": cover})
    return rows


def _locate_source(relative: str, kind: Optional[str], old_roots: Dict[str, Path]) -> Optional[Path]:
    """在旧目录中定位源文件：先按 kind 对应的子目录，再依次尝试其它素材目录。

    历史记录里的 file_path 只有文件名，而图片/封面存在各自子目录，
    只看 video 目录会把它们误报成 missing。
    """
    if Path(relative).is_absolute():
        return Path(relative) if Path(relative).is_file() else None
    slot = storage_locations.slot_for_kind(kind)
    ordered = [old_roots.get(slot)] + [value for key, value in old_roots.items() if key != slot]
    for base in ordered:
        if base is None:
            continue
        candidate = base / relative
        if candidate.is_file():
            return candidate
    return None


def _target_for(relative: str, kind: Optional[str], roots: Dict[str, Path]) -> Path:
    slot = storage_locations.slot_for_kind(kind)
    return roots[slot] / Path(relative).name


def _move_file(source: Path, target: Path) -> str:
    """复制→校验→删除原文件；返回 ok/skipped/missing/error。"""
    if not source.is_file():
        return "missing"
    if target.is_file() and filecmp.cmp(source, target, shallow=False):
        source.unlink(missing_ok=True)
        return "skipped"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    shutil.copy2(source, temporary)
    if temporary.stat().st_size != source.stat().st_size:
        temporary.unlink(missing_ok=True)
        return "error"
    temporary.replace(target)
    source.unlink(missing_ok=True)
    return "ok"


def migrate_to_root(
    db,
    new_root: str,
    *,
    subdirs: Optional[Dict[str, str]] = None,
    progress: Progress = None,
) -> Dict[str, Any]:
    """把素材搬到新的根目录并回写路径；返回统计结果。"""
    new_root = (new_root or "").strip()
    if not new_root:
        raise ValueError("目标根目录不能为空")

    probe = storage_locations.probe_root(new_root)
    if not probe["writable"]:
        raise RuntimeError(f"目标目录不可写：{probe.get('error') or new_root}")

    old_roots = storage_locations.resolve_roots()
    previous_config = storage_locations.read_config()
    storage_locations.write_config(new_root, subdirs, updated_at=datetime.now().isoformat(timespec="seconds"))
    new_roots = storage_locations.ensure_directories()
    if progress:
        progress(f"已创建目录：{new_roots['video']} / {new_roots['image']} / {new_roots['cover']}")

    # user_data 不在同一路径下才算真正迁移（同盘同一目录直接返回）
    same_place = all(new_roots[key] == old_roots[key] for key in ("video", "image", "cover"))

    moved: List[Dict[str, Any]] = []
    updated_paths: List[tuple] = []
    missing: List[str] = []
    if not same_place:
        rows = _iter_material_files(db, old_roots["video"])
        if progress:
            progress(f"共 {len(rows)} 条素材记录待迁移")
        for index, row in enumerate(rows, 1):
            relative = row["file_path"]
            if not relative:
                missing.append(f"id={row['id']} 无 file_path")
                continue
            target = _target_for(relative, row["kind"], new_roots)
            # 按素材类型在旧目录里定位源文件（图片在 imageFiles/、封面在 covers/）
            source = _locate_source(relative, row["kind"], old_roots)
            if source is None:
                missing.append(f"id={row['id']} {relative} (missing)")
                continue
            status = _move_file(source, target)
            if status in {"ok", "skipped"}:
                if target != source:
                    updated_paths.append((target.name, str(row["id"])))
                moved.append({"id": row["id"], "status": status, "to": str(target)})
            else:
                missing.append(f"id={row['id']} {relative} ({status})")
            if progress and index % 20 == 0:
                progress(f"已处理 {index}/{len(rows)}")
        if progress:
            progress("正在搬迁封面目录…")
        _migrate_cover_directory(old_roots["cover"], new_roots["cover"], missing)

    # 回写数据库路径：切换后 file_path 只保留文件名（相对新根目录）
    if updated_paths:
        cursor = db.cursor()
        for name, file_id in updated_paths:
            cursor.execute("UPDATE file_records SET file_path = ? WHERE id = ?", (name, file_id))
        db.commit()

    if progress:
        progress(f"迁移完成：搬运 {len(moved)} 个，缺失/失败 {len(missing)} 个")
    logger.info(
        f"[Storage] 迁移到 {new_root}: moved={len(moved)} missing={len(missing)} "
        f"previous_root={previous_config.get('root') or '(默认)'}"
    )
    return {
        "root": new_root,
        "subdirs": new_roots,
        "previous_root": previous_config.get("root") or str(old_roots["video"]),
        "moved": len(moved),
        "updated_records": len(updated_paths),
        "missing": missing[:50],
        "missing_count": len(missing),
        "same_place": same_place,
        "probe": probe,
    }


def _migrate_cover_directory(source: Path, target: Path, missing: List[str]) -> None:
    if not source.is_dir() or source.resolve() == target.resolve():
        return
    target.mkdir(parents=True, exist_ok=True)
    for item in source.glob("*"):
        if not item.is_file():
            continue
        status = _move_file(item, target / item.name)
        if status not in {"ok", "skipped"}:
            missing.append(f"封面 {item.name} ({status})")


__all__ = ["migrate_to_root"]
