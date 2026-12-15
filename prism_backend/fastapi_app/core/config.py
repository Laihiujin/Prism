"""
配置管理模块
使用 pydantic-settings 管理环境变量和配置
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
import json
import os
from typing import Dict, List
from pathlib import Path
from fastapi_app.core.runtime import get_backend_host, get_backend_port
from fastapi_app.core.persona_runtime import read_persona_runtime

_persona_runtime = read_persona_runtime()


def _is_dev_repo(base_dir: Path) -> bool:
    env = (os.getenv("PRISM_ENV") or os.getenv("NODE_ENV") or "").strip().lower()
    if env in ("dev", "development", "local"):
        return True
    try:
        return (base_dir.parent / ".git").exists()
    except Exception:
        return False


def _has_data_payload(root: Path) -> bool:
    try:
        for name in ("cookiesFile", "fingerprints", "browser_profiles", "db"):
            if (root / name).exists():
                return True
    except Exception:
        return False
    return False


def _workspace_registry_path(base_dir: Path) -> Path:
    configured = os.getenv("PRISM_RUNTIME_DATA_DIR", "").strip()
    root = Path(configured) if configured else base_dir.parent / "runtime-data"
    return root / "workspaces.json"


def _resolve_workspace(base_dir: Path) -> tuple[str, str]:
    """解析进程启动时生效的工作区 (id, 数据根目录)。

    - 顺序：环境变量 `PRISM_WORKSPACE`（仅用于临时覆盖）→ 注册表 `active` → `default`
    - `default` 表示历史布局：数据根就是 `_resolve_default_data_dir()` 的结果，
      由调用方另行解析（此函数只返回空数据根）。
    """
    ws_id = (os.getenv("PRISM_WORKSPACE") or "").strip()
    if not ws_id:
        try:
            payload = json.loads(_workspace_registry_path(base_dir).read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                ws_id = str(payload.get("active") or "").strip()
        except (OSError, ValueError):
            ws_id = ""
    ws_id = ws_id or "default"
    if ws_id == "default":
        return "default", ""
    configured = os.getenv("PRISM_RUNTIME_DATA_DIR", "").strip()
    root = Path(configured) if configured else base_dir.parent / "runtime-data"
    return ws_id, str(root / "workspaces" / ws_id)


def _resolve_default_data_dir(base_dir: Path) -> Path:
    env_dir = os.getenv("PRISM_DATA_DIR")
    if env_dir:
        return Path(env_dir)

    if _is_dev_repo(base_dir):
        return base_dir

    candidates = []
    appdata = os.getenv("APPDATA")
    localappdata = os.getenv("LOCALAPPDATA")
    if appdata:
        candidates.append(Path(appdata) / "Prism" / "data")
    if localappdata and localappdata != appdata:
        candidates.append(Path(localappdata) / "Prism" / "data")

    for candidate in candidates:
        if _has_data_payload(candidate):
            return candidate

    for candidate in candidates:
        if candidate.exists():
            return candidate

    return base_dir


class Settings(BaseSettings):
    """应用配置类"""

    # 项目信息
    PROJECT_NAME: str = "Prism"
    VERSION: str = "2.0.0"
    DESCRIPTION: str = "矩阵平台自动化发布系统"
    API_V1_PREFIX: str = "/api/v1"

    # 时区配置
    TIMEZONE: str = "Asia/Shanghai"  # 北京时间 UTC+8
    USE_BEIJING_TIME: bool = True  # 全局使用北京时间

    # 服务器配置
    HOST: str = get_backend_host()
    PORT: int = get_backend_port()
    DEBUG: bool = False

    # CORS配置
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",  # Vite开发服务器
    ]

    # 路径配置
    BASE_DIR: Path = Path(__file__).parent.parent.parent

    # 工作区（多环境隔离）：default = 历史布局，其它 = runtime-data/workspaces/<id>/data
    WORKSPACE_ID: str = _resolve_workspace(BASE_DIR)[0]

    # 数据库路径
    DATA_DIR: str = _resolve_workspace(BASE_DIR)[1] or str(_resolve_default_data_dir(BASE_DIR))

    DATABASE_PATH: str = str(Path(DATA_DIR) / "db" / "database.db")
    COOKIE_DB_PATH: str = str(Path(DATA_DIR) / "db" / "cookie_store.db")
    AI_LOGS_DB_PATH: str = str(Path(DATA_DIR) / "db" / "ai_logs.db")

    # Database URL (optional): enable MySQL by setting e.g. mysql+pymysql://user:pass@localhost:3306/prism?charset=utf8mb4
    # When empty, the app uses SQLite files above.
    DATABASE_URL: str = ""

    # Redis / Celery (optional)
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = ""  # defaults to REDIS_URL when empty
    CELERY_RESULT_BACKEND: str = ""  # defaults to REDIS_URL when empty

    # 文件存储路径
    COOKIE_FILES_DIR: str = str(Path(DATA_DIR) / "cookiesFile")
    FINGERPRINTS_DIR: str = str(Path(DATA_DIR) / "fingerprints")
    BROWSER_PROFILES_DIR: str = str(Path(DATA_DIR) / "browser_profiles")
    VIDEO_FILES_DIR: str = str(Path(DATA_DIR) / "videoFile")
    UPLOAD_DIR: str = str(Path(DATA_DIR) / "uploads")

    # ── Persona Studio（Browser Identity / Fingerprint / Profile 层）──
    # 是否启用 Persona Studio 集成（默认关，保持 patchright 直连）
    PERSONA_ENABLED: bool = _persona_runtime.get("PERSONA_ENABLED", False)
    # persona serve 的 HTTP API 地址
    PERSONA_API_URL: str = _persona_runtime.get("PERSONA_API_URL", "http://127.0.0.1:8787")
    # 兼容旧配置名
    @property
    def PERSONA_API_BASE(self) -> str:
        return self.PERSONA_API_URL
    # Persona API 请求超时（秒）
    PERSONA_REQUEST_TIMEOUT: float = 15.0
    # 每个账号默认的 Persona 引擎：patchright（Chromium）或 camoufox（Firefox）。
    # 已有 profile 用它自己的 engine，可用 account_browser_engine 工具按账号切换。
    PERSONA_DEFAULT_ENGINE: str = _persona_runtime.get("PERSONA_DEFAULT_ENGINE", "patchright")
    # 按平台覆盖新建 profile 的默认引擎，例如 {"douyin": "camoufox"}（环境变量里写 JSON）。
    PERSONA_ENGINE_BY_PLATFORM: Dict[str, str] = {}
    # 创建 Persona Profile 时是否注入 Prism 账号固定代理
    PERSONA_INJECT_PROXY: bool = True
    # 浏览器环境启动超时（秒）
    PERSONA_LAUNCH_TIMEOUT: int = 60
    # 默认浏览器后端（patchright / persona）。账号 browser_backend=persona 时才走 PersonaBackend
    PRISM_BROWSER_BACKEND_DEFAULT: str = _persona_runtime.get("PRISM_BROWSER_BACKEND_DEFAULT", "patchright")

    # 抖音登录模式：
    #   browser = 浏览器二维码登录（DouyinAdapter，正式/当前模拟路径）
    #   http    = 逆向 HTTP API 登录（DouyinHttpAdapter，测试路径）
    PRISM_DOUYIN_LOGIN_MODE: str = "browser"

    # ── Account Runtime 分布式锁（Redis per-account）──
    PRISM_RUNTIME_LOCK_ENABLED: bool = True      # 是否启用 Runtime 锁
    PRISM_RUNTIME_LOCK_TTL: int = 300            # 锁 TTL（秒），长任务靠 heartbeat 续期

    # 任务队列配置
    TASK_QUEUE_MAX_WORKERS: int = 3  # 并发任务数（降低资源占用）
    TASK_MAX_RETRIES: int = 3

    # 日志配置
    LOG_LEVEL: str = "INFO"
    LOG_FILE: str = str(Path(DATA_DIR) / "logs" / "fastapi_app.log")

    # 安全配置（可选）
    SECRET_KEY: str = "your-secret-key-change-in-production"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24小时
    
    # AI 服务配置
    SILICONFLOW_API_KEY: str = ""  # 硅基流动 API Key（请通过环境变量注入）
    SILICONFLOW_BASE_URL: str = "https://api.siliconflow.cn/v1"
    DEEPSEEK_OCR_MODEL: str = "deepseek-ai/DeepSeek-OCR"
    SILICONFLOW_PROMPT_MODEL: str = "Qwen/Qwen2.5-VL-72B-Instruct"
    SILICONFLOW_IMAGE_MODEL: str = "Qwen/Qwen-Image-Edit-2509"

    # Legacy AI env fallback (when ai_model_configs is not configured)
    AI_API_KEY: str = ""
    AI_BASE_URL: str = ""
    AI_MODEL: str = ""


    # Optional: Douyin_TikTok_API integration
    DOUYIN_TIKTOK_API_ENABLED: bool = True
    DOUYIN_TIKTOK_API_PREFIX: str = "/api/v1/douyin-tiktok"


    model_config = SettingsConfigDict(
        # Prefer repo-root `.env` as the single source of truth.
        # config.py 位于 prism_backend/fastapi_app/core/，上溯 4 级即仓库根。
        env_file=(str(Path(__file__).resolve().parent.parent.parent.parent / ".env"),),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",  # 忽略额外的环境变量
    )


# 创建全局配置实例
settings = Settings()


def resolved_celery_broker_url() -> str:
    return (settings.CELERY_BROKER_URL or settings.REDIS_URL).strip()


def resolved_celery_result_backend() -> str:
    return (settings.CELERY_RESULT_BACKEND or settings.REDIS_URL).strip()
