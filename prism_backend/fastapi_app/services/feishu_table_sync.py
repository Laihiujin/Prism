"""官方数据中台 -> 飞书多维表格（Bitable）/ 飞书电子表格（Sheet）直连同步服务。

复用本机已配置且具备云文档/表格权限的飞书 Bot（如 HermesBot-Uu / HermesBot-Vv），
将当前工作区的创作者中心深度明细（含 5秒跳出/完播、2秒跳出、CTR、均播时长、硬币弹幕）
与 30 天日级运营报表一键写入飞书多维表格或飞书电子表格，并自动开启组织内可编辑分享。

安全约束：
- 仅在内存中读取 Bot 凭证换取 tenant_access_token；不向日志、返回值或持久化文件写入任何
  app_id / app_secret / token / open_id。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from loguru import logger

from fastapi_app.core.config import settings
from fastapi_app.services.official_media_store import OfficialMediaStore
from fastapi_app.services.tool_catalog import prism_tool

FEISHU_OPEN_API = "https://open.feishu.cn/open-apis"

# 优先使用已验证具备 bitable / sheets / drive:permission 权限的 Bot 槽位
_PREFERRED_BOT_ORDER = ("bot-3", "bot-1", "bot-2", "bot-4")

# ---------------------------------------------------------------------------
# 共享导出表结构（与 /api/v1/official-data/export 保持完全一致）
# ---------------------------------------------------------------------------

WORK_FIELDS: List[Tuple[str, str, int]] = [
    # (字段名, dict key, Bitable 字段类型: 1=文本, 2=数字)
    ("作品ID", "workId", 1),
    ("平台", "platformLabel", 1),
    ("账号名称", "accountName", 1),
    ("官方账号ID", "publicAccountId", 1),
    ("标题", "title", 1),
    ("发布时间", "publishedAt", 1),
    ("发布状态", "publishStatus", 1),
    ("可见性", "visibility", 1),
    ("播放/阅读", "views", 2),
    ("点赞", "likes", 2),
    ("评论", "comments", 2),
    ("收藏", "favorites", 2),
    ("分享/转发", "shares", 2),
    ("总互动", "interactions", 2),
    ("5秒跳出率(%)", "bounceRate5s", 2),
    ("5秒完播率(%)", "completionRate5s", 2),
    ("2秒跳出率(%)", "bounceRate2s", 2),
    ("完整完播率(%)", "fullPlayRate", 2),
    ("平均播放时长(s)", "avgPlayTimeSec", 2),
    ("视频时长(s)", "duration", 2),
    ("封面点击率CTR(%)", "coverCtr", 2),
    ("曝光量", "exposureCount", 2),
    ("作品涨粉", "followCount", 2),
    ("B站硬币", "coinCount", 2),
    ("B站弹幕", "danmakuCount", 2),
    ("作品链接", "workUrl", 1),
    ("更新时间", "updatedAt", 1),
]

DAILY_FIELDS: List[Tuple[str, str, int]] = [
    ("日期", "statDate", 1),
    ("上报账号数", "accountsReporting", 2),
    ("日播放/阅读", "views", 2),
    ("日点赞", "likes", 2),
    ("日评论", "comments", 2),
    ("日收藏", "favorites", 2),
    ("日分享", "shares", 2),
    ("累计粉丝", "followersTotal", 2),
    ("净增粉丝", "netFollowers", 2),
    ("新增粉丝", "newFollowers", 2),
    ("取关数", "unfollows", 2),
    ("主页访问", "profileVisits", 2),
    ("当日发文", "publishedCount", 2),
    ("视频号推荐", "recommendations", 2),
    ("B站日硬币", "coinCount", 2),
    ("B站日弹幕", "danmakuCount", 2),
]

ACCOUNT_FIELDS: List[Tuple[str, str, int]] = [
    ("账号名称", "accountName", 1),
    ("平台", "platformLabel", 1),
    ("官方账号ID", "publicAccountId", 1),
    ("粉丝数", "followersTotal", 2),
    ("作品数", "worksCount", 2),
    ("累计播放/阅读", "totalViews", 2),
    ("累计互动", "totalInteractions", 2),
    ("最近同步时间", "lastSyncedAt", 1),
]


def _runtime_data_dir() -> Path:
    env_dir = os.environ.get("PRISM_RUNTIME_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parents[3] / "runtime-data"


def _state_file() -> Path:
    ws_id = settings.WORKSPACE_ID or "default"
    safe_ws = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in ws_id)
    target = _runtime_data_dir() / "official_media" / f"feishu_export_state_{safe_ws}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _load_sync_state() -> Dict[str, Any]:
    path = _state_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_sync_state(state: Dict[str, Any]) -> None:
    path = _state_file()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _parse_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def _discover_bot_entries() -> List[Dict[str, Any]]:
    """读取本机已配置飞书凭证的 Bot 列表（仅内存使用，不对外返回凭证）。"""
    bots_root = _runtime_data_dir() / "hermes-bots"
    entries: List[Dict[str, Any]] = []
    seen: set[str] = set()

    if bots_root.is_dir():
        ordered = list(_PREFERRED_BOT_ORDER) + sorted(
            d.name for d in bots_root.iterdir() if d.is_dir() and d.name not in _PREFERRED_BOT_ORDER
        )
        for name in ordered:
            d = bots_root / name
            env_file = d / ".env"
            if not env_file.is_file() or name in seen:
                continue
            cfg = _parse_env_file(env_file)
            app_id = cfg.get("FEISHU_APP_ID") or ""
            app_secret = cfg.get("FEISHU_APP_SECRET") or ""
            if not app_id or not app_secret:
                continue
            seen.add(name)
            owners: List[str] = []
            for key in ("FEISHU_ALLOWED_USERS", "FEISHU_RECIPIENT_OPEN_ID"):
                raw = cfg.get(key) or ""
                for item in raw.split(","):
                    oid = item.strip()
                    if oid.startswith("ou_") and len(oid) > 8 and oid not in owners:
                        owners.append(oid)
            entries.append(
                {
                    "bot_id": name,
                    "app_id": app_id,
                    "app_secret": app_secret,
                    "owner_open_ids": owners,
                }
            )

    # 兜底：若 runtime-data/feishu/.env 存在则加入候选尾部
    feishu_env = _runtime_data_dir() / "feishu" / ".env"
    if feishu_env.is_file():
        cfg = _parse_env_file(feishu_env)
        app_id = cfg.get("PRISM_FEISHU_APP_ID") or ""
        app_secret = cfg.get("PRISM_FEISHU_APP_SECRET") or ""
        if app_id and app_secret:
            owners = []
            oid = (cfg.get("PRISM_FEISHU_RECIPIENT_OPEN_ID") or "").strip()
            if oid.startswith("ou_") and len(oid) > 8:
                owners.append(oid)
            entries.append(
                {
                    "bot_id": "feishu-project",
                    "app_id": app_id,
                    "app_secret": app_secret,
                    "owner_open_ids": owners,
                }
            )
    return entries


def _collect_all_owner_open_ids(entries: List[Dict[str, Any]]) -> List[str]:
    result: List[str] = []
    for entry in entries:
        for oid in entry.get("owner_open_ids") or []:
            if oid not in result:
                result.append(oid)
    return result


async def _feishu_request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    token: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    headers: Dict[str, str] = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{FEISHU_OPEN_API}{path}"
    resp = await client.request(method, url, headers=headers, json=payload, params=params)
    try:
        data = resp.json()
    except ValueError:
        data = {"code": resp.status_code, "msg": resp.text[:300]}
    if not isinstance(data, dict):
        data = {"code": resp.status_code, "msg": str(data)[:300]}
    return data


async def _get_tenant_token(client: httpx.AsyncClient, entry: Dict[str, Any]) -> str:
    res = await _feishu_request(
        client,
        "POST",
        "/auth/v3/tenant_access_token/internal",
        payload={"app_id": entry["app_id"], "app_secret": entry["app_secret"]},
    )
    token = res.get("tenant_access_token")
    if res.get("code") != 0 or not token:
        raise RuntimeError(f"飞书 Bot({entry['bot_id']}) 鉴权失败：{res.get('msg') or res.get('code')}")
    return str(token)


async def _resolve_capable_bot(
    client: httpx.AsyncClient,
    target: str,
    preferred_bot_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], str, str, List[str]]:
    """挑选一个具备目标表格权限（bitable 或 sheet）的飞书 Bot。"""
    entries = _discover_bot_entries()
    if not entries:
        raise RuntimeError("未在本机 runtime-data 中找到已配置的飞书 Bot 凭证")
    all_owners = _collect_all_owner_open_ids(entries)

    if preferred_bot_id:
        ordered = [e for e in entries if e["bot_id"] == preferred_bot_id] + [
            e for e in entries if e["bot_id"] != preferred_bot_id
        ]
    else:
        ordered = entries

    probe_path = (
        "/bitable/v1/apps/bascnScopeProbe000"
        if target == "bitable"
        else "/sheets/v3/spreadsheets/shtcnScopeProbe000"
    )
    errors: List[str] = []
    for entry in ordered:
        try:
            token = await _get_tenant_token(client, entry)
            probe = await _feishu_request(client, "GET", probe_path, token=token)
            if probe.get("code") == 99991672:
                errors.append(f"{entry['bot_id']}: 缺少{target}权限")
                continue
            info = await _feishu_request(client, "GET", "/bot/v3/info/", token=token)
            bot_name = (
                ((info.get("bot") or {}).get("app_name"))
                or ((info.get("bot") or {}).get("name"))
                or entry["bot_id"]
            )
            return entry, token, str(bot_name), all_owners
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{entry['bot_id']}: {exc}")
    raise RuntimeError("当前已配置的飞书 Bot 均未开通对应表格权限：" + "；".join(errors))


def _col_letter(col_index_1based: int) -> str:
    n = col_index_1based
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _clean_text(val: Any) -> str:
    if val is None:
        return ""
    return str(val).replace("\r", " ").replace("\n", " ").strip()


def _clean_number(val: Any) -> Optional[float | int]:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return val
    try:
        num = float(val)
        return int(num) if num.is_integer() else round(num, 4)
    except (TypeError, ValueError):
        return None


def _row_to_bitable_fields(item: Dict[str, Any], schema: List[Tuple[str, str, int]]) -> Dict[str, Any]:
    fields: Dict[str, Any] = {}
    for field_name, key, ftype in schema:
        val = item.get(key)
        if key == "platformLabel" and not val:
            val = item.get("platform")
        if ftype == 2:
            num = _clean_number(val)
            if num is not None:
                fields[field_name] = num
        else:
            txt = _clean_text(val)
            if txt:
                fields[field_name] = txt
    return fields


def _row_to_sheet_values(item: Dict[str, Any], schema: List[Tuple[str, str, int]]) -> List[Any]:
    row: List[Any] = []
    for _, key, ftype in schema:
        val = item.get(key)
        if key == "platformLabel" and not val:
            val = item.get("platform")
        if ftype == 2:
            num = _clean_number(val)
            row.append("" if num is None else num)
        else:
            row.append(_clean_text(val))
    return row


async def _grant_feishu_permissions(
    client: httpx.AsyncClient,
    token: str,
    doc_token: str,
    doc_type: str,
    owner_open_ids: List[str],
) -> Dict[str, Any]:
    """为创建出来的飞书多维表格/电子表格开启组织内可编辑并授予管理员完整权限。"""
    granted_owners = 0
    for oid in owner_open_ids:
        res = await _feishu_request(
            client,
            "POST",
            f"/drive/v1/permissions/{doc_token}/members",
            token=token,
            params={"type": doc_type, "need_notification": "false"},
            payload={"member_type": "openid", "member_id": oid, "perm": "full_access"},
        )
        if res.get("code") == 0:
            granted_owners += 1
        else:
            logger.warning(f"feishu grant member perm failed doc_type={doc_type} code={res.get('code')}")

    pub_res = await _feishu_request(
        client,
        "PATCH",
        f"/drive/v1/permissions/{doc_token}/public",
        token=token,
        params={"type": doc_type},
        payload={
            "external_access": False,
            "security_entity": "anyone_can_view",
            "comment_entity": "anyone_can_view",
            "share_entity": "anyone",
            "link_share_entity": "tenant_editable",
        },
    )
    link_shared = pub_res.get("code") == 0
    if not link_shared:
        logger.warning(f"feishu patch public perm failed doc_type={doc_type} code={pub_res.get('code')} msg={pub_res.get('msg')}")
    return {
        "owner_full_access_count": granted_owners,
        "tenant_editable": link_shared,
    }


def _load_export_dataset(
    platform: Optional[str] = None,
    account_id: Optional[str] = None,
    days: int = 30,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    store = OfficialMediaStore()
    works = store.list_works(platform=platform, public_account_id=account_id, limit=1000, offset=0)["items"]
    daily = store.daily_series(days=days, platform=platform, public_account_id=account_id)
    accounts = store.list_accounts(platform=platform)
    if account_id:
        accounts = [a for a in accounts if a.get("publicAccountId") == account_id]
    return works, daily, accounts


async def _ensure_bitable_table(
    client: httpx.AsyncClient,
    token: str,
    app_token: str,
    table_name: str,
    schema: List[Tuple[str, str, int]],
    existing_tables: Dict[str, str],
) -> str:
    """存在则清空旧行复用（保持表结构），不存在则新建带完整字段的数据表。"""
    if table_name in existing_tables:
        table_id = existing_tables[table_name]
        # 清空已有记录以保证幂等全量同步
        page_token: Optional[str] = None
        record_ids: List[str] = []
        while True:
            params: Dict[str, Any] = {"page_size": 500}
            if page_token:
                params["page_token"] = page_token
            res = await _feishu_request(
                client,
                "GET",
                f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
                token=token,
                params=params,
            )
            if res.get("code") != 0:
                break
            data = res.get("data") or {}
            for item in data.get("items") or []:
                rid = item.get("record_id")
                if rid:
                    record_ids.append(str(rid))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token")
        for i in range(0, len(record_ids), 500):
            chunk = record_ids[i : i + 500]
            await _feishu_request(
                client,
                "POST",
                f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_delete",
                token=token,
                payload={"records": chunk},
            )
        # 补齐可能新增的列
        f_res = await _feishu_request(
            client,
            "GET",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
            token=token,
            params={"page_size": 100},
        )
        existing_field_names = {
            item.get("field_name")
            for item in ((f_res.get("data") or {}).get("items") or [])
            if item.get("field_name")
        }
        for fname, _, ftype in schema:
            if fname not in existing_field_names:
                await _feishu_request(
                    client,
                    "POST",
                    f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
                    token=token,
                    payload={"field_name": fname, "type": ftype},
                )
        return table_id

    fields_payload = [{"field_name": fname, "type": ftype} for fname, _, ftype in schema]
    res = await _feishu_request(
        client,
        "POST",
        f"/bitable/v1/apps/{app_token}/tables",
        token=token,
        payload={
            "table": {
                "name": table_name,
                "default_view_name": "默认视图",
                "fields": fields_payload,
            }
        },
    )
    if res.get("code") != 0:
        raise RuntimeError(f"创建飞书多维表格数据表 [{table_name}] 失败：{res.get('msg') or res.get('code')}")
    return str((res.get("data") or {}).get("table_id") or "")


async def _batch_insert_bitable(
    client: httpx.AsyncClient,
    token: str,
    app_token: str,
    table_id: str,
    rows: List[Dict[str, Any]],
    schema: List[Tuple[str, str, int]],
) -> int:
    records = [{"fields": _row_to_bitable_fields(item, schema)} for item in rows]
    records = [r for r in records if r["fields"]]
    inserted = 0
    for i in range(0, len(records), 500):
        chunk = records[i : i + 500]
        res = await _feishu_request(
            client,
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create",
            token=token,
            payload={"records": chunk},
        )
        if res.get("code") != 0:
            raise RuntimeError(f"写入飞书多维表格记录失败：{res.get('msg') or res.get('code')}")
        inserted += len((res.get("data") or {}).get("records") or chunk)
    return inserted


async def get_feishu_export_status() -> Dict[str, Any]:
    """只读返回当前工作区飞书表格同步状态与可用 Bot 摘要（不含任何密钥）。"""
    entries = _discover_bot_entries()
    state = _load_sync_state()
    capable_bots: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        for entry in entries:
            try:
                token = await _get_tenant_token(client, entry)
                bitable_probe = await _feishu_request(client, "GET", "/bitable/v1/apps/bascnScopeProbe000", token=token)
                sheet_probe = await _feishu_request(client, "GET", "/sheets/v3/spreadsheets/shtcnScopeProbe000", token=token)
                info = await _feishu_request(client, "GET", "/bot/v3/info/", token=token)
                bot_name = ((info.get("bot") or {}).get("app_name")) or entry["bot_id"]
                bitable_ok = bitable_probe.get("code") != 99991672
                sheet_ok = sheet_probe.get("code") != 99991672
                if bitable_ok or sheet_ok:
                    capable_bots.append(
                        {
                            "bot_id": entry["bot_id"],
                            "bot_name": str(bot_name),
                            "bitable": bitable_ok,
                            "sheet": sheet_ok,
                        }
                    )
            except Exception:  # noqa: BLE001
                continue
    return {
        "workspace_id": settings.WORKSPACE_ID or "default",
        "ready": len(capable_bots) > 0,
        "bots": capable_bots,
        "last_bitable": state.get("bitable"),
        "last_sheet": state.get("sheet"),
    }


async def sync_official_data_to_bitable(
    platform: Optional[str] = None,
    account_id: Optional[str] = None,
    days: int = 30,
    reuse_existing: bool = True,
    title: Optional[str] = None,
    bot_id: Optional[str] = None,
) -> Dict[str, Any]:
    """将当前工作区官方数据中台明细（作品 + 日报 + 账号）写入飞书多维表格并返回链接。"""
    works, daily, accounts = _load_export_dataset(platform=platform, account_id=account_id, days=days)
    ws_id = settings.WORKSPACE_ID or "default"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    scope_tag = platform or "全平台"
    doc_title = title or f"Prism官方数据中台({ws_id}-{scope_tag}) {stamp}"

    state = _load_sync_state()
    saved_bitable = state.get("bitable") if isinstance(state.get("bitable"), dict) else None

    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        entry, token, bot_name, owner_open_ids = await _resolve_capable_bot(client, "bitable", bot_id)

        app_token = ""
        url = ""
        default_table_id = ""
        reused = False

        # 仅当无平台过滤且要求复用时，优先复用本工作区上次创建的多维表格
        if reuse_existing and not platform and not account_id and saved_bitable and saved_bitable.get("app_token"):
            cand_token = str(saved_bitable["app_token"])
            check = await _feishu_request(client, "GET", f"/bitable/v1/apps/{cand_token}", token=token)
            if check.get("code") == 0:
                app_token = cand_token
                url = str(saved_bitable.get("url") or f"https://feishu.cn/base/{app_token}")
                reused = True

        if not app_token:
            created = await _feishu_request(
                client,
                "POST",
                "/bitable/v1/apps",
                token=token,
                payload={"name": doc_title},
            )
            if created.get("code") != 0:
                raise RuntimeError(f"创建飞书多维表格失败：{created.get('msg') or created.get('code')}")
            app_info = (created.get("data") or {}).get("app") or {}
            app_token = str(app_info.get("app_token") or "")
            url = str(app_info.get("url") or f"https://feishu.cn/base/{app_token}")
            default_table_id = str(app_info.get("default_table_id") or "")

        # 查询已有数据表
        t_res = await _feishu_request(
            client,
            "GET",
            f"/bitable/v1/apps/{app_token}/tables",
            token=token,
            params={"page_size": 100},
        )
        existing_tables: Dict[str, str] = {
            str(t.get("name")): str(t.get("table_id"))
            for t in ((t_res.get("data") or {}).get("items") or [])
            if t.get("name") and t.get("table_id")
        }

        works_tid = await _ensure_bitable_table(client, token, app_token, "作品深度明细", WORK_FIELDS, existing_tables)
        daily_tid = await _ensure_bitable_table(client, token, app_token, "日级运营报表", DAILY_FIELDS, existing_tables)
        acct_tid = await _ensure_bitable_table(client, token, app_token, "账号概览", ACCOUNT_FIELDS, existing_tables)

        # 新建的多维表格清理默认空数据表
        if default_table_id and default_table_id not in (works_tid, daily_tid, acct_tid):
            await _feishu_request(
                client,
                "DELETE",
                f"/bitable/v1/apps/{app_token}/tables/{default_table_id}",
                token=token,
            )

        work_rows = await _batch_insert_bitable(client, token, app_token, works_tid, works, WORK_FIELDS)
        daily_rows = await _batch_insert_bitable(client, token, app_token, daily_tid, daily, DAILY_FIELDS)
        account_rows = await _batch_insert_bitable(client, token, app_token, acct_tid, accounts, ACCOUNT_FIELDS)

        share_status = await _grant_feishu_permissions(client, token, app_token, "bitable", owner_open_ids)

    synced_at = datetime.now().isoformat(timespec="seconds")
    result = {
        "target": "bitable",
        "title": doc_title if not reused else (saved_bitable.get("title") or doc_title),
        "app_token": app_token,
        "url": url,
        "reused": reused,
        "bot_id": entry["bot_id"],
        "bot_name": bot_name,
        "work_rows": work_rows,
        "daily_rows": daily_rows,
        "account_rows": account_rows,
        "tables": ["作品深度明细", "日级运营报表", "账号概览"],
        "share_status": share_status,
        "synced_at": synced_at,
    }
    if not platform and not account_id:
        state["bitable"] = {
            "app_token": app_token,
            "url": url,
            "title": result["title"],
            "bot_id": entry["bot_id"],
            "bot_name": bot_name,
            "work_rows": work_rows,
            "daily_rows": daily_rows,
            "account_rows": account_rows,
            "synced_at": synced_at,
        }
        _save_sync_state(state)
    return result


async def sync_official_data_to_sheet(
    platform: Optional[str] = None,
    account_id: Optional[str] = None,
    days: int = 30,
    title: Optional[str] = None,
    bot_id: Optional[str] = None,
) -> Dict[str, Any]:
    """将当前工作区官方数据中台明细写入新建飞书电子表格（3 个工作表）并返回链接。"""
    works, daily, accounts = _load_export_dataset(platform=platform, account_id=account_id, days=days)
    ws_id = settings.WORKSPACE_ID or "default"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    scope_tag = platform or "全平台"
    doc_title = title or f"Prism官方数据明细({ws_id}-{scope_tag}) {stamp}"

    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        entry, token, bot_name, owner_open_ids = await _resolve_capable_bot(client, "sheet", bot_id)

        created = await _feishu_request(
            client,
            "POST",
            "/sheets/v3/spreadsheets",
            token=token,
            payload={"title": doc_title},
        )
        if created.get("code") != 0:
            raise RuntimeError(f"创建飞书电子表格失败：{created.get('msg') or created.get('code')}")
        sp = (created.get("data") or {}).get("spreadsheet") or {}
        sp_token = str(sp.get("spreadsheet_token") or "")
        url = str(sp.get("url") or f"https://feishu.cn/sheets/{sp_token}")

        # 查询初始工作表 ID
        q_res = await _feishu_request(
            client,
            "GET",
            f"/sheets/v3/spreadsheets/{sp_token}/sheets/query",
            token=token,
        )
        sheets_list = (q_res.get("data") or {}).get("sheets") or []
        if not sheets_list:
            raise RuntimeError("飞书电子表格初始工作表查询失败")
        first_sid = str(sheets_list[0].get("sheet_id"))

        # 重命名首个工作表并新增「日级运营报表」「账号概览」
        upd = await _feishu_request(
            client,
            "POST",
            f"/sheets/v2/spreadsheets/{sp_token}/sheets_batch_update",
            token=token,
            payload={
                "requests": [
                    {"updateSheet": {"properties": {"sheetId": first_sid, "title": "作品深度明细"}}},
                    {"addSheet": {"properties": {"title": "日级运营报表", "index": 1}}},
                    {"addSheet": {"properties": {"title": "账号概览", "index": 2}}},
                ]
            },
        )
        if upd.get("code") != 0:
            raise RuntimeError(f"初始化飞书电子表格工作表失败：{upd.get('msg') or upd.get('code')}")
        replies = (upd.get("data") or {}).get("replies") or []
        daily_sid = str(((replies[1].get("addSheet") or {}).get("properties") or {}).get("sheetId") or "")
        acct_sid = str(((replies[2].get("addSheet") or {}).get("properties") or {}).get("sheetId") or "")

        # 构造 3 个工作表的二维数组并批量写入
        work_matrix = [[f[0] for f in WORK_FIELDS]] + [_row_to_sheet_values(w, WORK_FIELDS) for w in works]
        daily_matrix = [[f[0] for f in DAILY_FIELDS]] + [_row_to_sheet_values(d, DAILY_FIELDS) for d in daily]
        acct_matrix = [[f[0] for f in ACCOUNT_FIELDS]] + [_row_to_sheet_values(a, ACCOUNT_FIELDS) for a in accounts]

        value_ranges = [
            {
                "range": f"{first_sid}!A1:{_col_letter(len(WORK_FIELDS))}{len(work_matrix)}",
                "values": work_matrix,
            },
            {
                "range": f"{daily_sid}!A1:{_col_letter(len(DAILY_FIELDS))}{len(daily_matrix)}",
                "values": daily_matrix,
            },
            {
                "range": f"{acct_sid}!A1:{_col_letter(len(ACCOUNT_FIELDS))}{len(acct_matrix)}",
                "values": acct_matrix,
            },
        ]
        wr = await _feishu_request(
            client,
            "POST",
            f"/sheets/v2/spreadsheets/{sp_token}/values_batch_update",
            token=token,
            payload={"valueRanges": value_ranges},
        )
        if wr.get("code") != 0:
            raise RuntimeError(f"写入飞书电子表格数据失败：{wr.get('msg') or wr.get('code')}")

        share_status = await _grant_feishu_permissions(client, token, sp_token, "sheet", owner_open_ids)

    synced_at = datetime.now().isoformat(timespec="seconds")
    result = {
        "target": "sheet",
        "title": doc_title,
        "spreadsheet_token": sp_token,
        "url": url,
        "bot_id": entry["bot_id"],
        "bot_name": bot_name,
        "work_rows": len(works),
        "daily_rows": len(daily),
        "account_rows": len(accounts),
        "sheets": ["作品深度明细", "日级运营报表", "账号概览"],
        "share_status": share_status,
        "synced_at": synced_at,
    }
    if not platform and not account_id:
        state = _load_sync_state()
        state["sheet"] = {
            "spreadsheet_token": sp_token,
            "url": url,
            "title": doc_title,
            "bot_id": entry["bot_id"],
            "bot_name": bot_name,
            "work_rows": len(works),
            "daily_rows": len(daily),
            "account_rows": len(accounts),
            "synced_at": synced_at,
        }
        _save_sync_state(state)
    return result


# ---------------------------------------------------------------------------
# 注册为 Prism MCP 工具（供 Hermes 飞书 Bot 直接调用）
# ---------------------------------------------------------------------------

@prism_tool(
    name="official_data_export_feishu_bitable",
    category="analytics",
    description="把当前工作区官方数据中台的创作者中心深度明细（作品27字段+30天日报+账号概览）直接同步到飞书多维表格，自动开启组织内可编辑权限并返回飞书链接。",
    parameters={
        "type": "object",
        "properties": {
            "platform": {"type": "string", "description": "可选平台筛选：douyin / xiaohongshu / bilibili / channels"},
            "days": {"type": "integer", "default": 30, "minimum": 1, "maximum": 365},
            "reuse_existing": {"type": "boolean", "default": True, "description": "是否复用并刷新当前工作区上次同步的多维表格"},
            "title": {"type": "string", "description": "可选自定义飞书多维表格标题"},
        },
    },
)
async def official_data_export_feishu_bitable(
    platform: Optional[str] = None,
    days: int = 30,
    reuse_existing: bool = True,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    data = await sync_official_data_to_bitable(
        platform=platform or None,
        days=int(days or 30),
        reuse_existing=bool(reuse_existing),
        title=title or None,
    )
    return {"success": True, "data": data}


@prism_tool(
    name="official_data_export_feishu_sheet",
    category="analytics",
    description="把当前工作区官方数据中台的创作者中心深度明细（作品27字段+30天日报+账号概览）直接导出为新建飞书电子表格，自动开启组织内可编辑权限并返回飞书链接。",
    parameters={
        "type": "object",
        "properties": {
            "platform": {"type": "string", "description": "可选平台筛选：douyin / xiaohongshu / bilibili / channels"},
            "days": {"type": "integer", "default": 30, "minimum": 1, "maximum": 365},
            "title": {"type": "string", "description": "可选自定义飞书电子表格标题"},
        },
    },
)
async def official_data_export_feishu_sheet(
    platform: Optional[str] = None,
    days: int = 30,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    data = await sync_official_data_to_sheet(
        platform=platform or None,
        days=int(days or 30),
        title=title or None,
    )
    return {"success": True, "data": data}


# ---------------------------------------------------------------------------
# 舆情控制中台 -> 飞书多维表格 / 飞书电子表格
# ---------------------------------------------------------------------------

SENTIMENT_FIELDS: List[Tuple[str, str, int]] = [
    ("平台", "platform", 1),
    ("关键词", "keyword", 1),
    ("情感倾向", "sentiment", 1),
    ("风险等级", "risk_level", 1),
    ("处置状态", "status", 1),
    ("作者", "author_name", 1),
    ("标题", "title", 1),
    ("点赞", "likes", 2),
    ("评论", "comments", 2),
    ("收藏", "collects", 2),
    ("分享", "shares", 2),
    ("命中风险词", "matched_risk_words_str", 1),
    ("采集通道", "crawl_source", 1),
    ("发布时间", "publish_time", 1),
    ("采集时间", "collected_at", 1),
    ("原帖链接", "url", 1),
]


async def sync_sentiment_to_feishu(
    *,
    target: str,
    items: List[Dict[str, Any]],
    title: Optional[str] = None,
) -> Dict[str, Any]:
    """将舆情控制中台明细导出到飞书多维表格或飞书电子表格，自动开启组织内可编辑权限。"""
    normalized_rows = [
        {
            **it,
            "matched_risk_words_str": ",".join(it.get("matched_risk_words") or []),
        }
        for it in items
    ]
    now_tag = datetime.now().strftime("%Y-%m-%d %H:%M")
    doc_title = title or f"Prism 舆情控制中台明细 ({now_tag})"

    async with httpx.AsyncClient(timeout=35.0) as client:
        entry, token, bot_name, owner_ids = await _resolve_capable_bot(client, target)
        if target == "bitable":
            created = await _feishu_request(
                client, "POST", "/bitable/v1/apps", token, payload={"name": doc_title}
            )
            app_info = (created.get("data") or {}).get("app") or {}
            app_token = str(app_info.get("app_token") or "")
            url = str(app_info.get("url") or f"https://feishu.cn/base/{app_token}")
            table_id = await _ensure_bitable_table(client, token, app_token, "舆情明细", SENTIMENT_FIELDS, [])
            inserted = await _batch_insert_bitable(client, token, app_token, table_id, normalized_rows, SENTIMENT_FIELDS)
            await _grant_feishu_permissions(client, token, app_token, "bitable", owner_ids)
            return {
                "target": "bitable",
                "title": doc_title,
                "url": url,
                "rows": inserted,
                "bot_name": bot_name,
            }

        # target == "sheet"
        created = await _feishu_request(
            client, "POST", "/sheets/v3/spreadsheets", token, payload={"title": doc_title}
        )
        sp_info = (created.get("data") or {}).get("spreadsheet") or {}
        sp_token = str(sp_info.get("spreadsheet_token") or "")
        url = str(sp_info.get("url") or f"https://feishu.cn/sheets/{sp_token}")
        meta = await _feishu_request(client, "GET", f"/sheets/v3/spreadsheets/{sp_token}/sheets/query", token)
        sheets = (meta.get("data") or {}).get("sheets") or []
        sheet_id = str(sheets[0].get("sheet_id") or "") if sheets else ""
        header = [f[0] for f in SENTIMENT_FIELDS]
        values = [header] + [_row_to_sheet_values(r, SENTIMENT_FIELDS) for r in normalized_rows[:1000]]
        if sheet_id and values:
            last_col = _col_letter(len(header))
            await _feishu_request(
                client,
                "PUT",
                f"/sheets/v2/spreadsheets/{sp_token}/values",
                token,
                payload={"valueRange": {"range": f"{sheet_id}!A1:{last_col}{len(values)}", "values": values}},
            )
        await _grant_feishu_permissions(client, token, sp_token, "sheet", owner_ids)
        return {
            "target": "sheet",
            "title": doc_title,
            "url": url,
            "rows": len(normalized_rows[:1000]),
            "bot_name": bot_name,
        }
