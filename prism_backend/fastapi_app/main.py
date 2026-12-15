"""
FastAPI 主应用入口
"""
import os
import asyncio
# Force Playwright to use global browsers BEFORE any imports
# os.environ['PLAYWRIGHT_BROWSERS_PATH'] = '0'

from fastapi import FastAPI, Depends, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from datetime import datetime
from pathlib import Path
import sys
import shutil

# Windows: Ensure ProactorEventLoopPolicy for asyncio subprocess support.
# (Playwright needs subprocess to launch browser processes.)
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

# 添加父目录到路径以导入现有模块
sys.path.insert(0, str(Path(__file__).parent.parent))

from .core import settings, logger, setup_logging, AppException
from .schemas.common import ErrorResponse, HealthResponse
from .api.v1.router import api_router
# Removed: old login router - now using V2 auth router in api.v1.auth
# from .api.login import router as login_router


# 初始化日志
setup_logging()

# 创建FastAPI应用
app = FastAPI(
    title=settings.PROJECT_NAME,
    description=settings.DESCRIPTION,
    version=settings.VERSION,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json"
)

@app.middleware("http")
async def _normalize_duplicated_api_prefix(request: Request, call_next):
    # Next.js rewrites may accidentally turn `/api/v1/...` into `/api/v1/v1/...`.
    path = request.scope.get("path") or ""
    if path.startswith("/api/v1/v1/"):
        request.scope["path"] = path.replace("/api/v1/v1/", "/api/v1/", 1)
    return await call_next(request)


# 配置CORS - 允许所有来源（开发环境）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 允许所有来源，避免 CORS 问题
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


# 配置静态文件服务（用于访问上传的封面图片等）
from fastapi.staticfiles import StaticFiles

# 确保上传目录存在
upload_dir = Path(settings.UPLOAD_DIR)
upload_dir.mkdir(parents=True, exist_ok=True)

# 挂载静态文件目录
app.mount("/uploads", StaticFiles(directory=str(upload_dir)), name="uploads")

# Optional: mount Douyin_TikTok_API under a prefix.
if settings.DOUYIN_TIKTOK_API_ENABLED:
    try:
        douyin_root = Path(settings.BASE_DIR) / "douyin_tiktok_api"
        if douyin_root.exists():
            from douyin_tiktok_api.app.main import app as douyin_tiktok_app  # type: ignore

            from douyin_tiktok_api.routing import VersionGateway

            app.mount(settings.DOUYIN_TIKTOK_API_PREFIX, VersionGateway(douyin_tiktok_app))
            logger.info(f"[Douyin_TikTok_API] Mounted at {settings.DOUYIN_TIKTOK_API_PREFIX}")
        else:
            logger.warning(f"[Douyin_TikTok_API] Repo not found at {douyin_root}")
    except ImportError as exc:
        logger.warning(f"[Douyin_TikTok_API] Import failed: {exc}. Check dependencies (PyWebIO, etc.)")
    except Exception as exc:
        logger.warning(f"[Douyin_TikTok_API] Mount failed: {exc}")



# 全局异常处理
@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException):
    """处理自定义应用异常"""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error": exc.message,
            "detail": str(exc)
        }
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """处理请求验证异常"""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "success": False,
            "error": "请求参数验证失败",
            "detail": exc.errors()
        }
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """处理未捕获的异常"""
    logger.error("未处理的异常: {}", str(exc), exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "error": "服务器内部错误",
            "detail": str(exc) if settings.DEBUG else "请联系管理员"
        }
    )


# 启动和关闭事件
@app.on_event("startup")
async def startup_event():
    """应用启动事件"""
    logger.info(f" {settings.PROJECT_NAME} v{settings.VERSION} loading...")
    logger.info(f" API: http://{settings.HOST}:{settings.PORT}/api/docs")
    logger.info(f" 数据库: {settings.DATABASE_PATH}")

    os.environ.setdefault("PRISM_DATA_DIR", str(settings.DATA_DIR))

    def _migrate_dir(label: str, old_path: Path, new_path: Path) -> None:
        try:
            if old_path.resolve() == new_path.resolve():
                new_path.mkdir(parents=True, exist_ok=True)
                return
        except Exception:
            pass

        if not old_path.exists():
            # If data was previously moved to LOCALAPPDATA, move it back when using project data dir.
            alt_root = os.getenv("LOCALAPPDATA")
            if alt_root:
                alt_path = Path(alt_root) / "Prism" / "data" / old_path.name
                if alt_path.exists() and not new_path.exists():
                    new_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(alt_path), str(new_path))
                    logger.info(f"[Data] Restored {label}: {alt_path} -> {new_path}")
                    return
            new_path.mkdir(parents=True, exist_ok=True)
            return

        new_path.parent.mkdir(parents=True, exist_ok=True)
        if not new_path.exists():
            shutil.move(str(old_path), str(new_path))
            logger.info(f"[Data] Moved {label}: {old_path} -> {new_path}")
            return

        # Both exist: move contents if destination is empty.
        try:
            if any(new_path.iterdir()):
                logger.warning(f"[Data] {label} exists in both locations, keeping new: {new_path}")
                return
        except Exception:
            logger.warning(f"[Data] {label} exists in both locations, keeping new: {new_path}")
            return

        moved = 0
        for item in old_path.iterdir():
            shutil.move(str(item), str(new_path / item.name))
            moved += 1
        try:
            old_path.rmdir()
        except Exception:
            pass
        logger.info(f"[Data] Moved {moved} items for {label} -> {new_path}")

    try:
        if settings.WORKSPACE_ID != "default":
            # 非默认工作区的 DATA_DIR 就是工作区自己的目录：此时绝不能跑目录搬迁，
            # 否则会把仓库里的真实 cookiesFile / browser_profiles 搬进工作区并随删除一起丢。
            logger.info(f"[Workspace] 跳过历史目录搬迁（当前工作区 {settings.WORKSPACE_ID}）")
        else:
            _migrate_dir("cookiesFile", Path(settings.BASE_DIR) / "cookiesFile", Path(settings.COOKIE_FILES_DIR))
            _migrate_dir("fingerprints", Path(settings.BASE_DIR) / "fingerprints", Path(settings.FINGERPRINTS_DIR))
            _migrate_dir("browser_profiles", Path(settings.BASE_DIR) / "browser_profiles", Path(settings.BROWSER_PROFILES_DIR))
    except Exception as e:
        logger.warning(f"[Data] Migration failed (continuing): {e}")

    # Ensure video directory exists in packaged/runtime environments
    try:
        Path(settings.VIDEO_FILES_DIR).mkdir(parents=True, exist_ok=True)
    except Exception as e:
        logger.warning(f"[Data] Failed to ensure videoFile dir: {e}")

    # Ensure directories exist even if data was cleaned.
    for dir_path in (
        Path(settings.COOKIE_FILES_DIR),
        Path(settings.FINGERPRINTS_DIR),
        Path(settings.BROWSER_PROFILES_DIR),
        Path(settings.VIDEO_FILES_DIR),
    ):
        try:
            dir_path.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.warning(f"[Data] Failed to ensure dir {dir_path}: {e}")


    # Ensure local SQLite schema is initialized (fresh install / older DB compatibility)
    try:
        from fastapi_app.services import workspaces as _workspaces

        if settings.WORKSPACE_ID != _workspaces.DEFAULT_ID:
            _root = _workspaces.ensure_workspace_dirs(settings.WORKSPACE_ID)
            logger.info(f"[Workspace] 工作区 {settings.WORKSPACE_ID} 数据根: {_root}")
        else:
            logger.info("[Workspace] 使用默认工作区（历史布局）")
    except Exception as e:
        logger.warning(f"[Workspace] 工作区目录准备失败（继续）: {e}")

    try:
        from fastapi_app.db.schema import ensure_main_db_schema
        from fastapi_app.db.session import main_db_pool

        with main_db_pool.get_connection() as conn:
            ensure_main_db_schema(conn)
        logger.info("[DB] Schema check completed")
    except Exception as e:
        logger.warning(f"[DB] Schema check failed (continuing): {e}")

    # If MySQL is enabled, ensure minimal tables exist (migration should still be run for data copy).
    try:
        from fastapi_app.db.runtime import mysql_enabled
        if mysql_enabled():
            from fastapi_app.db.sa_models import metadata
            from fastapi_app.db.sqlalchemy_engine import get_engine
            metadata.create_all(get_engine())
            logger.info("[DB] MySQL enabled; ensured SQLAlchemy tables exist")
    except Exception as e:
        logger.warning(f"[DB] MySQL table ensure failed (continuing): {e}")

    # Initialize task queue manager (SQLite-backed)
    try:
        from myUtils.task_queue_manager import get_task_manager

        task_db_path = Path(settings.DATA_DIR) / "db" / "task_queue.db"  # 跟随当前工作区
        app.state.task_manager = get_task_manager(
            db_path=task_db_path,
            max_workers=settings.TASK_QUEUE_MAX_WORKERS,
        )
        logger.info(
            f"[TaskQueue] Initialized: db={task_db_path} workers={settings.TASK_QUEUE_MAX_WORKERS}"
        )
    except Exception as e:
        logger.warning(f"[TaskQueue] Init failed (tasks API disabled): {e}")

    # Ensure manual_tasks table exists (SQLite task_queue.db)
    try:
        try:
            from db.create_manual_tasks_table import create_manual_tasks_table
        except Exception:
            import importlib.util
            module_path = Path(settings.BASE_DIR) / "db" / "create_manual_tasks_table.py"
            spec = importlib.util.spec_from_file_location("create_manual_tasks_table", module_path)
            if not spec or not spec.loader:
                raise
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            create_manual_tasks_table = module.create_manual_tasks_table
        create_manual_tasks_table()
        logger.info("[TaskQueue] manual_tasks table ensured")
    except Exception as e:
        logger.warning(f"[TaskQueue] manual_tasks table init failed: {e}")

    # 初始化批量发布服务（不再需要 TaskQueueManager）
    try:
        from myUtils.batch_publish_service import get_batch_publish_service
        # 初始化服务（不再依赖任务队列）
        get_batch_publish_service()
        logger.info("Celery/Redis 发布队列已加载")
    except Exception as e:
        logger.warning(f"批量发布服务初始化失败: {e}")

    # AI 服务配置统一走 `/api/v1/ai` 的 model-configs（ai_model_configs 表）按需加载，
    # 不再在启动时初始化独立的 AIClient / ModelManager（旧的 ai_service/config.json 已废弃）。


    from fastapi_app.services.qr_distribution import get_qr_distribution_service
    await get_qr_distribution_service().start()

    # Initialize OpenClaw/Hermes agent
    try:
        from fastapi_app.agent.openclaw_agent import get_openclaw_agent
        agent = await get_openclaw_agent()
        app.state.openclaw_agent = agent
        logger.info("OpenClaw/Hermes agent initialized")
    except Exception as e:
        logger.warning(f"OpenClaw/Hermes agent init failed (optional): {e}")

    # Hermes UI can be managed centrally by PM2 in desktop mode.
    if os.getenv("PRISM_PM2_MANAGES_HERMES_UI", "0") != "1":
        try:
            from fastapi_app.agent.hermes_agent import start_hermes_dashboard

            runtime = await start_hermes_dashboard()
            logger.info(
                f"Hermes dashboard ready: {runtime.get('dashboard_url')} "
                f"backend={runtime.get('dashboard_backend')}"
            )
        except Exception as e:
            logger.warning(f"Hermes dashboard autostart failed (continuing): {e}")

    # Account cleanup is a separate, explicit operation; never run it at startup.

    try:
        from fastapi_app.agent.hermes_update import start_hermes_update_scheduler
        await start_hermes_update_scheduler()
        logger.info("Hermes upstream update scheduler started")
    except Exception as e:
        logger.warning(f"Hermes update scheduler startup failed: {e}")

    # A waiting publishing worker must not depend on the account page polling.
    from fastapi_app.services.feishu_project import start_verification_notification_relay
    start_verification_notification_relay()
    from fastapi_app.services.sentiment_jobs import watch_topics
    app.state.sentiment_watch_task = asyncio.create_task(watch_topics())



@app.on_event("shutdown")
async def shutdown_event():
    """应用关闭事件"""
    logger.info("应用正在关闭...")
    watch = getattr(app.state, "sentiment_watch_task", None)
    if watch is not None:
        watch.cancel()
        await asyncio.gather(watch, return_exceptions=True)
    from fastapi_app.services.feishu_project import stop_verification_notification_relay
    await stop_verification_notification_relay()
    from fastapi_app.services.qr_distribution import get_qr_distribution_service
    await get_qr_distribution_service().close()

    try:
        from fastapi_app.agent.hermes_update import stop_hermes_update_scheduler
        await stop_hermes_update_scheduler()
    except Exception as e:
        logger.warning(f"Hermes update scheduler shutdown failed: {e}")

    # Cleanup OpenClaw/Hermes agent
    try:
        agent = getattr(app.state, "openclaw_agent", None)
        if agent:
            await agent.cleanup()
            logger.info("OpenClaw/Hermes agent cleaned up")
    except Exception as e:
        logger.warning(f"OpenClaw/Hermes agent cleanup failed: {e}")

    try:
        from fastapi_app.agent.hermes_agent import stop_hermes_dashboard

        await stop_hermes_dashboard()
        logger.info("Hermes dashboard stopped")
    except Exception as e:
        logger.warning(f"Hermes dashboard shutdown failed: {e}")


    # 关闭数据库连接池
    from .db.session import main_db_pool, cookie_db_pool, ai_logs_db_pool
    main_db_pool.close_all()
    cookie_db_pool.close_all()
    ai_logs_db_pool.close_all()
    logger.info("应用已关闭")


# 根路由
@app.get("/", tags=["Root"])
async def root():
    """根路由"""
    return {
        "message": f"欢迎使用 {settings.PROJECT_NAME}",
        "version": settings.VERSION,
        "docs": "/api/docs"
    }


# 健康检查
@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check():
    """健康检查接口"""
    return HealthResponse(
        status="healthy",
        version=settings.VERSION,
        timestamp=datetime.now().isoformat()
    )


# 注册API路由（唯一入口）
app.include_router(api_router, prefix=settings.API_V1_PREFIX)

# 注册官媒 Chrome 采集插件兼容入口（/openapi/brand/official-media/health & /ingest）
from .api.v1.official_data_center.router import openapi_compat_router as official_media_compat_router
app.include_router(official_media_compat_router)

# 注册文件服务路由（用于素材预览）
from .api.file_service import router as file_service_router
app.include_router(file_service_router, tags=["文件服务"])

# 注册登录SSE路由（已迁移到V2 auth router）
# Removed: old login router - now in /api/v1/auth
# app.include_router(login_router, prefix="/api", tags=["登录绑定"])


# 开发模式运行
if __name__ == "__main__":
    # Fix: Apply Playwright Windows Event Loop Policy for direct run
    try:
        from myUtils.automation_windows_fix import setup_windows_playwright_policy
        setup_windows_playwright_policy()
    except ImportError:
        pass

    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level=settings.LOG_LEVEL.lower()
    )
