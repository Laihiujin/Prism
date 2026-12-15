"""
Prism 后端 HTTP 客户端 —— 供 tool_catalog / mcp_server 复用。

避免在多处重复「调用本机 FastAPI 后端」的代码：
- tool_catalog 登记的能力（`prism tool list` / `prism tool invoke`）
- MCP 服务（`prism mcp`，mcp_server.py）
- 未来任何需要调用后端 HTTP 的地方

所有函数返回统一信封 dict：
    {"ok": bool, "message": str, "data": ...}
失败时 ok=False，message 带错误说明。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from fastapi_app.core.runtime import get_backend_url

BACKEND_URL = get_backend_url()


def _short(value: Any, limit: int = 500) -> Any:
    """截断过长的字符串（如错误堆栈），避免返回体积过大。"""
    if not isinstance(value, str):
        return value
    if len(value) <= limit:
        return value
    return value[:limit] + "…(截断)"


def _ok(data: Any, message: str = "") -> Dict[str, Any]:
    return {"ok": True, "message": message, "data": data}


def _err(message: str) -> Dict[str, Any]:
    return {"ok": False, "message": message, "data": None}


async def _get(path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    async with httpx.AsyncClient(base_url=BACKEND_URL, timeout=60.0) as client:
        resp = await client.get(path, params=params or {})
        resp.raise_for_status()
        return resp.json()


async def _post(path: str, json_body: Dict[str, Any]) -> Dict[str, Any]:
    async with httpx.AsyncClient(base_url=BACKEND_URL, timeout=300.0) as client:
        resp = await client.post(path, json=json_body)
        resp.raise_for_status()
        return resp.json()


_ACCOUNT_STATUS = {
    "active": "valid",
    "inactive": "expired",
    "all": None,
    "valid": "valid",
    "expired": "expired",
    "error": "error",
    "file_missing": "file_missing",
}


def account_list_query(count: int = 100, platform: Optional[str] = None, status: Optional[str] = None) -> Dict[str, Any]:
    """把 list_accounts 的筛选翻译成 /accounts 查询参数。status 省略表示不过滤。"""
    try:
        limit = int(count if count is not None else 100)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"count 必须是整数，收到 {count!r}") from exc
    params: Dict[str, Any] = {"limit": max(1, min(limit, 1000))}
    if platform:
        params["platform"] = str(platform).strip()
    if status is None or status == "":
        return params
    if status not in _ACCOUNT_STATUS:
        raise ValueError(f"不认识的账号状态 {status!r}；可选：{sorted(_ACCOUNT_STATUS)}")
    mapped = _ACCOUNT_STATUS[status]
    if mapped:
        params["status"] = mapped
    return params


async def fetch_accounts(count: int = 100, platform: Optional[str] = None, status: Optional[str] = None) -> Dict[str, Any]:
    """列出平台账号。status 省略则不过滤；list_accounts 工具默认传 active。"""
    try:
        params = account_list_query(count=count, platform=platform, status=status)
        body = await _get("/api/v1/accounts/", params=params)
        items = body.get("items") or []
        slim = []
        for account in items:
            account_id = account.get("account_id") or account.get("id") or account.get("accountId")
            slim.append({
                "id": account_id,
                "account_id": account_id,
                "name": account.get("name") or account.get("nickname") or account.get("original_name"),
                "platform": account.get("platform"),
                "platform_name": account.get("platform_name") or account.get("platformName"),
                "status": account.get("status"),
            })
        data = {"total": body.get("total", len(slim)), "accounts": slim}
        lines = [f"找到 {data['total']} 个账号："]
        for account in slim:
            lines.append(
                f"- [ID: {account.get('account_id')}] {account.get('platform') or 'unknown'} - "
                f"{account.get('name') or 'N/A'} ({account.get('status') or 'unknown'})"
            )
        return {"ok": True, "message": "", "output": "\n".join(lines), "data": data}
    except Exception as exc:  # noqa: BLE001
        return _err(f"accounts 失败（后端需运行在 {BACKEND_URL}）: {exc}")


async def fetch_history(
    platform: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = 100,
) -> Dict[str, Any]:
    """查询发布历史（可筛选）。"""
    try:
        params: Dict[str, Any] = {"limit": limit}
        if platform is not None:
            params["platform"] = platform
        if status:
            params["status"] = status
        body = await _get("/api/v1/publish/history", params=params)
        data = body.get("data") or []
        for item in data:
            if isinstance(item, dict) and item.get("error_message"):
                item["error_message"] = _short(item["error_message"])
        return _ok({"total": len(data), "history": data}, body.get("message", ""))
    except Exception as exc:  # noqa: BLE001
        return _err(f"history 失败（后端需运行在 {BACKEND_URL}）: {exc}")


async def publish_batch(
    file_ids: List[int],
    accounts: List[str],
    title: str,
    platform: Optional[int] = None,
    description: Optional[str] = None,
    topics: Optional[List[str]] = None,
    scheduled_time: Optional[str] = None,
    platform_material_presets: Optional[Dict[str, str]] = None,
    platform_settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """把素材批量发布到账号（Celery + 浏览器模式，不走 HTTP 逆向登录）。"""
    try:
        body: Dict[str, Any] = {
            "file_ids": file_ids,
            "accounts": accounts,
            "title": title,
            "platform": platform,
            "description": description or "",
            "topics": topics or [],
        }
        if scheduled_time:
            body["scheduled_time"] = scheduled_time
        if platform_material_presets:
            body["items"] = [{"file_id": file_id, "platform_material_presets": platform_material_presets} for file_id in file_ids]
        if platform_settings:
            body["platform_settings"] = platform_settings
        result = await _post("/api/v1/publish/batch", body)
        data = result.get("data") or result
        return _ok({"publish": data}, result.get("message", ""))
    except Exception as exc:  # noqa: BLE001
        return _err(f"publish 失败（后端需运行在 {BACKEND_URL}）: {exc}")
