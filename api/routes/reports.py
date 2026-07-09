"""Reports routes: execution history, audit trails, analytics."""
from __future__ import annotations
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, Query

router = APIRouter()


@router.get("/summary", response_model=Dict[str, Any])
async def get_summary(request: Request, days: int = Query(7, ge=1, le=90)):
    """Aggregated execution statistics for the last N days."""
    queue = request.app.state.queue
    tasks = await queue.list_tasks(limit=1000)
    from datetime import datetime, timezone, timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    recent = []
    for t in tasks:
        try:
            created = datetime.fromisoformat(t.created_at.replace("Z", "+00:00"))
            if created >= cutoff:
                recent.append(t)
        except Exception:
            recent.append(t)

    total = len(recent)
    succeeded = sum(1 for t in recent if t.status.value == "completed")
    failed = sum(1 for t in recent if t.status.value == "failed")
    by_app_type: Dict[str, int] = {}
    for t in recent:
        key = t.app_type or "unknown"
        by_app_type[key] = by_app_type.get(key, 0) + 1

    return {
        "period_days": days,
        "total_tasks": total,
        "succeeded": succeeded,
        "failed": failed,
        "success_rate": round(succeeded / max(total, 1) * 100, 1),
        "by_app_type": by_app_type,
        "queue_stats": await queue.get_queue_stats(),
        "worker_stats": request.app.state.workers.get_pool_stats(),
    }


@router.get("/tasks", response_model=List[Dict[str, Any]])
async def list_task_history(
    request: Request,
    status: Optional[str] = None,
    app_type: Optional[str] = None,
    tag: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
):
    """List task execution history with optional filters."""
    from framework.queue.queue_manager import TaskStatus
    queue = request.app.state.queue
    status_filter = TaskStatus(status) if status else None
    tasks = await queue.list_tasks(status=status_filter, limit=limit)

    if app_type:
        tasks = [t for t in tasks if t.app_type == app_type]
    if tag:
        tasks = [t for t in tasks if tag in t.tags]

    return [
        {
            "task_id": t.task_id,
            "goal": t.goal[:100],
            "app_type": t.app_type,
            "status": t.status.value,
            "priority": t.priority.name,
            "created_at": t.created_at,
            "started_at": t.started_at,
            "completed_at": t.completed_at,
            "retry_count": t.retry_count,
            "error": t.error,
            "tags": t.tags,
        }
        for t in tasks
    ]


@router.get("/tasks/{task_id}/details", response_model=Dict[str, Any])
async def get_task_details(task_id: str, request: Request):
    """Full task details including result, errors, and screenshot paths."""
    queue = request.app.state.queue
    task = await queue.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    result = task.result or {}
    return {
        "task_id": task.task_id,
        "goal": task.goal,
        "app_type": task.app_type,
        "status": task.status.value,
        "priority": task.priority.name,
        "created_at": task.created_at,
        "started_at": task.started_at,
        "completed_at": task.completed_at,
        "retry_count": task.retry_count,
        "max_retries": task.max_retries,
        "worker_id": task.worker_id,
        "error": task.error,
        "tags": task.tags,
        "input_data": task.input_data,
        "result": result,
        "steps_completed": result.get("steps_completed", 0),
        "steps_total": result.get("steps_total", 0),
        "success": result.get("success", False),
        "screenshots": result.get("screenshots", []),
    }


@router.get("/errors", response_model=List[Dict[str, Any]])
async def list_errors(request: Request, limit: int = 50):
    """List recent failed tasks with error details."""
    from framework.queue.queue_manager import TaskStatus
    queue = request.app.state.queue
    failed = await queue.list_tasks(status=TaskStatus.FAILED, limit=limit)
    return [
        {
            "task_id": t.task_id,
            "goal": t.goal[:80],
            "error": t.error,
            "failed_at": t.completed_at,
            "retry_count": t.retry_count,
        }
        for t in failed
    ]


@router.delete("/cleanup", response_model=Dict[str, Any])
async def cleanup_old_tasks(request: Request, days_old: int = Query(30, ge=1)):
    """Remove completed/failed tasks older than N days."""
    from datetime import datetime, timezone, timedelta
    from framework.queue.queue_manager import TaskStatus
    queue = request.app.state.queue
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_old)
    all_tasks = await queue.list_tasks(limit=10000)
    removed = 0
    for t in all_tasks:
        if t.status.value not in ("completed", "failed", "cancelled"):
            continue
        try:
            ref_date = t.completed_at or t.created_at
            if datetime.fromisoformat(ref_date.replace("Z", "+00:00")) < cutoff:
                try:
                    r = await queue._get_redis()
                    await r.delete(f"{queue.TASK_PREFIX}{t.task_id}")
                    removed += 1
                except Exception:
                    pass
        except Exception:
            pass
    return {"removed": removed, "cutoff_days": days_old}
