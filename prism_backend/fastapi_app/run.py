"""
FastAPI Application Startup Script
"""

import sys
import os
import asyncio
from pathlib import Path

# CRITICAL: Ensure Windows ProactorEventLoop for asyncio subprocess support (Playwright needs this)
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    print("[WINDOWS] Set ProactorEventLoopPolicy for Playwright subprocess support")

# IMPORTANT:
# Do NOT force `PLAYWRIGHT_BROWSERS_PATH=0` here.
# Setting it to `0` makes Playwright look for browsers under Python package `.local-browsers`,
# which breaks if those browsers haven't been downloaded.
# Prefer Playwright's default cache location unless the user explicitly sets it.

# Set UTF-8 encoding for Windows console
if sys.platform == "win32":
    import codecs

    sys.stdout = codecs.getwriter("utf-8")(sys.stdout.buffer, "strict")
    sys.stderr = codecs.getwriter("utf-8")(sys.stderr.buffer, "strict")

# Add project root to Python path
project_root = Path(__file__).parent.parent

# Remove fastapi_app from sys.path if it was auto-added (it causes import conflicts)
fastapi_app_path = str(Path(__file__).parent)
if fastapi_app_path in sys.path:
    sys.path.remove(fastapi_app_path)

# Add project root (prism_backend) to sys.path FIRST
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from utils.runtime_temp import ensure_project_temp
ensure_project_temp(project_root.parent)

if __name__ == "__main__":
    print(f"[DEBUG] Python executable: {sys.executable}")
    print(f"[DEBUG] Current working directory: {os.getcwd()}")
    print(f"[DEBUG] Project root: {project_root}")
    print("[DEBUG] sys.path:")
    for p in sys.path[:5]:
        print(f"  - {p}")
    sys.stdout.flush()

    import uvicorn
    from fastapi_app.core.config import settings
    from utils.automation_bootstrap import ensure_playwright_chromium_installed

    print(f"[START] {settings.PROJECT_NAME} v{settings.VERSION}")
    print(f"[SERVER] http://{settings.HOST}:{settings.PORT}")
    print(f"[API DOCS] http://localhost:{settings.PORT}/api/docs")
    print(f"[REDOC] http://localhost:{settings.PORT}/api/redoc")
    print(f"[OPENAPI] http://localhost:{settings.PORT}/api/openapi.json")

    auto_install = os.getenv("PLAYWRIGHT_AUTO_INSTALL", "1").strip().lower() not in {"0", "false", "no", "off"}
    result = ensure_playwright_chromium_installed(auto_install=auto_install)
    print(f"[PLAYWRIGHT] PLAYWRIGHT_BROWSERS_PATH={result.browsers_path}")
    if not result.installed:
        print(f"[PLAYWRIGHT] Chromium not ready: {result.error}")

    # PM2 is the sole source watcher in the development stack. Do not nest
    # uvicorn's reload process under it (duplicate reloads lose browser sessions).
    auto_reload = settings.DEBUG and os.getenv("PRISM_RELOAD_MODE") != "pm2"
    reload_dirs = [
        str(project_root / name)
        for name in ("fastapi_app", "automation", "ai_service")
    ] if auto_reload else None

    uvicorn.run(
        "fastapi_app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=auto_reload,
        reload_dirs=reload_dirs,
        log_level=settings.LOG_LEVEL.lower(),
        loop="asyncio",
    )
