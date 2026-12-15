"""账号列表的状态过滤：`status="all"` 必须表示「不按状态过滤」。

历史缺陷：services.list_accounts 用 `if status:` 直接把入参当字面值比较，
`a['status'] == 'all'` 永远不成立，于是 status=all 返回 0 条。调用方（MCP
工具、CLI、脚本）会据此误判账号库为空。
"""
import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from fastapi_app.api.v1.accounts.services import AccountService  # noqa: E402


ACCOUNTS = [
    {"account_id": "a1", "platform": "douyin", "name": "在线号", "status": "valid"},
    {"account_id": "a2", "platform": "douyin", "name": "过期号", "status": "expired"},
    {"account_id": "a3", "platform": "bilibili", "name": "B站号", "status": "valid"},
]


def _run(service: AccountService, **kwargs):
    return asyncio.run(service.list_accounts(**kwargs))


@pytest.fixture()
def service():
    svc = AccountService()
    with patch.object(svc.manager, "list_flat_accounts", return_value=[dict(a) for a in ACCOUNTS]):
        yield svc


@pytest.mark.parametrize("status_value", ["all", "ALL", " all ", "*", "any"])
def test_status_all_means_no_status_filter(service, status_value):
    result = _run(service, status=status_value)
    assert result["total"] == 3, f"status={status_value!r} 应返回全部账号"
    assert {a["account_id"] for a in result["items"]} == {"a1", "a2", "a3"}


def test_missing_status_returns_everything(service):
    result = _run(service)
    assert result["total"] == 3


def test_real_status_still_filters(service):
    result = _run(service, status="valid")
    assert result["total"] == 2
    assert {a["account_id"] for a in result["items"]} == {"a1", "a3"}

    result = _run(service, status="expired")
    assert result["total"] == 1
    assert result["items"][0]["account_id"] == "a2"


def test_status_all_combines_with_platform(service):
    result = _run(service, platform="douyin", status="all")
    assert result["total"] == 2
    assert {a["account_id"] for a in result["items"]} == {"a1", "a2"}


def test_empty_string_status_is_treated_as_no_filter(service):
    result = _run(service, status="")
    assert result["total"] == 3
