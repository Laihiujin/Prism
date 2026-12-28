"""视频号/官媒全量推送到妙搭：作品不能停在 1000 条。

背景：`OfficialMediaStore.list_works` 内部会把 limit 夹到 1000，所以导出路由
传 `limit=200_000` 会被静默截断，2026-12-11 实测 1743 条只推了 1000 条。
修复是导出时按 offset 翻页取全量并分片（每 500 条一个请求）推送。
"""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi_app.services.official_media_store import OfficialMediaStore  # noqa: E402


def _make_store(tmp_path):
    store = OfficialMediaStore(db_path=tmp_path / "official_media.db")
    with store._connect() as conn:
        store.ensure_schema(conn)
        now = "2026-12-11T10:00:00"
        conn.execute(
            "INSERT INTO official_media_accounts (platform, public_account_id, account_name, created_at, updated_at) "
            "VALUES ('douyin', 'acct-many', '号A', ?, ?)", (now, now))
        rows = [
            ("douyin", "acct-many", "号A", f"work-{i:05d}", f"标题{i}", 100 + i, now)
            for i in range(1205)
        ]
        conn.executemany(
            "INSERT INTO official_media_works "
            "(platform, public_account_id, account_name, work_id, title, views, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        conn.commit()
    return store


def test_miaoda_export_paginates_all_works_past_1000(tmp_path, monkeypatch):
    from fastapi_app.api.v1.official_data_center import router as od_router
    from fastapi_app.services import official_media_store as oms

    store = _make_store(tmp_path)
    # 先锁住根因：list_works 本身确实只有 1000 条上限（若以后放开，此断言可改）
    assert len(store.list_works(platform="douyin", limit=200_000).get("items") or []) == 1000

    calls = []

    class FakeResponse:
        status_code = 200
        text = '{"ok": true}'

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            calls.append(json)
            return FakeResponse()

    monkeypatch.setattr(od_router, "get_media_store", lambda: store)
    monkeypatch.setattr(oms, "get_miaoda_config",
                        lambda: {"miaoda_url": "https://miaoda.test/app", "collector_key": "gw::uk"})
    monkeypatch.setattr("httpx.AsyncClient", FakeClient)

    result = asyncio.run(od_router.export_official_data_to_miaoda(
        od_router.MiaodaExportRequest(days=30)))
    data = result["data"]

    assert data["pushed_accounts"] == 1
    assert data["pushed_works"] == 1205
    assert data["total_works"] == 1205
    assert data["errors"] == []
    assert data["per_account"][0]["works"] == 1205

    # 分片：每片最多 500 条，总共 3 片，所有作品恰被推一次
    assert [len(c["works"]) for c in calls] == [500, 500, 205]
    got = [w["workId"] for c in calls for w in c["works"]]
    assert len(got) == 1205 and len(set(got)) == 1205
    assert all(c["platform"] == "douyin" and c["publicAccountId"] == "acct-many" for c in calls)
    # 日报只在第一片带，避免重复写
    assert all(c["daily"] == [] for c in calls[1:])
    # 每片 runId 唯一
    assert len({c["runId"] for c in calls}) == 3
