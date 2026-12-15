"""微博（weibo）账号登录态判定回归测试。

账号页「检测登录状态」经 Automation Worker `/creator/check-login-status`
的 `_check_single_account_login_worker` 打开 weibo.com 后，用
`_platform_login_state_for_url` 判定登录态。微博不在原有平台白名单里时会被
判为 "Unsupported platform: weibo"，账号显示 error。本测试锁定 Lead 的集成
修复：weibo 已登记到 Worker 平台 URL 表，且 passport/signin/login 页面判为
掉线、weibo.com 页面判为在线。
"""
from automation_worker import worker as worker_module


def test_weibo_registered_in_worker_platform_urls():
    assert worker_module._PLATFORM_PROFILE_URL.get("weibo") == "https://weibo.com/"


def test_weibo_login_state_logged_in_on_home_and_profile():
    classify = worker_module._platform_login_state_for_url
    assert classify("weibo", "https://weibo.com/") == "logged_in"
    assert classify("weibo", "https://weibo.com/u/1234567890") == "logged_in"
    assert classify("weibo", "https://weibo.com/ajax/setting/getUserInfo") == "logged_in"


def test_weibo_login_state_expired_on_login_pages():
    classify = worker_module._platform_login_state_for_url
    assert classify("weibo", "https://weibo.com/login.php") == "session_expired"
    assert classify("weibo", "https://passport.weibo.com/sso/signin?entry=miniblog") == "session_expired"
    assert classify("weibo", "https://weibo.com/signup/signup.php") == "session_expired"


def test_weibo_login_state_error_on_unknown_page():
    assert worker_module._platform_login_state_for_url("weibo", "about:blank") == "error"