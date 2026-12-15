import ast
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch
from typing import Any, Dict, List, Optional

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from fastapi_app.api.v1.analytics.douyin_account_session import load_douyin_account_session, normalize_douyin_storage_state


def fixture(user="one", value="fixture-session"):
    return {"cookies": [{"name": "sessionid", "value": value, "domain": ".douyin.com", "path": "/", "expires": -1}],
            "origins": [], "user_info": {"user_id": user, "sec_uid": "MS4fixture"}}


class Manager:
    def __init__(self, root): self.root = Path(root); self.reads = []
    def _build_cookie_filename(self, platform, uid): return f"{platform}_{uid}.json"
    def _resolve_cookie_path(self, value): return self.root / value
    def _read_cookie_file(self, value):
        self.reads.append(Path(value).name)
        return json.loads(Path(value).read_text())
    def write(self, name, payload): (self.root/name).write_text(json.dumps(payload))


class AccountSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.manager = Manager(self.tmp.name)
        self.account = {"platform": "douyin", "account_id": "account-one", "user_id": "one", "cookie_file": "own.json"}

    def test_auto_load_selected_account_and_keep_state(self):
        self.manager.write("own.json", fixture())
        self.manager.write("other.json", fixture("two", "other-session"))
        data, header, state = load_douyin_account_session(self.manager, self.account)
        self.assertEqual(header, "sessionid=fixture-session")
        self.assertEqual(self.manager.reads, ["own.json"])
        self.assertEqual(set(state), {"cookies", "origins"})
        self.assertEqual(data["user_info"]["sec_uid"], "MS4fixture")

    def test_missing_ref_finds_only_same_account_filename(self):
        self.manager.write("douyin_one.json", fixture())
        self.assertTrue(load_douyin_account_session(self.manager, self.account)[1])
        self.assertEqual(self.manager.reads, ["douyin_one.json"])

    def test_missing_never_falls_back_to_another_account(self):
        self.manager.write("other.json", fixture("two"))
        with self.assertRaisesRegex(ValueError, "Cookie"):
            load_douyin_account_session(self.manager, self.account)
        self.assertEqual(self.manager.reads, [])

    def test_mismatched_identity_rejected(self):
        self.manager.write("own.json", fixture("two"))
        with self.assertRaisesRegex(ValueError, "身份不匹配"):
            load_douyin_account_session(self.manager, self.account)

    def test_expired_session_rejected(self):
        data = fixture(); data["cookies"][0]["expires"] = 1
        self.manager.write("own.json", data)
        with self.assertRaises(ValueError): load_douyin_account_session(self.manager, self.account)

    def test_domain_boundaries_and_browser_metadata(self):
        data = fixture(); data["cookies"].extend([
            {"name":"sessionid","value":"wrong","domain":"notdouyin.com"},
            {"name":"sessionid","value":"wrong","domain":"douyin.com.evil.test"}])
        data["origins"]=[{"origin":"https://www.douyin.com","localStorage":[]},
                         {"origin":"https://other.test","localStorage":[]}]
        state = normalize_douyin_storage_state(data)
        self.assertEqual(len(state["cookies"]),1)
        self.assertEqual(len(state["origins"]),1)
        self.assertNotIn("user_info",state)


class CollectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_account_cookie_and_missing_account_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = Manager(tmp)
            manager.write("one.json", fixture())
            manager.list_flat_accounts = lambda: [
                {"platform":"douyin","account_id":"a","user_id":"one","cookie_file":"one.json"},
                {"platform":"douyin","account_id":"b","user_id":"two","cookie_file":"missing.json"}]
            crawlers=[]; stored=[]
            class Crawler:
                def __init__(self): self.cookie=None; crawlers.append(self)
                async def set_account_cookie(self,cookie): self.cookie=cookie
                async def fetch_user_post_videos(self,**kwargs):
                    self.sec_uid=kwargs["sec_user_id"]
                    cursor=kwargs["max_cursor"]
                    return {"status_code":0,"aweme_list":[{"aweme_id":f"fixture-video-{cursor}","statistics":{"digg_count":7}}],"has_more":int(cursor==0),"max_cursor":20}
            async def set_cookie(crawler,value): await crawler.set_account_cookie(value)
            tree=ast.parse((BACKEND/"fastapi_app/api/v1/analytics/router.py").read_text(encoding="utf8"))
            node=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="_collect_douyin_tiktok_accounts")
            ns={"__package__":"fastapi_app.api.v1.analytics","Optional":Optional,"List":List,"Dict":Dict,"Any":Any,
                "asyncio":asyncio,"os":__import__("os"),
                "_ensure_douyin_api_on_path":lambda:None,"cookie_manager":manager,"_set_douyin_cookie":set_cookie,
                "_extract_sec_uid_from_cookie":lambda d:d.get("user_info",{}).get("sec_uid"),
                "_looks_like_sec_uid":lambda _:False,"_resolve_douyin_sec_uid":AsyncMock(),
                "_to_date_str":lambda _:"2026-11-04",
                "_analytics_concurrency":lambda:1,
                "_save_records_async":AsyncMock(side_effect=lambda platform,records: [stored.append(r) for r in records]),
                "upsert_video_analytics_by_key":lambda *a,**kw:stored.append(kw["data"]),"DB_PATH":"fixture-db"}
            # 账号筛选复用生产实现，避免测试与路由各写一份过滤逻辑
            accounts_fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_platform_accounts")
            exec(compile(ast.Module(body=[accounts_fn],type_ignores=[]),"<accounts>","exec"),ns)
            api_fn=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="_collect_douyin_api_posts")
            exec(compile(ast.Module(body=[api_fn],type_ignores=[]),"<api>","exec"),ns)
            exec(compile(ast.Module(body=[node],type_ignores=[]),"<collector>","exec"),ns)
            module=types.ModuleType("crawlers.douyin.web.web_crawler");module.DouyinWebCrawler=Crawler
            with patch.dict(sys.modules,{"crawlers.douyin.web.web_crawler":module}):
                result=await ns["_collect_douyin_tiktok_accounts"]()
            self.assertEqual((result["success"],result["failed"],result["total"]),(1,1,2))
            self.assertEqual(len(crawlers),1)
            self.assertEqual(crawlers[0].cookie,"sessionid=fixture-session")
            self.assertEqual(stored[0]["account_id"],"a")
            self.assertEqual(stored[0]["like_count"],7)
            self.assertEqual(len(stored),2)  # Top-level pagination must collect the second page.

    async def test_browser_receives_same_account_and_clean_storage(self):
        from fastapi_app.api.v1.analytics import douyin_browser_collector as browser
        class StopHere(Exception): pass
        async def factory(*args,**kwargs):
            self.assertEqual(kwargs["account_id"],"selected-account")
            self.assertEqual(set(kwargs["storage_state"]),{"cookies","origins"})
            self.assertEqual(kwargs["storage_state"]["cookies"][0]["value"],"fixture-session")
            raise StopHere()
        class Provider:
            async def __aenter__(self): return object()
            async def __aexit__(self,*args): pass
        with patch.object(browser,"async_playwright",return_value=Provider()),patch.object(browser,"create_context_with_policy",side_effect=factory):
            with self.assertRaises(StopHere):
                await browser.collect_browser_posts(fixture(),"MS4fixture",account_id="selected-account")
            with self.assertRaises(StopHere):
                await browser.resolve_browser_self_sec_uid(fixture(),"one",account_id="selected-account")


class RealBrowserCookieTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_selected_cookie_is_sent_in_browser(self):
        from utils.automation_provider import async_playwright
        from myUtils.automation_context_factory import _resolve_local_chrome_path
        executable = _resolve_local_chrome_path(True)
        if not executable or not Path(executable).exists(): self.skipTest("local Chromium not installed")
        state=normalize_douyin_storage_state(fixture())
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(executable_path=str(executable),headless=True)
            context=await browser.new_context(storage_state=state)
            seen=[]
            async def route(request):
                seen.append(request.request.headers.get("cookie", ""))
                await request.fulfill(content_type="text/html",body="fixture")
            await context.route("https://www.douyin.com/**",route)
            page=await context.new_page()
            await page.goto("https://www.douyin.com/user/fixture")
            self.assertEqual(seen,["sessionid=fixture-session"])
            await browser.close()


if __name__ == "__main__": unittest.main()
