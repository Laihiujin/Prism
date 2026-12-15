"""实测 camoufox 引擎：两个临时 profile 同时启动、指纹不同、重启后不变。

只打开 about:blank，不访问任何平台，不碰真实账号；临时目录跑完即删。
运行：PYTHONPATH=prism_backend prismenv/bin/python scripts/dev/verify_camoufox_identity.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "prism_backend"))

PROBE = """async () => {
  const c = document.createElement('canvas'); c.width = 200; c.height = 50;
  const x = c.getContext('2d'); x.font = '16px sans-serif'; x.fillText('prism-fp', 4, 30);
  const bytes = new TextEncoder().encode(c.toDataURL());
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  const canvas = Array.from(new Uint8Array(digest)).slice(0, 8).map(b => b.toString(16).padStart(2, '0')).join('');
  const gl = document.createElement('canvas').getContext('webgl');
  const ext = gl && gl.getExtension('WEBGL_debug_renderer_info');
  return {
    ua: navigator.userAgent,
    platform: navigator.platform,
    cores: navigator.hardwareConcurrency,
    screen: `${screen.width}x${screen.height}`,
    lang: navigator.language,
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
    webgl: ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : null,
    canvas,
  };
}"""


async def probe(profile):
    from fastapi_app.services import camoufox_runtime

    pw, context = await camoufox_runtime.launch(profile, headless=True)
    try:
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto("about:blank")
        return await page.evaluate(PROBE)
    finally:
        await context.close()
        await pw.stop()


async def main():
    profiles = [
        {"id": f"verify-{i}", "os": "macOS", "locale": "zh-CN", "timezone": "Asia/Shanghai"} for i in (1, 2)
    ]
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["PERSONA_DATA_DIR"] = tmp
        first = await asyncio.gather(*(probe(p) for p in profiles))  # 两个同时启动
        again = await probe(profiles[0])                              # 第一个重启一次

    for name, fp in (("A", first[0]), ("B", first[1]), ("A 重启", again)):
        print(f"\n[{name}]")
        for key, value in fp.items():
            print(f"  {key:9} {value}")

    differs = [k for k in first[0] if first[0][k] != first[1][k]]
    changed = [k for k in first[0] if first[0][k] != again[k]]
    print("\nA 和 B 不同的项:", differs or "无")
    print("A 重启后变化的项:", changed or "无")
    ok = bool(differs) and not changed
    print("结果:", "通过" if ok else "不通过")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
