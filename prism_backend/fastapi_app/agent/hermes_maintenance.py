"""Hermes Agent 会话记录管理与缓存清理服务。

仅操作 ``HERMES_HOME``（默认 ``runtime-data/hermes-home``）下的：
- ``state.db`` 中的 ``sessions`` / ``messages`` / ``session_model_usage``（不碰 ``config.yaml``、``.env``、``auth.json``、``skills/``、``memories/``、``cron/``、``kanban.db``）
- 缓存目录（``cache/``、``audio_cache/``、``image_cache/``）与模型列表缓存文件（``*_cache.json``、``models_dev_cache.etag``、``.skills_prompt_snapshot.json``）
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List

_CACHE_DIRS = ("cache", "audio_cache", "image_cache")
_CACHE_FILES = (
    "models_dev_cache.json",
    "models_dev_cache.etag",
    "provider_models_cache.json",
    "ollama_cloud_models_cache.json",
    ".skills_prompt_snapshot.json",
)


def _hermes_home() -> Path:
    env_home = os.environ.get("HERMES_HOME")
    if env_home and Path(env_home).is_dir():
        return Path(env_home)
    runtime_dir = Path(os.environ.get("PRISM_RUNTIME_DATA_DIR") or (Path(__file__).resolve().parents[3] / "runtime-data"))
    return runtime_dir / "hermes-home"


def _state_db_path() -> Path:
    return _hermes_home() / "state.db"


def _dir_stats(path: Path) -> tuple[int, int]:
    files = 0
    total = 0
    if not path.exists():
        return 0, 0
    if path.is_file():
        try:
            return 1, path.stat().st_size
        except OSError:
            return 0, 0
    for item in path.rglob("*"):
        if item.is_file():
            files += 1
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return files, total


def get_cache_summary() -> Dict[str, Any]:
    home = _hermes_home()
    total_files = 0
    total_bytes = 0
    for name in _CACHE_DIRS:
        f, b = _dir_stats(home / name)
        total_files += f
        total_bytes += b
    for name in _CACHE_FILES:
        f, b = _dir_stats(home / name)
        total_files += f
        total_bytes += b
    return {
        "cache_files": total_files,
        "cache_bytes": total_bytes,
        "cache_mb": round(total_bytes / (1024 * 1024), 2),
    }


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    try:
        conn = sqlite3.connect(str(db_path), timeout=10)
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        return conn
    except sqlite3.OperationalError:
        return sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True, timeout=10)


def _run_db_write(db_path: Path, fn: Callable[[sqlite3.Connection], Dict[str, Any]]) -> Dict[str, Any]:
    """优先直连写入；若 Windows Docker 挂载盘 WAL mmap 失败，则通过 /tmp 事务安全回写。"""
    try:
        conn = sqlite3.connect(str(db_path), timeout=15)
        try:
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
            return fn(conn)
        finally:
            conn.close()
    except sqlite3.OperationalError:
        with tempfile.TemporaryDirectory(prefix="prism-hermes-db-") as tmp_dir:
            tmp_db = Path(tmp_dir) / "state.db"
            shutil.copy2(db_path, tmp_db)
            for suffix in ("-wal", "-shm"):
                src_aux = Path(str(db_path) + suffix)
                if src_aux.is_file():
                    shutil.copy2(src_aux, Path(str(tmp_db) + suffix))
            conn = sqlite3.connect(str(tmp_db), timeout=15)
            try:
                result = fn(conn)
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.OperationalError:
                    pass
            finally:
                conn.close()
            shutil.copy2(tmp_db, db_path)
            for suffix in ("-wal", "-shm"):
                aux = Path(str(db_path) + suffix)
                if aux.is_file():
                    try:
                        aux.unlink()
                    except OSError:
                        pass
            return result


def list_hermes_sessions(limit: int = 100) -> Dict[str, Any]:
    db_path = _state_db_path()
    cache = get_cache_summary()
    if not db_path.is_file():
        return {
            "sessions": [],
            "total_sessions": 0,
            "total_messages": 0,
            **cache,
        }
    conn = _connect_ro(db_path)
    conn.row_factory = sqlite3.Row
    try:
        total_sessions = int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
        total_messages = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
        rows = conn.execute(
            """
            SELECT id, source, model, title, message_count, started_at, last_activity_at, archived
            FROM sessions
            ORDER BY COALESCE(last_activity_at, started_at) DESC
            LIMIT ?
            """,
            (max(1, min(int(limit), 500)),),
        ).fetchall()
        sessions: List[Dict[str, Any]] = [
            {
                "id": str(r["id"]),
                "source": r["source"] or "",
                "model": r["model"] or "",
                "title": r["title"] or "无标题",
                "message_count": int(r["message_count"] or 0),
                "started_at": r["started_at"],
                "last_activity_at": r["last_activity_at"],
                "archived": bool(r["archived"]),
            }
            for r in rows
        ]
        return {
            "sessions": sessions,
            "total_sessions": total_sessions,
            "total_messages": total_messages,
            **cache,
        }
    finally:
        conn.close()


def _existing_tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def delete_hermes_session(session_id: str) -> Dict[str, Any]:
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id 不能为空")
    db_path = _state_db_path()
    if not db_path.is_file():
        return {"session_id": sid, "deleted_sessions": 0, "deleted_messages": 0}

    def _do_delete(conn: sqlite3.Connection) -> Dict[str, Any]:
        tables = _existing_tables(conn)
        with conn:
            msg_cur = conn.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
            deleted_messages = int(msg_cur.rowcount or 0)
            for aux in ("session_model_usage", "session_admissions", "session_turn_leases"):
                if aux in tables:
                    try:
                        conn.execute(f"DELETE FROM {aux} WHERE session_id = ?", (sid,))
                    except sqlite3.OperationalError:
                        pass
            ses_cur = conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
            deleted_sessions = int(ses_cur.rowcount or 0)
        return {
            "session_id": sid,
            "deleted_sessions": deleted_sessions,
            "deleted_messages": deleted_messages,
        }

    result = _run_db_write(db_path, _do_delete)
    # 同步清理可能存在的独立会话文件
    sessions_dir = _hermes_home() / "sessions"
    if sessions_dir.is_dir():
        for p in sessions_dir.glob(f"*{sid}*"):
            if p.is_file():
                p.unlink(missing_ok=True)
    return result


def clear_all_hermes_sessions() -> Dict[str, Any]:
    db_path = _state_db_path()
    deleted_sessions = 0
    deleted_messages = 0
    if db_path.is_file():
        def _do_clear(conn: sqlite3.Connection) -> Dict[str, Any]:
            tables = _existing_tables(conn)
            d_msg = 0
            d_ses = 0
            with conn:
                if "messages" in tables:
                    d_msg = int(conn.execute("DELETE FROM messages").rowcount or 0)
                for aux in ("session_model_usage", "session_admissions", "session_turn_leases"):
                    if aux in tables:
                        try:
                            conn.execute(f"DELETE FROM {aux}")
                        except sqlite3.OperationalError:
                            pass
                if "sessions" in tables:
                    d_ses = int(conn.execute("DELETE FROM sessions").rowcount or 0)
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.OperationalError:
                pass
            return {"deleted_sessions": d_ses, "deleted_messages": d_msg}

        res = _run_db_write(db_path, _do_clear)
        deleted_sessions = int(res.get("deleted_sessions") or 0)
        deleted_messages = int(res.get("deleted_messages") or 0)

    home = _hermes_home()
    sessions_dir = home / "sessions"
    if sessions_dir.is_dir():
        for item in sessions_dir.iterdir():
            try:
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
            except OSError:
                pass
    hist = home / ".hermes_history"
    if hist.is_file():
        try:
            hist.write_text("", encoding="utf-8")
        except OSError:
            pass
    return {
        "deleted_sessions": deleted_sessions,
        "deleted_messages": deleted_messages,
    }


def clear_hermes_cache() -> Dict[str, Any]:
    home = _hermes_home()
    removed_files = 0
    freed_bytes = 0
    for name in _CACHE_DIRS:
        d = home / name
        if not d.is_dir():
            continue
        for item in list(d.iterdir()):
            f, b = _dir_stats(item)
            try:
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
                removed_files += f
                freed_bytes += b
            except OSError:
                pass
    for name in _CACHE_FILES:
        p = home / name
        if p.is_file():
            try:
                size = p.stat().st_size
                p.unlink(missing_ok=True)
                removed_files += 1
                freed_bytes += size
            except OSError:
                pass
    return {
        "removed_files": removed_files,
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
    }
