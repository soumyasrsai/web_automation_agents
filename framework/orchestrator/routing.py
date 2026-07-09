"""Conditional routing functions for the LangGraph StateGraph."""
from __future__ import annotations
from framework.core.state import AgentState


def route_after_verify(state: AgentState) -> str:
    """
    Called after the verifier node.
    Returns: "next_step" | "heal" | "done" | "human"
    """
    signal = state.get("route_signal", "")
    if signal:
        return signal

    # No explicit signal — derive from state
    if state.get("hitl_required"):
        return "human"

    plan = state.get("plan", [])
    current = state.get("current_step_index", 0)
    total = state.get("total_steps", len(plan))

    if state.get("last_error"):
        return "heal"

    if current >= total:
        return "done"

    return "next_step"


def route_after_heal(state: AgentState) -> str:
    """
    Called after the self-healer node.
    Returns: "retry" | "replan" | "dynamic_replan" | "human"
    """
    signal = state.get("route_signal", "")
    if signal in ("retry", "replan", "dynamic_replan", "human"):
        return signal

    stage = state.get("current_heal_stage", 0)
    if stage >= 7:
        return "human"
    if stage >= 6:
        return "replan"
    return "retry"
