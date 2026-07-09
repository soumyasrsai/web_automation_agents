"""Workflow schedule CRUD + control API."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


class CreateScheduleRequest(BaseModel):
    name: str
    workflow: dict
    variables: dict = {}
    trigger_type: str = "cron"
    cron_expr: str = ""
    interval_minutes: int = 0
    enabled: bool = True


class UpdateScheduleRequest(BaseModel):
    name: Optional[str] = None
    cron_expr: Optional[str] = None
    interval_minutes: Optional[int] = None
    enabled: Optional[bool] = None
    variables: Optional[dict] = None


def _scheduler():
    from api.main import bot_scheduler
    if not bot_scheduler:
        raise HTTPException(status_code=503, detail="Scheduler not initialised")
    return bot_scheduler


@router.get("")
async def list_schedules():
    return {"schedules": _scheduler().list_all()}


@router.post("")
async def create_schedule(req: CreateScheduleRequest):
    schedule = _scheduler().create(
        name=req.name,
        workflow=req.workflow,
        variables=req.variables,
        trigger_type=req.trigger_type,
        cron_expr=req.cron_expr,
        interval_minutes=req.interval_minutes,
        enabled=req.enabled,
    )
    return {"success": True, "schedule": schedule}


@router.get("/{schedule_id}")
async def get_schedule(schedule_id: str):
    sch = _scheduler().get(schedule_id)
    if not sch:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return sch


@router.put("/{schedule_id}")
async def update_schedule(schedule_id: str, req: UpdateScheduleRequest):
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    sch = _scheduler().update(schedule_id, **updates)
    if not sch:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {"success": True, "schedule": sch}


@router.delete("/{schedule_id}")
async def delete_schedule(schedule_id: str):
    if not _scheduler().delete(schedule_id):
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {"success": True}


@router.post("/{schedule_id}/pause")
async def pause_schedule(schedule_id: str):
    if not _scheduler().pause(schedule_id):
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {"success": True}


@router.post("/{schedule_id}/resume")
async def resume_schedule(schedule_id: str):
    if not _scheduler().resume(schedule_id):
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {"success": True}


@router.post("/{schedule_id}/trigger")
async def trigger_now(schedule_id: str):
    task_id = await _scheduler().trigger_now(schedule_id)
    if not task_id:
        raise HTTPException(status_code=404, detail="Schedule not found or enqueue failed")
    return {"success": True, "task_id": task_id}
