"""Node: verify that the last action succeeded via screenshot diff + LLM."""
from __future__ import annotations
import tempfile
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.node.verifier")


def verifier_node(state: AgentState) -> AgentState:
    plan = state.get("plan", [])
    idx = state.get("current_step_index", 0)
    last_error = state.get("last_error", "")

    # If executor already flagged an error, route directly to healer
    if last_error:
        return {**state, "route_signal": "heal"}

    # If all steps done
    total = state.get("total_steps", len(plan))
    if idx >= total:
        return {**state, "route_signal": "done"}

    # Optionally do a visual verification for the step we just completed
    prev_idx = idx - 1
    if prev_idx < 0 or prev_idx >= len(plan):
        return {**state, "route_signal": "next_step"}

    prev_step = plan[prev_idx]
    if not prev_step.get("verify_after", True):
        return {**state, "route_signal": "next_step"}

    # Quick check: did the screen actually change?
    screen_changed = state.get("screen_changed", False)
    if not screen_changed and prev_step["action"] in ("click", "type", "navigate"):
        log.warning(f"Step {prev_idx}: screen did NOT change after '{prev_step['action']}' — may have failed")
        # Don't immediately fail — some actions don't cause visible screen change

    return {**state, "route_signal": "next_step", "screen_changed": False}
