"""安装后验证 login_headed 的决策逻辑（容器内跑）。"""
import sys

sys.path.insert(0, "/app/prism_backend")

from fastapi_app.services.login_headed import (  # noqa: E402
    resolve_login_headless,
    shared_display_available,
)

print("shared_display_available():", shared_display_available())
print()
print("有共享屏时应强制有头（headless=False）:")
for p in ("douyin", "xiaohongshu", "channels", "weibo"):
    got = resolve_login_headless(platform=p, env_headless=True)
    expect = False
    mark = "✅" if got == expect else "❌"
    print(f"  {p}: headless={got} {mark}")

print()
print("显式 headless=False 时应保持 False:")
print("  ", resolve_login_headless(platform="douyin", env_headless=False))