"""Node: generate the final task execution report."""
from __future__ import annotations
from datetime import datetime, timezone
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.node.reporter")


def reporter_node(state: AgentState) -> AgentState:
    completed = state.get("completed_steps", [])
    errors = state.get("errors", [])
    task_id = state.get("task_id", "")
    goal = state.get("goal", "")
    started_at = state.get("started_at", "")
    now = datetime.now(timezone.utc).isoformat()

    total = len(completed)
    successful = sum(1 for s in completed if s.get("success"))
    failed = total - successful
    total_ms = sum(s.get("duration_ms", 0) for s in completed)

    success_rate = (successful / total * 100) if total > 0 else 0

    report = {
        "task_id": task_id,
        "goal": goal,
        "status": "success" if failed == 0 else ("partial" if successful > 0 else "failed"),
        "started_at": started_at,
        "finished_at": now,
        "duration_ms": total_ms,
        "steps": {
            "total": total,
            "successful": successful,
            "failed": failed,
            "success_rate_pct": round(success_rate, 1),
        },
        "extracted_data": state.get("extracted_data", {}),
        "errors": [
            {
                "step": s.get("step_index"),
                "target": s.get("target"),
                "error": s.get("error"),
            }
            for s in completed if not s.get("success")
        ],
        "heal_attempts": state.get("heal_attempts", 0),
        "hitl_required": state.get("hitl_required", False),
        "app_type": state.get("app_type", ""),
    }

    log.info(
        f"Report: {successful}/{total} steps OK, {total_ms}ms total",
        task_id=task_id,
        success_rate=success_rate,
    )

    return {**state, "report": report, "finished_at": now}
