"""Bound browser concurrency and persist sentiment results in small transactions."""

from __future__ import annotations

import asyncio
import time
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4
from weakref import WeakKeyDictionary

from loguru import logger

from .sentiment_hub import SentimentHub, take_search_results, validate_crawl_quantity

PARALLEL_SEARCHES = 4
ACTIVE_JOBS = 4
WRITE_BATCH = 25
IDLE_ROUNDS = 2
# 平台临时风控（验证码/限流）不判死：退避后自动重试，不找人、不烧 TikHub 配额。
THROTTLE_RETRIES = 2
THROTTLE_BACKOFF = (120, 300)
HISTORY_SECONDS = 3600
WATCH_TICK = 15
WATCH_LEASE = 90
_jobs: dict[str, CrawlJob] = {}
_slots = WeakKeyDictionary()


@dataclass
class CrawlJob:
    workspace: str
    max_items_per_pair: int | None = None
    id: str = field(default_factory=lambda: uuid4().hex)
    status: str = "queued"
    runs: list[dict[str, Any]] = field(default_factory=list)
    inserted: int = 0
    updated: int = 0
    batches: int = 0
    error: str | None = None
    ended: float | None = None
    task: asyncio.Task | None = None

    def snapshot(self):
        return {
            "id": self.id, "status": self.status, "runs": deepcopy(self.runs),
            "inserted": self.inserted, "updated": self.updated,
            "saved": self.inserted + self.updated, "batches": self.batches, "error": self.error,
            "max_items_per_pair": self.max_items_per_pair,
        }


def _prune():
    done = sorted((j for j in _jobs.values() if j.ended is not None), key=lambda j: j.ended)
    for index, job in enumerate(done):
        if index < len(done) - 100 or time.monotonic() - job.ended > HISTORY_SECONDS:
            _jobs.pop(job.id, None)


def get_job(hub: SentimentHub, job_id: str):
    _prune()
    job = _jobs.get(job_id)
    return job if job and job.workspace == hub._db_path else None


def cancel_job(job: CrawlJob):
    if job.status == "queued":
        job.status, job.ended = "cancelled", time.monotonic()
        job.task.cancel()
    elif job.status == "running":
        job.status = "stopping"
        job.task.cancel()


def start_job(hub: SentimentHub, *, max_items_per_pair=None, **request):
    validate_crawl_quantity(max_items_per_pair)
    keywords, platforms, negatives, mode = hub.crawl_plan(**request)
    _prune()
    if sum(j.ended is None for j in _jobs.values()) >= ACTIVE_JOBS:
        raise RuntimeError("后台抓取任务已满，请稍后重试")
    job = CrawlJob(workspace=hub._db_path, max_items_per_pair=max_items_per_pair)
    job.runs = [
        {"keyword": word, "platform": platform, "status": "queued", "count": 0, "rounds": 0,
         "source": "none", "error": None, "stop_reason": None}
        for word in keywords for platform in platforms
    ]
    _jobs[job.id] = job
    job.task = asyncio.create_task(_run_job(job, hub, request.get("topic_id"), negatives, mode))
    return job


async def watch_topics():
    """Claim workspace-local due topics and repeat after each run, without paid fallback."""
    owned = {}
    hub = SentimentHub()

    async def service_tick():
        now = int(time.time())
        for topic, (token, job) in list(owned.items()):
            if job.ended is not None:
                await asyncio.to_thread(hub.finish_watch, topic, token, now, job.status)
                del owned[topic]
            elif not await asyncio.to_thread(hub.renew_watch, topic, token, now + WATCH_LEASE):
                cancel_job(job)
        while sum(j.ended is None for j in _jobs.values()) < ACTIVE_JOBS:
            token = uuid4().hex
            topic = await asyncio.to_thread(hub.claim_watch, now, token, WATCH_LEASE)
            if topic is None:
                break
            try:
                job = start_job(hub, topic_id=topic, source_mode="browser_only")
            except (RuntimeError, ValueError):
                await asyncio.to_thread(hub.finish_watch, topic, token, now, "failed")
            else:
                owned[topic] = (token, job)

    try:
        while True:
            try:
                await service_tick()
            except Exception:
                logger.warning("Sentiment watch tick failed; route will retry")
            await asyncio.sleep(WATCH_TICK)
    finally:
        for _, job in owned.values():
            cancel_job(job)
        if owned:
            await asyncio.gather(*(j.task for _, j in owned.values()), return_exceptions=True)
            for topic, (token, job) in owned.items():
                await asyncio.to_thread(hub.finish_watch, topic, token, int(time.time()), job.status)


async def _run_job(job, hub, topic, negatives, mode):
    job.status = "running"
    loop = asyncio.get_running_loop()
    if loop not in _slots:
        _slots[loop] = asyncio.Semaphore(PARALLEL_SEARCHES)
    slots = _slots[loop]
    seen = set()
    writer = asyncio.Lock()

    async def save_new(records):
        async with writer:
            batch = []
            batch_keys = set()
            for row in records:
                key = (row["platform"], row["item_id"])
                if key not in seen and key not in batch_keys:
                    batch.append(row)
                    batch_keys.add(key)
            for i in range(0, len(batch), WRITE_BATCH):
                chunk = batch[i:i + WRITE_BATCH]
                pending = asyncio.create_task(asyncio.to_thread(
                    hub.upsert_items, chunk, topic_id=topic, custom_negative_words=negatives,
                ))
                cancelled = False
                try:
                    totals = await asyncio.shield(pending)
                except asyncio.CancelledError:
                    cancelled = True
                    totals = await pending
                job.inserted += totals["inserted"]
                job.updated += totals["updated"]
                job.batches += 1
                seen.update((row["platform"], row["item_id"]) for row in chunk)
                if cancelled:
                    raise asyncio.CancelledError
            return len(batch)

    async def collect(progress):
        progress["status"] = "running"
        observed = set()
        idle = 0
        throttled = 0
        while True:
            async with slots:
                records, run = await hub.crawl_pair(progress["keyword"], progress["platform"], mode)
            progress["rounds"] += 1
            progress.update({k: run[k] for k in ("source", "error", "stop_reason")})
            previous = len(observed)
            selected = take_search_results(records, observed, job.max_items_per_pair)
            await save_new(selected)
            progress["count"] = len(observed)
            if job.max_items_per_pair is not None and progress["count"] >= job.max_items_per_pair:
                progress["stop_reason"] = "已达到目标条数"
                progress["status"] = "done"
                return
            if run.get("transient"):
                # 验证码/限流：退避后自己再试，不落到「失败」也不提示人工处理。
                throttled += 1
                if throttled > THROTTLE_RETRIES:
                    progress["error"] = None
                    progress["stop_reason"] = "平台临时风控，已自动重试仍未恢复，稍后采集会自动继续"
                    progress["status"] = "partial" if progress["count"] else "failed"
                    return
                await asyncio.sleep(run.get("retry_after") or THROTTLE_BACKOFF[0])
                continue
            idle = idle + 1 if previous == len(observed) else 0
            if not run["retryable"] or idle >= IDLE_ROUNDS:
                if idle >= IDLE_ROUNDS:
                    progress["stop_reason"] = "连续两轮没有发现新的帖子"
                progress["status"] = "failed" if run["error"] and run["source"] == "none" else "done"
                return
            # Yield capacity to other jobs and avoid immediately reopening the same search.
            await asyncio.sleep(1)

    async def safe_collect(progress):
        try:
            await collect(progress)
        except Exception:
            progress["status"] = "failed"
            progress["error"] = "采集任务运行失败；已入库的批次保留"

    try:
        await asyncio.gather(*(safe_collect(progress) for progress in job.runs))
        failed = sum(p["status"] == "failed" for p in job.runs)
        if not failed:
            job.status = "done"
        else:
            job.status = "partial" if job.batches or failed < len(job.runs) else "failed"
    except asyncio.CancelledError:
        job.status = "cancelled"
        for progress in job.runs:
            if progress["status"] in {"queued", "running"}:
                progress["status"] = "cancelled"
    finally:
        job.ended = time.monotonic()
