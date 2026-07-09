"""Task routes: submit, query, cancel, list tasks."""
from __future__ import annotations
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, BackgroundTasks
from pydantic import BaseModel, Field

from framework.queue.queue_manager import QueuedTask, Priority, TaskStatus

router = APIRouter()


class TaskSubmitRequest(BaseModel):
    goal: str = Field(..., description="Natural language automation goal")
    app_type: Optional[str] = Field(None, description="Target app type: browser|desktop|sap|excel|email|pdf|...")
    input_data: Dict[str, Any] = Field(default_factory=dict)
    priority: str = Field("normal", description="critical|high|normal|low")
    max_retries: int = Field(3, ge=0, le=10)
    scheduled_at: Optional[str] = Field(None, description="ISO 8601 datetime to schedule execution")
    tags: List[str] = Field(default_factory=list)
    callback_url: Optional[str] = None


class TaskResponse(BaseModel):
    task_id: str
    status: str
    message: str = ""


PRIORITY_MAP = {
    "critical": Priority.CRITICAL,
    "high": Priority.HIGH,
    "normal": Priority.NORMAL,
    "low": Priority.LOW,
}


@router.post("/submit", response_model=TaskResponse)
async def submit_task(req: TaskSubmitRequest, request: Request):
    """Submit a new automation task to the queue."""
    queue = request.app.state.queue
    task = QueuedTask(
        task_id=str(uuid.uuid4()),
        goal=req.goal,
        app_type=req.app_type or "",
        input_data=req.input_data,
        priority=PRIORITY_MAP.get(req.priority.lower(), Priority.NORMAL),
        max_retries=req.max_retries,
        scheduled_at=req.scheduled_at,
        tags=req.tags,
        callback_url=req.callback_url,
    )
    task_id = await queue.enqueue(task)
    return TaskResponse(task_id=task_id, status="queued", message=f"Task '{req.goal[:60]}' queued")


@router.post("/run", response_model=Dict[str, Any])
async def run_task_immediately(req: TaskSubmitRequest, request: Request):
    """Run a task immediately in the background, bypassing queue."""
    workers = request.app.state.workers
    task = QueuedTask(
        task_id=str(uuid.uuid4()),
        goal=req.goal,
        app_type=req.app_type or "",
        input_data=req.input_data,
    )
    result = await workers.run_single(task)
    return {"task_id": task.task_id, "result": result}


@router.get("/{task_id}", response_model=Dict[str, Any])
async def get_task(task_id: str, request: Request):
    """Get task status and result."""
    queue = request.app.state.queue
    task = await queue.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return {
        "task_id": task.task_id,
        "goal": task.goal,
        "status": task.status.value,
        "priority": task.priority.name,
        "created_at": task.created_at,
        "started_at": task.started_at,
        "completed_at": task.completed_at,
        "retry_count": task.retry_count,
        "result": task.result,
        "error": task.error,
        "worker_id": task.worker_id,
        "tags": task.tags,
    }


@router.delete("/{task_id}", response_model=TaskResponse)
async def cancel_task(task_id: str, request: Request):
    """Cancel a pending or running task."""
    queue = request.app.state.queue
    success = await queue.cancel(task_id)
    if not success:
        raise HTTPException(status_code=400, detail="Cannot cancel — task not found or already completed")
    return TaskResponse(task_id=task_id, status="cancelled")


@router.get("/", response_model=List[Dict[str, Any]])
async def list_tasks(request: Request, status: Optional[str] = None, limit: int = 50):
    """List all tasks, optionally filtered by status."""
    queue = request.app.state.queue
    status_filter = TaskStatus(status) if status else None
    tasks = await queue.list_tasks(status=status_filter, limit=limit)
    return [
        {
            "task_id": t.task_id,
            "goal": t.goal[:80],
            "status": t.status.value,
            "priority": t.priority.name,
            "created_at": t.created_at,
            "completed_at": t.completed_at,
        }
        for t in tasks
    ]


@router.get("/stats/queue", response_model=Dict[str, Any])
async def queue_stats(request: Request):
    """Return queue depth and worker stats."""
    queue = request.app.state.queue
    workers = request.app.state.workers
    return {
        "queue": await queue.get_queue_stats(),
        "workers": workers.get_pool_stats(),
    }
