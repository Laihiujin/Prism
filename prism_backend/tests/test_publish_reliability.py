"""发布任务的重复投递保护，以及并发令牌的原子性（需要本机 Redis 的用例会跳过）。"""
import sys
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi_app.tasks import concurrency_controller as cc
from fastapi_app.tasks import publish_tasks as pt
from fastapi_app.tasks.celery_app import celery_app


class _NxRedis:
    def __init__(self):
        self.values = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return None
        self.values[key] = value
        return True

    def delete(self, key):
        return self.values.pop(key, None) is not None


class ExecutionClaimTest(unittest.TestCase):
    def setUp(self):
        self.redis = _NxRedis()
        patcher = mock.patch("fastapi_app.cache.redis_client.get_redis", return_value=self.redis)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_second_delivery_is_refused(self):
        self.assertTrue(pt._claim_execution("task-1"))
        self.assertFalse(pt._claim_execution("task-1"))
        self.assertTrue(pt._claim_execution("task-2"))

    def test_requeue_can_claim_again(self):
        self.assertTrue(pt._claim_execution("task-1"))
        pt._release_execution("task-1")
        self.assertTrue(pt._claim_execution("task-1"))

    def test_redis_down_does_not_block_publishing(self):
        with mock.patch("fastapi_app.cache.redis_client.get_redis", return_value=None):
            self.assertTrue(pt._claim_execution("task-1"))


class QueueSettingsTest(unittest.TestCase):
    def test_visibility_timeout_covers_a_day_of_eta(self):
        self.assertGreaterEqual(celery_app.conf.broker_transport_options["visibility_timeout"], 86400)

    def test_busy_backoff_is_bounded(self):
        for retries in (0, 1, 5, 40):
            self.assertLessEqual(pt._busy_countdown(retries), 135)
        self.assertGreater(pt._busy_countdown(4), pt._busy_countdown(0) - 16)

    def test_default_capacity_is_limited_and_positive(self):
        capacity = cc.default_browser_capacity()
        self.assertGreaterEqual(capacity, 1)
        self.assertLessEqual(capacity, 8)
        self.assertEqual(cc.ConcurrencyController._default_config(mock.Mock())["global_max"], capacity)


class SemaphoreAtomicityTest(unittest.TestCase):
    def test_concurrent_acquire_never_exceeds_limit(self):
        controller = cc.ConcurrencyController()
        if controller.redis is None:
            self.skipTest("Redis not available")
        try:
            controller.redis.ping()
        except Exception:
            self.skipTest("Redis not available")
        key = f"test:{uuid.uuid4().hex}"
        self.addCleanup(controller.redis.delete, f"{controller.semaphore_prefix}{key}")
        results = []
        barrier = threading.Barrier(16)

        def worker():
            barrier.wait()
            results.append(controller._acquire_semaphore(key, 3, uuid.uuid4().hex, 60))

        threads = [threading.Thread(target=worker) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(results), 3)


if __name__ == "__main__":
    unittest.main()
