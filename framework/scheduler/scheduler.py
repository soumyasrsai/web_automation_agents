"""
BotScheduler — APScheduler-backed workflow scheduler.

Schedules persist to output/schedules.json across restarts.
Each fired schedule creates a QueuedTask via the injected enqueue_fn.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from framework.utils.logger import get_logger

log = get_logger("agentui.scheduler")

SCHEDULES_FILE = Path("output/schedules.json")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sch_id() -> str:
    return "sch_" + uuid.uuid4().hex[:12]


class BotScheduler:
    """
    Wraps APScheduler AsyncIOScheduler.  Loads/saves schedules to JSON.

    enqueue_fn signature:
        async (workflow, variables, trigger_type, schedule_id) -> str (task_id)
    """

    def __init__(self, enqueue_fn: Callable) -> None:
        self._enqueue = enqueue_fn
        self._scheduler = None
        self._schedules: Dict[str, Dict[str, Any]] = {}
        self._load()

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def start(self) -> None:
        try:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore
        except ImportError:
            log.warning("apscheduler_missing", hint="Install apscheduler: pip install apscheduler>=3.10")
            return

        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._scheduler.start()
        enabled = 0
        for sch in list(self._schedules.values()):
            if sch.get("enabled"):
                self._register_job(sch)
                enabled += 1
        log.info("bot_scheduler_started", schedules=len(self._schedules), enabled=enabled)

    async def stop(self) -> None:
        if self._scheduler and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            log.info("bot_scheduler_stopped")

    # ── CRUD ───────────────────────────────────────────────────────────────

    def create(
        self,
        name: str,
        workflow: Dict[str, Any],
        variables: Dict[str, Any],
        trigger_type: str,
        cron_expr: str = "",
        interval_minutes: int = 0,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        sch_id = _sch_id()
        schedule: Dict[str, Any] = {
            "id": sch_id,
            "name": name,
            "workflow_name": workflow.get("name", "Unnamed"),
            "workflow": workflow,
            "variables": variables,
            "trigger_type": trigger_type,
            "cron_expr": cron_expr,
            "interval_minutes": interval_minutes,
            "enabled": enabled,
            "created_at": _now_iso(),
            "last_run_at": None,
            "last_run_id": None,
            "last_run_status": None,
            "next_run_at": None,
            "run_count": 0,
        }
        self._schedules[sch_id] = schedule
        self._save()
        if enabled and self._scheduler:
            self._register_job(schedule)
            self._refresh_next_run(sch_id)
        return {k: v for k, v in schedule.items() if k != "workflow"}

    def update(self, schedule_id: str, **kwargs: Any) -> Optional[Dict[str, Any]]:
        sch = self._schedules.get(schedule_id)
        if not sch:
            return None
        sch.update(kwargs)
        self._save()
        if self._scheduler:
            self._remove_job(schedule_id)
            if sch.get("enabled"):
                self._register_job(sch)
                self._refresh_next_run(schedule_id)
        return {k: v for k, v in sch.items() if k != "workflow"}

    def delete(self, schedule_id: str) -> bool:
        if schedule_id not in self._schedules:
            return False
        self._remove_job(schedule_id)
        del self._schedules[schedule_id]
        self._save()
        return True

    def pause(self, schedule_id: str) -> bool:
        return bool(self.update(schedule_id, enabled=False))

    def resume(self, schedule_id: str) -> bool:
        return bool(self.update(schedule_id, enabled=True))

    def get(self, schedule_id: str) -> Optional[Dict[str, Any]]:
        sch = self._schedules.get(schedule_id)
        if not sch:
            return None
        self._refresh_next_run(schedule_id)
        return {k: v for k, v in sch.items() if k != "workflow"}

    def list_all(self) -> List[Dict[str, Any]]:
        result = []
        for sch_id, sch in self._schedules.items():
            self._refresh_next_run(sch_id)
            result.append({k: v for k, v in sch.items() if k != "workflow"})
        return sorted(result, key=lambda x: x.get("created_at", ""), reverse=True)

    async def trigger_now(self, schedule_id: str) -> Optional[str]:
        sch = self._schedules.get(schedule_id)
        if not sch:
            return None
        return await self._run_schedule(schedule_id)

    # ── APScheduler integration ────────────────────────────────────────────

    def _register_job(self, sch: Dict[str, Any]) -> None:
        if not self._scheduler:
            return
        trigger = self._make_trigger(sch)
        if trigger is None:
            return
        try:
            self._scheduler.add_job(
                self._run_schedule,
                trigger=trigger,
                id=sch["id"],
                name=sch["name"],
                args=[sch["id"]],
                replace_existing=True,
                misfire_grace_time=300,
            )
        except Exception as e:
            log.warning("job_register_failed", schedule_id=sch["id"], error=str(e))

    def _remove_job(self, schedule_id: str) -> None:
        if not self._scheduler:
            return
        try:
            self._scheduler.remove_job(schedule_id)
        except Exception:
            pass

    def _refresh_next_run(self, schedule_id: str) -> None:
        sch = self._schedules.get(schedule_id)
        if not sch or not self._scheduler:
            return
        try:
            job = self._scheduler.get_job(schedule_id)
            if job and job.next_run_time:
                sch["next_run_at"] = job.next_run_time.isoformat()
        except Exception:
            pass

    def _make_trigger(self, sch: Dict[str, Any]):
        trigger_type = sch.get("trigger_type", "cron")
        try:
            if trigger_type == "cron" and sch.get("cron_expr"):
                from apscheduler.triggers.cron import CronTrigger  # type: ignore
                return CronTrigger.from_crontab(sch["cron_expr"])
            if trigger_type == "interval" and sch.get("interval_minutes"):
                from apscheduler.triggers.interval import IntervalTrigger  # type: ignore
                return IntervalTrigger(minutes=int(sch["interval_minutes"]))
        except Exception as e:
            log.warning("trigger_build_failed", trigger_type=trigger_type, error=str(e))
        return None

    async def _run_schedule(self, schedule_id: str) -> Optional[str]:
        sch = self._schedules.get(schedule_id)
        if not sch:
            return None
        log.info("scheduled_run_starting", schedule_id=schedule_id, schedule_name=sch["name"])
        try:
            task_id = await self._enqueue(
                workflow=sch["workflow"],
                variables=sch.get("variables", {}),
                trigger_type="scheduled",
                schedule_id=schedule_id,
            )
            sch.update(
                last_run_at=_now_iso(),
                last_run_id=task_id,
                last_run_status="running",
                run_count=sch.get("run_count", 0) + 1,
            )
            self._save()
            return task_id
        except Exception as e:
            log.error("scheduled_run_error", schedule_id=schedule_id, error=str(e))
            sch["last_run_status"] = "failed"
            self._save()
            return None

    # ── Persistence ────────────────────────────────────────────────────────

    def _load(self) -> None:
        SCHEDULES_FILE.parent.mkdir(parents=True, exist_ok=True)
        if SCHEDULES_FILE.exists():
            try:
                data = json.loads(SCHEDULES_FILE.read_text(encoding="utf-8"))
                self._schedules = {s["id"]: s for s in data if "id" in s}
                log.info("schedules_loaded", count=len(self._schedules))
            except Exception as e:
                log.warning("schedules_load_failed", error=str(e))
                self._schedules = {}
        else:
            self._schedules = {}

    def _save(self) -> None:
        try:
            SCHEDULES_FILE.parent.mkdir(parents=True, exist_ok=True)
            SCHEDULES_FILE.write_text(
                json.dumps(list(self._schedules.values()), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception as e:
            log.warning("schedules_save_failed", error=str(e))
