"""Worker Pool: manages N concurrent automation workers pulling from QueueManager."""
from __future__ import annotations
import asyncio
import os
import signal
import time
import uuid
from typing import Any, Callable, Dict, List, Optional
from framework.queue.queue_manager import QueueManager, QueuedTask, TaskStatus
from framework.utils.logger import get_logger

log = get_logger("agentui.queue.workers")


class Worker:
    def __init__(self, worker_id: str, queue_manager: QueueManager,
                 task_runner: Callable, max_concurrent: int = 1):
        self.worker_id = worker_id
        self.queue = queue_manager
        self.task_runner = task_runner
        self.max_concurrent = max_concurrent
        self._running = False
        self._current_task: Optional[QueuedTask] = None
        self._semaphore: Optional[asyncio.Semaphore] = None
        self.stats = {"processed": 0, "succeeded": 0, "failed": 0, "total_ms": 0}

    async def start(self) -> None:
        self._running = True
        self._semaphore = asyncio.Semaphore(self.max_concurrent)
        log.info("worker_started", worker_id=self.worker_id)
        await self._poll_loop()

    async def stop(self) -> None:
        self._running = False
        log.info("worker_stopped", worker_id=self.worker_id)

    async def _poll_loop(self) -> None:
        while self._running:
            try:
                async with self._semaphore:
                    task = await self.queue.dequeue(self.worker_id)
                    if task:
                        await self._run_task(task)
                    else:
                        await asyncio.sleep(1)
            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error("worker_poll_error", worker_id=self.worker_id, error=str(e))
                await asyncio.sleep(2)

    async def _run_task(self, task: QueuedTask) -> None:
        self._current_task = task
        start_ms = time.time() * 1000
        log.info("task_started", worker=self.worker_id, task_id=task.task_id, goal=task.goal[:80])
        try:
            result = await self.task_runner(task)
            elapsed = int(time.time() * 1000 - start_ms)
            self.stats["processed"] += 1
            self.stats["succeeded"] += 1
            self.stats["total_ms"] += elapsed
            await self.queue.complete(task.task_id, result)
            log.info("task_done", task_id=task.task_id, elapsed_ms=elapsed)
        except Exception as e:
            self.stats["processed"] += 1
            self.stats["failed"] += 1
            await self.queue.fail(task.task_id, str(e))
            log.error("task_error", task_id=task.task_id, error=str(e))
        finally:
            self._current_task = None

    def get_stats(self) -> Dict[str, Any]:
        avg = self.stats["total_ms"] / max(self.stats["processed"], 1)
        return {
            "worker_id": self.worker_id,
            "status": "running" if self._running else "stopped",
            "current_task": self._current_task.task_id if self._current_task else None,
            **self.stats,
            "avg_ms": round(avg, 1),
        }


class WorkerPool:
    """Manages a pool of Workers all pulling from the same QueueManager."""

    def __init__(self, queue_manager: QueueManager, task_runner: Callable,
                 num_workers: int = 4, max_concurrent_per_worker: int = 1):
        self.queue = queue_manager
        self.task_runner = task_runner
        self.num_workers = num_workers
        self.max_concurrent = max_concurrent_per_worker
        self._workers: List[Worker] = []
        self._tasks: List[asyncio.Task] = []
        self._running = False

    async def start(self) -> None:
        self._running = True
        self._workers = [
            Worker(
                worker_id=f"worker-{i:02d}-{uuid.uuid4().hex[:6]}",
                queue_manager=self.queue,
                task_runner=self.task_runner,
                max_concurrent=self.max_concurrent,
            )
            for i in range(self.num_workers)
        ]
        self._tasks = [asyncio.create_task(w.start()) for w in self._workers]
        log.info("worker_pool_started", workers=self.num_workers)

    async def stop(self) -> None:
        self._running = False
        for w in self._workers:
            await w.stop()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        log.info("worker_pool_stopped")

    async def scale(self, new_count: int) -> None:
        """Add or remove workers dynamically."""
        current = len(self._workers)
        if new_count > current:
            for i in range(current, new_count):
                w = Worker(
                    worker_id=f"worker-{i:02d}-{uuid.uuid4().hex[:6]}",
                    queue_manager=self.queue,
                    task_runner=self.task_runner,
                    max_concurrent=self.max_concurrent,
                )
                self._workers.append(w)
                self._tasks.append(asyncio.create_task(w.start()))
            log.info("workers_scaled_up", from_count=current, to_count=new_count)
        elif new_count < current:
            excess = self._workers[new_count:]
            for w in excess:
                await w.stop()
            self._workers = self._workers[:new_count]
            log.info("workers_scaled_down", from_count=current, to_count=new_count)

    def get_pool_stats(self) -> Dict[str, Any]:
        worker_stats = [w.get_stats() for w in self._workers]
        total_processed = sum(s["processed"] for s in worker_stats)
        total_failed = sum(s["failed"] for s in worker_stats)
        return {
            "pool_size": len(self._workers),
            "running": self._running,
            "total_processed": total_processed,
            "total_failed": total_failed,
            "success_rate": round((total_processed - total_failed) / max(total_processed, 1) * 100, 1),
            "workers": worker_stats,
        }

    async def run_single(self, task: QueuedTask) -> Dict[str, Any]:
        """Run one task immediately in the current event loop (bypass queue)."""
        return await self.task_runner(task)
