"""Queue Manager: Redis-backed task queue with priority, scheduling, and dead-letter."""
from __future__ import annotations
import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.queue.manager")


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRYING = "retrying"
    CANCELLED = "cancelled"
    SCHEDULED = "scheduled"


class Priority(int, Enum):
    CRITICAL = 0
    HIGH = 1
    NORMAL = 2
    LOW = 3


@dataclass
class QueuedTask:
    task_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    goal: str = ""
    app_type: str = ""
    input_data: Dict[str, Any] = field(default_factory=dict)
    priority: Priority = Priority.NORMAL
    status: TaskStatus = TaskStatus.PENDING
    retry_count: int = 0
    max_retries: int = 3
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    scheduled_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    worker_id: Optional[str] = None
    result: Optional[Dict] = None
    error: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    callback_url: Optional[str] = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), default=str)

    @classmethod
    def from_json(cls, data: str) -> "QueuedTask":
        d = json.loads(data)
        d["priority"] = Priority(d.get("priority", Priority.NORMAL))
        d["status"] = TaskStatus(d.get("status", TaskStatus.PENDING))
        return cls(**d)


class QueueManager:
    QUEUE_KEY = "agentui:queue"
    RUNNING_KEY = "agentui:running"
    COMPLETED_KEY = "agentui:completed"
    FAILED_KEY = "agentui:failed"
    TASK_PREFIX = "agentui:task:"
    SCHEDULE_KEY = "agentui:scheduled"

    def __init__(self, redis_url: str = "redis://localhost:6379/0"):
        self.redis_url = redis_url
        self._redis = None
        self._memory_queue: List[QueuedTask] = []
        self._memory_tasks: Dict[str, QueuedTask] = {}

    async def enqueue(self, task: QueuedTask) -> str:
        """Add task to priority queue. Returns task_id."""
        try:
            r = await self._get_redis()
            await r.set(f"{self.TASK_PREFIX}{task.task_id}", task.to_json(), ex=86400 * 7)
            if task.scheduled_at:
                score = datetime.fromisoformat(task.scheduled_at).timestamp()
                await r.zadd(self.SCHEDULE_KEY, {task.task_id: score})
                task.status = TaskStatus.SCHEDULED
            else:
                await r.zadd(self.QUEUE_KEY, {task.task_id: task.priority.value})
            log.info("task_enqueued", task_id=task.task_id, priority=task.priority.name)
            return task.task_id
        except Exception:
            self._memory_queue.append(task)
            self._memory_tasks[task.task_id] = task
            log.warning("redis_unavailable_using_memory", task_id=task.task_id)
            return task.task_id

    async def dequeue(self, worker_id: str = "") -> Optional[QueuedTask]:
        """Pop highest-priority task from queue and mark as running."""
        # First promote any scheduled tasks that are due
        await self._promote_scheduled()
        try:
            r = await self._get_redis()
            result = await r.zpopmin(self.QUEUE_KEY, 1)
            if not result:
                return None
            task_id = result[0][0]
            raw = await r.get(f"{self.TASK_PREFIX}{task_id}")
            if not raw:
                return None
            task = QueuedTask.from_json(raw)
            task.status = TaskStatus.RUNNING
            task.worker_id = worker_id
            task.started_at = datetime.now(timezone.utc).isoformat()
            await r.set(f"{self.TASK_PREFIX}{task.task_id}", task.to_json(), ex=86400 * 7)
            await r.sadd(self.RUNNING_KEY, task.task_id)
            return task
        except Exception:
            if self._memory_queue:
                task = self._memory_queue.pop(0)
                task.status = TaskStatus.RUNNING
                return task
            return None

    async def complete(self, task_id: str, result: Dict[str, Any]) -> None:
        task = await self.get_task(task_id)
        if not task:
            return
        task.status = TaskStatus.COMPLETED
        task.result = result
        task.completed_at = datetime.now(timezone.utc).isoformat()
        await self._save_task(task)
        try:
            r = await self._get_redis()
            await r.srem(self.RUNNING_KEY, task_id)
            await r.zadd(self.COMPLETED_KEY, {task_id: time.time()})
        except Exception:
            pass
        if task.callback_url:
            await self._notify_callback(task)
        log.info("task_completed", task_id=task_id)

    async def fail(self, task_id: str, error: str) -> None:
        task = await self.get_task(task_id)
        if not task:
            return
        if task.retry_count < task.max_retries:
            task.retry_count += 1
            task.status = TaskStatus.RETRYING
            task.error = error
            await self._save_task(task)
            # Re-enqueue with lower priority (backoff)
            await asyncio.sleep(min(2 ** task.retry_count, 30))
            task.status = TaskStatus.PENDING
            try:
                r = await self._get_redis()
                await r.zadd(self.QUEUE_KEY, {task_id: task.priority.value + 10})
                await r.srem(self.RUNNING_KEY, task_id)
            except Exception:
                self._memory_queue.append(task)
            log.warning("task_retrying", task_id=task_id, attempt=task.retry_count)
        else:
            task.status = TaskStatus.FAILED
            task.error = error
            task.completed_at = datetime.now(timezone.utc).isoformat()
            await self._save_task(task)
            try:
                r = await self._get_redis()
                await r.srem(self.RUNNING_KEY, task_id)
                await r.zadd(self.FAILED_KEY, {task_id: time.time()})
            except Exception:
                pass
            log.error("task_failed", task_id=task_id, error=error)

    async def cancel(self, task_id: str) -> bool:
        task = await self.get_task(task_id)
        if not task or task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            return False
        task.status = TaskStatus.CANCELLED
        await self._save_task(task)
        try:
            r = await self._get_redis()
            await r.zrem(self.QUEUE_KEY, task_id)
            await r.srem(self.RUNNING_KEY, task_id)
        except Exception:
            pass
        log.info("task_cancelled", task_id=task_id)
        return True

    async def get_task(self, task_id: str) -> Optional[QueuedTask]:
        try:
            r = await self._get_redis()
            raw = await r.get(f"{self.TASK_PREFIX}{task_id}")
            if raw:
                return QueuedTask.from_json(raw)
        except Exception:
            pass
        return self._memory_tasks.get(task_id)

    async def get_queue_stats(self) -> Dict[str, Any]:
        try:
            r = await self._get_redis()
            return {
                "pending": await r.zcard(self.QUEUE_KEY),
                "running": await r.scard(self.RUNNING_KEY),
                "completed": await r.zcard(self.COMPLETED_KEY),
                "failed": await r.zcard(self.FAILED_KEY),
                "scheduled": await r.zcard(self.SCHEDULE_KEY),
            }
        except Exception:
            return {
                "pending": len(self._memory_queue),
                "running": 0,
                "completed": 0,
                "failed": 0,
                "scheduled": 0,
            }

    async def list_tasks(self, status: Optional[TaskStatus] = None, limit: int = 50) -> List[QueuedTask]:
        try:
            r = await self._get_redis()
            keys = await r.keys(f"{self.TASK_PREFIX}*")
            tasks = []
            for key in keys[:limit * 2]:
                raw = await r.get(key)
                if raw:
                    task = QueuedTask.from_json(raw)
                    if not status or task.status == status:
                        tasks.append(task)
                    if len(tasks) >= limit:
                        break
            return sorted(tasks, key=lambda t: t.created_at, reverse=True)
        except Exception:
            tasks = list(self._memory_tasks.values())
            if status:
                tasks = [t for t in tasks if t.status == status]
            return tasks[:limit]

    async def _promote_scheduled(self) -> None:
        """Move due scheduled tasks to main queue."""
        try:
            r = await self._get_redis()
            now = time.time()
            due = await r.zrangebyscore(self.SCHEDULE_KEY, 0, now)
            for task_id in due:
                task = await self.get_task(task_id)
                if task:
                    task.status = TaskStatus.PENDING
                    await r.zadd(self.QUEUE_KEY, {task_id: task.priority.value})
                    await r.zrem(self.SCHEDULE_KEY, task_id)
        except Exception:
            pass

    async def _save_task(self, task: QueuedTask) -> None:
        try:
            r = await self._get_redis()
            await r.set(f"{self.TASK_PREFIX}{task.task_id}", task.to_json(), ex=86400 * 7)
        except Exception:
            self._memory_tasks[task.task_id] = task

    async def _notify_callback(self, task: QueuedTask) -> None:
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                await session.post(task.callback_url, json={
                    "task_id": task.task_id,
                    "status": task.status.value,
                    "result": task.result,
                })
        except Exception as e:
            log.warning("callback_failed", url=task.callback_url, error=str(e))

    async def _get_redis(self):
        if self._redis is None:
            import aioredis
            self._redis = await aioredis.from_url(self.redis_url, decode_responses=True)
        return self._redis
