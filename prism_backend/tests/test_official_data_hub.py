"""官方数据中台（WS3）测试。

覆盖：
- 端点目录（4 平台 / 17 动作 / required_params）
- items 归一化（优先键、容错、200 条截断、count）
- 查询 + 快照持久化 + 回收记录 round-trip（tmp_path 独立 SQLite，不碰真实库）
- 中文错误：无 key / 未知平台/动作 / 缺参 / TikHub 请求失败
- 路由注册与 HTTP 契约（fastapi.testclient，无真实网络、无真实 TikHub key）
- tool_catalog 4 个工具登记、合法 JSON Schema、handler 行为（fake 依赖延迟 import）
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import types
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@contextmanager
def _tmp_dir():
    """测试临时目录：放在仓库内（沙箱允许写），用后删除，不碰系统 Temp。

    注意：不用 ``tempfile.mkdtemp`` —— Windows 沙箱下它创建的目录 ACL 会让
    当前进程后续写入被拒（sqlite 建库失败），改用显式 mkdir + 随机名。
    """
    base = ROOT / "tests" / ".tmp_official_data_hub"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"run_{uuid.uuid4().hex[:12]}"
    path.mkdir()
    try:
        yield str(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)
        try:
            base.rmdir()
        except OSError:
            pass

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from fastapi_app.services import official_data_hub as hub_mod  # noqa: E402
from fastapi_app.services.official_data_hub import (  # noqa: E402
    NO_KEY_MESSAGE,
    InvalidParamsError,
    OfficialDataError,
    OfficialDataHub,
    PLATFORMS,
    SnapshotNotFoundError,
    TikHubNotConfiguredError,
    TikHubRequestError,
    UnknownActionError,
    UnknownPlatformError,
    build_catalog,
    extract_items,
    normalize_payload,
)

# 官方数据中台默认 4 个平台 key（spec §1/§2.4）
EXPECTED_PLATFORMS = ["douyin_juliang", "xingtu", "xiaohongshu_pgy", "bilibili_huahuo"]


class FakeTikHubClient:
    """可注入的 TikHub 客户端：记录 request_path 调用并返回 fixture 响应。"""

    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.calls = []

    async def request_path(self, path, method="GET", *, params=None, json_body=None):
        self.calls.append(
            {"path": path, "method": method, "params": params, "json_body": json_body}
        )
        if self.error is not None:
            raise self.error
        if callable(self.payload):
            return self.payload(path, method, params, json_body)
        return self.payload


def _hub(tmpdir, client):
    return OfficialDataHub(db_path=str(Path(tmpdir) / "official_data_test.db"), client=client)


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------


class CatalogTests(unittest.TestCase):
    def test_platforms_and_actions_match_spec(self):
        catalog = build_catalog()
        self.assertEqual([p["key"] for p in catalog["platforms"]], EXPECTED_PLATFORMS)
        by_platform = {p["key"]: {a["key"]: a for a in p["actions"]} for p in catalog["platforms"]}

        self.assertEqual(
            set(by_platform["douyin_juliang"]),
            {"hot_words", "hot_topic", "keyword_trend", "daren_search"},
        )
        self.assertEqual(
            set(by_platform["xingtu"]),
            {"search_creator", "creator_detail", "ranking", "kolid"},
        )
        self.assertEqual(
            set(by_platform["xiaohongshu_pgy"]),
            {"bloggers", "blogger_detail", "content_square", "keyword_stat"},
        )
        self.assertEqual(
            set(by_platform["bilibili_huahuo"]),
            {"search_upper", "upper_detail", "upper_base_info", "popular_up_list", "popular_avid_list"},
        )

        creator_detail = by_platform["xingtu"]["creator_detail"]
        self.assertEqual(creator_detail["method"], "GET")
        self.assertEqual(creator_detail["path"], "/api/v1/douyin/xingtu_v2/get_author_base_info")
        self.assertEqual(creator_detail["required_params"], ["o_author_id"])

        keyword_stat = by_platform["xiaohongshu_pgy"]["keyword_stat"]
        self.assertEqual(keyword_stat["method"], "POST")
        self.assertEqual(keyword_stat["required_params"], ["search_word"])

        self.assertEqual(by_platform["douyin_juliang"]["hot_words"]["required_params"], [])

    def test_platform_labels_are_chinese(self):
        labels = {p["key"]: p["label"] for p in build_catalog()["platforms"]}
        self.assertEqual(labels["douyin_juliang"], "抖音巨量（巨量算数）")
        self.assertEqual(labels["xingtu"], "星图")
        self.assertEqual(labels["xiaohongshu_pgy"], "小红书蒲公英")
        self.assertEqual(labels["bilibili_huahuo"], "B站花火")

    def test_unknown_platform_lists_available_values(self):
        with self.assertRaises(UnknownPlatformError) as ctx:
            hub_mod.get_platform("not_a_platform")
        message = str(ctx.exception)
        self.assertIn("未知平台", message)
        for key in EXPECTED_PLATFORMS:
            self.assertIn(key, message)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_unknown_action_lists_available_actions(self):
        with self.assertRaises(UnknownActionError) as ctx:
            hub_mod.get_action("xingtu", "not_an_action")
        message = str(ctx.exception)
        self.assertIn("未知动作", message)
        self.assertIn("search_creator", message)
        self.assertEqual(ctx.exception.status_code, 400)


# ---------------------------------------------------------------------------
# items 归一化
# ---------------------------------------------------------------------------


class NormalizeTests(unittest.TestCase):
    def test_finds_authors_list(self):
        payload = {"code": 200, "data": {"authors": [{"nickname": "a"}], "total": 1}}
        result = normalize_payload(payload)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["count"], 1)
        self.assertIs(result["raw"], payload)

    def test_priority_key_wins_over_other_lists(self):
        payload = {"code": 200, "data": {"result": [{"x": 1}], "list": [{"y": 1}, {"y": 2}]}}
        result = normalize_payload(payload)
        self.assertEqual(result["items"], [{"y": 1}, {"y": 2}])
        self.assertEqual(result["count"], 2)

    def test_deep_nested_list_is_found(self):
        payload = {"code": 200, "data": {"resp": {"data": {"rows": [{"id": 1}, {"id": 2}]}}}}
        result = normalize_payload(payload)
        self.assertEqual(len(result["items"]), 2)

    def test_no_list_keeps_raw_and_uses_total(self):
        payload = {"code": 200, "data": {"summary": {"score": 9}, "total": 12}}
        result = normalize_payload(payload)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["count"], 12)
        self.assertEqual(result["raw"], payload)

    def test_top_level_payload_list_is_items(self):
        payload = [{"id": 1}, {"id": 2}]
        result = normalize_payload(payload)
        self.assertEqual(len(result["items"]), 2)

    def test_items_truncated_to_200_but_count_is_full_length(self):
        payload = {"code": 200, "data": {"list": [{"id": i} for i in range(250)]}}
        result = normalize_payload(payload)
        self.assertEqual(len(result["items"]), 200)
        self.assertEqual(result["count"], 250)

    def test_extract_items_tolerates_scalars(self):
        self.assertEqual(extract_items(None), ([], False))
        self.assertEqual(extract_items(42), ([], False))
        self.assertEqual(extract_items({"a": 1}), ([], False))

    def test_pgy_double_layer_envelope_finds_list(self):
        """蒲公英响应多包一层信封：data.data 里才是业务数据。"""
        payload = {
            "code": 200,
            "data": {"code": 0, "msg": "", "data": {"bloggers": [{"id": 1}, {"id": 2}], "total": 2}},
        }
        result = normalize_payload(payload)
        self.assertEqual(result["items"], [{"id": 1}, {"id": 2}])
        self.assertEqual(result["count"], 2)

    def test_pgy_double_layer_total_found_without_list(self):
        payload = {"code": 200, "data": {"code": 0, "data": {"total": 7}}}
        result = normalize_payload(payload)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["count"], 7)

    def test_empty_result_is_not_a_failure(self):
        """HTTP 200 空结果也计费：必须如实 success + count=0，不能当失败。"""
        payload = {"code": 200, "data": {"code": 0, "data": {"bloggers": []}}}
        result = normalize_payload(payload)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["count"], 0)


# ---------------------------------------------------------------------------
# 查询 / 持久化 / 回收记录
# ---------------------------------------------------------------------------


class QueryTests(unittest.TestCase):
    def test_health_and_catalog(self):
        with _tmp_dir() as tmp:
            health = _hub(tmp, None).health()
            self.assertFalse(health["configured"])
            self.assertEqual(health["platforms"], EXPECTED_PLATFORMS)
            self.assertNotIn("key", json.dumps(health).lower())

            client = FakeTikHubClient(payload={"code": 200, "data": {}})
            self.assertTrue(_hub(tmp, client).health()["configured"])
            self.assertEqual(_hub(tmp, client).catalog()["platforms"][0]["key"], "douyin_juliang")

    def test_get_query_normalizes_and_persists(self):
        payload = {
            "code": 200,
            "data": {"authors": [{"nickname": "甲"}, {"nickname": "乙"}], "total": 2},
        }
        client = FakeTikHubClient(payload=payload)
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            data = asyncio.run(
                hub.query("xingtu", "search_creator", {"keyword": "美食"})
            )
            self.assertEqual(data["platform"], "xingtu")
            self.assertEqual(data["action"], "search_creator")
            self.assertEqual(data["count"], 2)
            self.assertEqual(len(data["items"]), 2)
            self.assertTrue(data["persisted"])
            self.assertIsInstance(data["snapshot_id"], int)
            self.assertGreater(data["snapshot_id"], 0)
            self.assertIsInstance(data["elapsed_ms"], int)
            self.assertGreaterEqual(data["elapsed_ms"], 0)

            call = client.calls[0]
            self.assertEqual(call["path"], "/api/v1/douyin/xingtu_v2/search_creator")
            self.assertEqual(call["method"], "GET")
            self.assertEqual(call["params"], {"keyword": "美食"})
            self.assertIsNone(call["json_body"])

            history = hub.history()
            self.assertEqual(len(history["items"]), 1)
            entry = history["items"][0]
            self.assertEqual(entry["id"], data["snapshot_id"])
            self.assertEqual(entry["platform"], "xingtu")
            self.assertEqual(entry["item_count"], 2)
            self.assertIn("keyword=美食", entry["params_summary"])
            self.assertTrue(entry["created_at"])

    def test_post_query_passes_json_body(self):
        client = FakeTikHubClient(payload={"code": 200, "data": {"list": []}})
        with _tmp_dir() as tmp:
            data = asyncio.run(
                _hub(tmp, client).query(
                    "xiaohongshu_pgy", "keyword_stat", {"search_word": "护肤"}
                )
            )
            self.assertEqual(data["count"], 0)
            call = client.calls[0]
            self.assertEqual(call["method"], "POST")
            self.assertEqual(call["path"], "/api/v1/xiaohongshu/pgy/get_keyword_stat")
            self.assertEqual(call["json_body"], {"search_word": "护肤"})
            self.assertIsNone(call["params"])

    def test_douyin_index_post_uses_query_string_not_json_body(self):
        """巨量算数（douyin/index/*）的 POST 参数官方要求走 query string。"""
        client = FakeTikHubClient(payload={"code": 200, "data": {"list": []}})
        with _tmp_dir() as tmp:
            data = asyncio.run(
                _hub(tmp, client).query(
                    "douyin_juliang",
                    "keyword_trend",
                    {
                        "keyword_list": "美食,旅游",
                        "start_date": "2026-11-01",
                        "end_date": "2026-11-07",
                    },
                )
            )
            self.assertTrue(data["persisted"])
            call = client.calls[0]
            self.assertEqual(call["method"], "POST")
            self.assertEqual(
                call["path"], "/api/v1/douyin/index/fetch_multi_keyword_hot_trend"
            )
            self.assertEqual(
                call["params"],
                {
                    "keyword_list": "美食,旅游",
                    "start_date": "2026-11-01",
                    "end_date": "2026-11-07",
                },
            )
            self.assertIsNone(call["json_body"])

    def test_pgy_double_layer_empty_result_persists_as_success(self):
        payload = {"code": 200, "data": {"code": 0, "data": {"bloggers": []}}}
        client = FakeTikHubClient(payload=payload)
        with _tmp_dir() as tmp:
            data = asyncio.run(
                _hub(tmp, client).query(
                    "xiaohongshu_pgy",
                    "bloggers",
                    {
                        "page_num": 1,
                        "page_size": 20,
                        "keyword": "护肤",
                        "column": "美妆",
                        "sort": "综合",
                        "search_type": "笔记",
                    },
                )
            )
        self.assertEqual(data["count"], 0)
        self.assertEqual(data["items"], [])
        self.assertTrue(data["persisted"])
        call = client.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["json_body"]["keyword"], "护肤")
        self.assertIsNone(call["params"])

    def test_missing_required_param_is_chinese_error(self):
        with _tmp_dir() as tmp:
            hub = _hub(tmp, FakeTikHubClient(payload={"code": 200, "data": {}}))
            with self.assertRaises(InvalidParamsError) as ctx:
                asyncio.run(hub.query("xingtu", "creator_detail", {}))
        message = str(ctx.exception)
        self.assertIn("缺少必填参数", message)
        self.assertIn("o_author_id", message)
        self.assertIn("xingtu.creator_detail", message)

    def test_bilibili_search_upper_accepts_either_of_two_params(self):
        client = FakeTikHubClient(payload={"code": 200, "data": {"list": []}})
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            asyncio.run(hub.query("bilibili_huahuo", "search_upper", {"main_search": 1}))
            self.assertEqual(
                client.calls[0]["json_body"], {"main_search": 1}
            )
            with self.assertRaises(InvalidParamsError) as ctx:
                asyncio.run(hub.query("bilibili_huahuo", "search_upper", {}))
        message = str(ctx.exception)
        self.assertIn("nickname_or_mids", message)
        self.assertIn("main_search", message)

    def test_no_key_returns_exact_chinese_message(self):
        with _tmp_dir() as tmp:
            hub = _hub(tmp, None)
            with self.assertRaises(TikHubNotConfiguredError) as ctx:
                asyncio.run(hub.query("douyin_juliang", "hot_words", {}))
        self.assertEqual(str(ctx.exception), NO_KEY_MESSAGE)
        self.assertIn("TikHub API Key 未配置", str(ctx.exception))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_client_exception_wrapped_as_chinese_502(self):
        client = FakeTikHubClient(error=RuntimeError("HTTP 500 upstream boom"))
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            with self.assertRaises(TikHubRequestError) as ctx:
                asyncio.run(hub.query("douyin_juliang", "hot_words", {}))
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertIn("TikHub 请求失败", str(ctx.exception))
        self.assertIn("HTTP 500", str(ctx.exception))

    def test_business_envelope_error_becomes_chinese_error(self):
        client = FakeTikHubClient(payload={"code": 400, "message_zh": "参数不合法"})
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            with self.assertRaises(TikHubRequestError) as ctx:
                asyncio.run(hub.query("douyin_juliang", "hot_words", {}))
        self.assertIn("TikHub 接口返回错误", str(ctx.exception))
        self.assertIn("参数不合法", str(ctx.exception))

    def test_persist_false_skips_snapshot(self):
        client = FakeTikHubClient(payload={"code": 200, "data": {"list": [{"id": 1}]}})
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            data = asyncio.run(
                hub.query("douyin_juliang", "hot_words", {}, persist=False)
            )
            self.assertFalse(data["persisted"])
            self.assertIsNone(data["snapshot_id"])
            self.assertEqual(hub.history()["items"], [])

    def test_history_roundtrip_filter_and_snapshot_detail(self):
        payload = {"code": 200, "data": {"list": [{"id": "a"}, {"id": "b"}]}}
        client = FakeTikHubClient(payload=payload)
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            first = asyncio.run(
                hub.query("xingtu", "search_creator", {"keyword": "甲"}, persist=True)
            )
            client.payload = {"code": 200, "data": {"list": [{"id": "c"}]}}
            second = asyncio.run(
                hub.query("douyin_juliang", "hot_words", {}, persist=True)
            )

            history_all = hub.history()["items"]
            self.assertEqual([row["id"] for row in history_all], [second["snapshot_id"], first["snapshot_id"]])

            history_xingtu = hub.history(platform="xingtu")["items"]
            self.assertEqual([row["id"] for row in history_xingtu], [first["snapshot_id"]])

            detail = hub.snapshot(first["snapshot_id"])
            self.assertEqual(detail["platform"], "xingtu")
            self.assertEqual(detail["action"], "search_creator")
            self.assertEqual(detail["params"], {"keyword": "甲"})
            self.assertEqual(detail["item_count"], 2)
            self.assertEqual(detail["payload"], payload)

    def test_snapshot_not_found_is_chinese_404(self):
        with _tmp_dir() as tmp:
            hub = _hub(tmp, None)
            with self.assertRaises(SnapshotNotFoundError) as ctx:
                hub.snapshot(999999)
        self.assertIn("快照不存在", str(ctx.exception))
        self.assertEqual(ctx.exception.status_code, 404)

    def test_history_unknown_platform_is_chinese_error(self):
        with _tmp_dir() as tmp:
            hub = _hub(tmp, None)
            with self.assertRaises(UnknownPlatformError) as ctx:
                hub.history(platform="nope")
        self.assertIn("未知平台", str(ctx.exception))

    def test_errors_have_chinese_messages_and_http_status(self):
        cases = [
            (TikHubNotConfiguredError(NO_KEY_MESSAGE), 400),
            (UnknownPlatformError("未知平台：x"), 400),
            (SnapshotNotFoundError("快照不存在：1"), 404),
            (TikHubRequestError("TikHub 请求失败：x"), 502),
        ]
        for exc, status in cases:
            self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in str(exc)))
            self.assertEqual(exc.status_code, status)
            self.assertIsInstance(exc, OfficialDataError)


# ---------------------------------------------------------------------------
# HTTP 契约（TestClient + 注入 hub，无真实网络）
# ---------------------------------------------------------------------------


class RouterTests(unittest.TestCase):
    def _client(self, hub):
        from fastapi_app.api.v1.official_data_center import router as router_mod

        host = FastAPI()
        host.include_router(router_mod.router, prefix="/api/v1")
        return host, router_mod

    def test_health_and_catalog_routes(self):
        with _tmp_dir() as tmp:
            hub = _hub(tmp, None)
            host, router_mod = self._client(hub)
            with patch.object(router_mod, "get_hub", lambda: hub):
                with TestClient(host) as client:
                    health = client.get("/api/v1/official-data/health")
                    self.assertEqual(health.status_code, 200)
                    body = health.json()
                    self.assertTrue(body["success"])
                    self.assertFalse(body["data"]["configured"])
                    self.assertEqual(body["data"]["platforms"], EXPECTED_PLATFORMS)

                    catalog = client.get("/api/v1/official-data/catalog")
                    self.assertEqual(catalog.status_code, 200)
                    data = catalog.json()["data"]
                    self.assertEqual([p["key"] for p in data["platforms"]], EXPECTED_PLATFORMS)
                    self.assertIn("required_params", data["platforms"][0]["actions"][0])

    def test_query_without_key_is_400_chinese_not_500(self):
        with _tmp_dir() as tmp:
            hub = _hub(tmp, None)
            host, router_mod = self._client(hub)
            with patch.object(router_mod, "get_hub", lambda: hub):
                with TestClient(host) as client:
                    response = client.post(
                        "/api/v1/official-data/query",
                        json={"platform": "douyin_juliang", "action": "hot_words", "params": {}},
                    )
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertIn("TikHub API Key 未配置", body["error"])
        self.assertNotIn("Traceback", json.dumps(body))

    def test_unknown_action_is_400_chinese(self):
        with _tmp_dir() as tmp:
            hub = _hub(tmp, None)
            host, router_mod = self._client(hub)
            with patch.object(router_mod, "get_hub", lambda: hub):
                with TestClient(host) as client:
                    response = client.post(
                        "/api/v1/official-data/query",
                        json={"platform": "xingtu", "action": "nope", "params": {}},
                    )
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertIn("未知动作", body["error"])
        self.assertIn("search_creator", body["error"])

    def test_query_history_and_snapshot_routes_roundtrip(self):
        payload = {"code": 200, "data": {"authors": [{"nickname": "甲"}, {"nickname": "乙"}]}}
        client = FakeTikHubClient(payload=payload)
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            host, router_mod = self._client(hub)
            with patch.object(router_mod, "get_hub", lambda: hub):
                with TestClient(host) as client:
                    response = client.post(
                        "/api/v1/official-data/query",
                        json={
                            "platform": "xingtu",
                            "action": "search_creator",
                            "params": {"keyword": "美食"},
                        },
                    )
                    self.assertEqual(response.status_code, 200)
                    data = response.json()["data"]
                    self.assertEqual(data["count"], 2)
                    self.assertTrue(data["persisted"])
                    snapshot_id = data["snapshot_id"]

                    history = client.get("/api/v1/official-data/history?platform=xingtu&limit=10")
                    self.assertEqual(history.status_code, 200)
                    items = history.json()["data"]["items"]
                    self.assertEqual(len(items), 1)
                    self.assertEqual(items[0]["id"], snapshot_id)
                    self.assertEqual(items[0]["item_count"], 2)

                    detail = client.get(f"/api/v1/official-data/history/{snapshot_id}")
                    self.assertEqual(detail.status_code, 200)
                    detail_data = detail.json()["data"]
                    self.assertEqual(detail_data["payload"], payload)
                    self.assertEqual(detail_data["params"], {"keyword": "美食"})

                    missing = client.get("/api/v1/official-data/history/999999")
                    self.assertEqual(missing.status_code, 404)
                    self.assertIn("快照不存在", missing.json()["error"])

    def test_upstream_failure_is_502_chinese(self):
        client = FakeTikHubClient(error=RuntimeError("connect timeout fixture"))
        with _tmp_dir() as tmp:
            hub = _hub(tmp, client)
            host, router_mod = self._client(hub)
            with patch.object(router_mod, "get_hub", lambda: hub):
                with TestClient(host) as client:
                    response = client.post(
                        "/api/v1/official-data/query",
                        json={"platform": "douyin_juliang", "action": "hot_topic", "params": {}},
                    )
        self.assertEqual(response.status_code, 502)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertIn("TikHub 请求失败", body["error"])

    def test_router_registered_in_v1_api(self):
        from fastapi_app.api.v1.router import api_router

        paths = {getattr(route, "path", "") for route in api_router.routes}
        # api_router 由 main.py 统一挂到 /api/v1 前缀下，路由自身路径不带前缀
        expected = {
            "/official-data/health",
            "/official-data/catalog",
            "/official-data/query",
            "/official-data/history",
            "/official-data/history/{snapshot_id}",
        }
        missing = expected - paths
        self.assertEqual(missing, set())


# ---------------------------------------------------------------------------
# tool_catalog 注册
# ---------------------------------------------------------------------------

TOOL_NAMES = ["weibo_collect", "wechat_mp_collect", "official_data_query", "official_data_history"]


class ToolCatalogTests(unittest.TestCase):
    def _catalog(self):
        from fastapi_app.services import tool_catalog

        return tool_catalog

    def test_tools_registered_with_valid_json_schema(self):
        catalog = self._catalog()
        for name in TOOL_NAMES:
            spec = catalog.get(name)
            self.assertIsNotNone(spec, f"missing tool: {name}")
            schema = spec.parameters
            self.assertEqual(schema.get("type"), "object", name)
            properties = schema.get("properties")
            self.assertIsInstance(properties, dict, name)
            self.assertTrue(properties, name)
            for required in schema.get("required", []):
                self.assertIn(required, properties, f"{name}: required {required} 不在 properties")
            # 必须能被 JSON 序列化成 MCP inputSchema
            json.dumps(schema, ensure_ascii=False)
            self.assertTrue(spec.description, name)
            self.assertIn(spec.category, {"data", "official_data"})

    def test_weibo_collect_calls_collector_with_platform_filter(self):
        catalog = self._catalog()
        recorded = {}

        async def fake_collect_all_accounts(**kwargs):
            recorded.update(kwargs)
            return {"success": True, "data": {"total": 0}}

        fake_collector = types.SimpleNamespace(collect_all_accounts=fake_collect_all_accounts)
        fake_module = types.SimpleNamespace(collector=fake_collector)
        with patch.dict(sys.modules, {"myUtils.video_collector": fake_module}):
            result = asyncio.run(catalog.invoke("weibo_collect", account_ids=["acc-1"]))
        self.assertTrue(result["success"])
        self.assertEqual(recorded["platform_filter"], "weibo")
        self.assertEqual(recorded["account_ids"], ["acc-1"])

    def test_wechat_mp_collect_calls_collector(self):
        catalog = self._catalog()
        recorded = {}

        async def fake_collect_wechat_mp_articles(username, max_articles=20):
            recorded["username"] = username
            recorded["max_articles"] = max_articles
            return {"success": True, "count": 0, "errors": []}

        fake_collector = types.SimpleNamespace(
            collect_wechat_mp_articles=fake_collect_wechat_mp_articles
        )
        fake_module = types.SimpleNamespace(collector=fake_collector)
        with patch.dict(sys.modules, {"myUtils.video_collector": fake_module}):
            result = asyncio.run(
                catalog.invoke("wechat_mp_collect", username="gh_fixture", max_articles=3)
            )
        self.assertTrue(result["success"])
        self.assertEqual(recorded, {"username": "gh_fixture", "max_articles": 3})

    def test_wechat_mp_collect_rejects_empty_username(self):
        catalog = self._catalog()
        result = asyncio.run(catalog.invoke("wechat_mp_collect", username="  "))
        self.assertFalse(result["success"])
        self.assertIn("username", result["error"])

    def test_official_data_query_without_key_returns_chinese_error(self):
        catalog = self._catalog()
        with patch.object(hub_mod, "_default_client_factory", return_value=None):
            result = asyncio.run(
                catalog.invoke(
                    "official_data_query", platform="douyin_juliang", action="hot_words"
                )
            )
        self.assertFalse(result["success"])
        self.assertIn("TikHub API Key 未配置", result["error"])

    def test_official_data_query_handler_returns_service_payload(self):
        catalog = self._catalog()

        class FakeHub:
            async def query(self, platform, action, params=None, persist=True):
                return {"platform": platform, "action": action, "count": 0, "persisted": persist}

        with patch.object(hub_mod, "OfficialDataHub", FakeHub):
            result = asyncio.run(
                catalog.invoke(
                    "official_data_query",
                    platform="douyin_juliang",
                    action="hot_words",
                    params={},
                    persist=False,
                )
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["platform"], "douyin_juliang")
        self.assertFalse(result["data"]["persisted"])

    def test_official_data_history_handler_returns_items(self):
        catalog = self._catalog()

        class FakeHub:
            def history(self, platform=None, limit=50):
                return {"items": [{"id": 1, "platform": platform or "all", "limit": limit}]}

        with patch.object(hub_mod, "OfficialDataHub", FakeHub):
            result = asyncio.run(
                catalog.invoke("official_data_history", platform="xingtu", limit=10)
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["items"][0]["platform"], "xingtu")
        self.assertEqual(result["data"]["items"][0]["limit"], 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)