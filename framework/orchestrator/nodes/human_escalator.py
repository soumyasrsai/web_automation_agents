"""Node: pause workflow and send human-in-the-loop notification."""
from __future__ import annotations
import asyncio
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.node.hitl")


def human_escalator_node(state: AgentState) -> AgentState:
    reason = state.get("last_error", "Unknown error") or state.get("hitl_reason", "Human review required")
    task_id = state.get("task_id", "")
    screenshot = state.get("screenshot_path", "")

    log.hitl(reason)

    try:
        _send_notification(task_id, reason, screenshot, state)
    except Exception as e:
        log.error(f"HITL notification failed: {e}")

    # Wait for human response (blocking up to timeout)
    response = _wait_for_response(task_id, timeout_s=3600)

    if response:
        instruction = response.get("instruction", "")
        action = response.get("action", "retry")  # retry | skip | stop | provide_selector

        if action == "stop":
            return {**state, "route_signal": "done", "hitl_required": False}
        elif action == "skip":
            idx = state.get("current_step_index", 0)
            return {
                **state,
                "current_step_index": idx + 1,
                "last_error": "",
                "heal_attempts": 0,
                "hitl_required": False,
                "route_signal": "next_step",
            }
        elif action == "provide_selector" and instruction:
            config = dict(state.get("config", {}))
            config["_human_selector"] = instruction
            return {
                **state,
                "config": config,
                "last_error": "",
                "heal_attempts": 0,
                "hitl_required": False,
                "current_heal_stage": 0,
                "route_signal": "retry",
            }
        else:  # retry
            return {
                **state,
                "last_error": "",
                "heal_attempts": 0,
                "current_heal_stage": 0,
                "hitl_required": False,
                "route_signal": "retry",
            }

    # Timeout — mark as needing human but continue to done
    return {
        **state,
        "hitl_required": True,
        "route_signal": "done",
    }


def _send_notification(task_id: str, reason: str, screenshot_path: str, state: AgentState) -> None:
    """Send Slack / Teams / email notification with task context."""
    from framework.utils.config import get_config
    cfg = get_config()

    message = (
        f"🔴 *AgentUI: Human Review Required*\n"
        f"Task: `{task_id}`\n"
        f"Reason: {reason}\n"
        f"Goal: {state.get('goal', '')}\n"
        f"Step: {state.get('current_step_index', 0)}/{state.get('total_steps', 0)}\n"
        f"Respond at: http://localhost:8000/human-review/{task_id}"
    )

    # Slack
    if cfg.notification.slack_webhook:
        try:
            import httpx
            httpx.post(cfg.notification.slack_webhook, json={"text": message}, timeout=5)
        except Exception:
            pass

    # Teams
    if cfg.notification.teams_webhook:
        try:
            import httpx
            httpx.post(cfg.notification.teams_webhook,
                       json={"text": message.replace("*", "**")}, timeout=5)
        except Exception:
            pass

    log.info(f"HITL notification sent for task {task_id}")


def _wait_for_response(task_id: str, timeout_s: int = 3600) -> dict:
    """
    Poll Redis for a human response to this task.
    In production, this uses a proper async wait with webhook callback.
    """
    import time
    poll_interval = 5
    deadline = time.time() + timeout_s

    while time.time() < deadline:
        try:
            import redis
            r = redis.Redis()
            raw = r.get(f"agentui:hitl:response:{task_id}")
            if raw:
                import json
                r.delete(f"agentui:hitl:response:{task_id}")
                return json.loads(raw)
        except Exception:
            pass
        time.sleep(poll_interval)

    return {}
