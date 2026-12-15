from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from celery import Celery

# Add prism_backend to Python path for myUtils imports
# This ensures myUtils can be imported even when PYTHONPATH isn't set
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent  # Go up from fastapi_app/tasks/ to prism_backend/
BACKEND_DIR_STR = str(BACKEND_DIR).replace('\\', '\\\\')  # Normalize Windows path

# Print debug info
print(f"[Celery Init] Current file: {__file__}")
print(f"[Celery Init] BACKEND_DIR: {BACKEND_DIR}")
print(f"[Celery Init] BACKEND_DIR_STR: {BACKEND_DIR_STR}")
print(f"[Celery Init] sys.path before: {sys.path[:3]}")

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
    print(f"[Celery Init] Added {BACKEND_DIR} to sys.path")
else:
    print(f"[Celery Init] {BACKEND_DIR} already in sys.path")

print(f"[Celery Init] sys.path after: {sys.path[:3]}")

# Test import
try:
    import myUtils
    print(f"[Celery Init] SUCCESS: myUtils import successful")
except ImportError as e:
    print(f"[Celery Init] FAILED: myUtils import failed: {e}")

from fastapi_app.core.config import resolved_celery_broker_url, resolved_celery_result_backend

# Fix for Celery 5.5.x Windows thread-local storage bug
os.environ.setdefault('FORKED_BY_MULTIPROCESSING', '1')

result_backend = resolved_celery_result_backend()
if result_backend.startswith(("redis://", "rediss://", "socket://")):
    parts = urlsplit(result_backend)
    query = dict(parse_qsl(parts.query))
    query["protocol"] = "2"
    result_backend = urlunsplit(parts._replace(query=urlencode(query)))

celery_app = Celery(
    "prism",
    broker=resolved_celery_broker_url(),
    backend=result_backend,
)

celery_app.conf.update(
    broker_transport="fastapi_app.tasks.redis_transport:RESP2Transport" if resolved_celery_broker_url().startswith(("redis://", "rediss://")) else None,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=False,
    broker_connection_retry_on_startup=True,
    # Redis redelivers unacked messages after this timeout, and ETA tasks stay
    # unacked until they run, so a longer ETA is delivered more than once.
    # publish_tasks._claim_execution makes that safe; a day limits the repeats.
    broker_transport_options={"visibility_timeout": 86400},
    # Ensure non-default task modules are loaded by the worker.
    include=["fastapi_app.tasks.publish_tasks"],
    # Worker pool configuration for Windows
    # Use threads to enable concurrency on Windows (solo forces serial execution).
    worker_pool="threads",
    worker_pool_restarts=True,
    worker_prefetch_multiplier=1,  # Keep prefetch low to avoid task hoarding
    worker_max_tasks_per_child=1000,  # Restart worker after 1000 tasks to prevent memory leaks
)
