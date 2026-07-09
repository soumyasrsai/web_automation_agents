"""Node: generate the automation step plan from the goal."""
from __future__ import annotations
import json
from framework.core.state import AgentState, PlanStep
from framework.utils.llm import call_planner
from framework.utils.logger import get_logger

log = get_logger("agentui.node.planner")

_AVAILABLE_AGENTS = [
    "browser_agent", "desktop_agent", "sap_agent", "email_agent",
    "excel_agent", "google_sheets_agent", "pdf_agent", "database_agent", "file_agent",
    "api_agent", "terminal_agent", "sharepoint_agent", "m365_agent",
    "doc_understanding_agent",
]


def _normalise_value(raw_value) -> str:
    # raw.get("value", "") used to go through bare str() — fine for a plain
    # string, but str(dict)/str(list) produces Python's single-quoted repr,
    # which is not valid JSON and silently breaks every downstream
    # json.loads() (for_each_link's {"loop_goal":...} options object,
    # Excel/Sheets write_table payloads, API post bodies, ...). json.dumps()
    # round-trips correctly for both cases.
    if isinstance(raw_value, (dict, list)):
        return json.dumps(raw_value)
    return str(raw_value) if raw_value is not None else ""


def planner_node(state: AgentState) -> AgentState:
    goal = state.get("goal", "")
    app_type = state.get("app_type", "desktop")
    config = state.get("config", {})
    input_data = state.get("input_data", {})
    existing_plan = state.get("plan", [])
    idx = state.get("current_step_index", 0)

    # A non-empty plan with progress already made means self_healer routed us
    # back here via route_signal="replan" (stage 6 — see self_healer.py): the
    # original full-plan-upfront approach failed partway through and an
    # entirely fresh plan from step 0 would re-do completed work and discard
    # state. Instead, ask the LLM only for the remaining steps and splice them
    # in after what's already done — a real "replan from here", not a restart.
    is_tail_replan = bool(existing_plan) and idx > 0

    if config.get("steps") and not is_tail_replan:
        steps = config["steps"]
        log.info(f"Using pre-defined plan ({len(steps)} steps)")
    else:
        context_str = f"Input data keys: {list(input_data.keys())}" if input_data else ""
        if is_tail_replan:
            context_str += (
                f"\nThis is a REPLAN after a failure. {idx} of {len(existing_plan)} steps were "
                "already completed successfully — do NOT repeat them. Last error: "
                f"{state.get('last_error', '')}. Generate ONLY the remaining steps needed to still "
                "achieve the original goal, starting from the current screen state."
            )
        try:
            steps = call_planner(
                goal=goal,
                app_type=app_type,
                context=context_str,
                available_apps=_AVAILABLE_AGENTS,
            )
            log.info(f"LLM generated plan: {len(steps)} steps" + (" (tail replan)" if is_tail_replan else ""))
        except Exception as e:
            # Do NOT silently fall back to an empty plan: an empty plan makes
            # executor_node see current_step_index(0) >= len(plan)(0) and
            # immediately route "done" — i.e. the run is reported as a
            # successful 0-step no-op instead of the real planner failure
            # (e.g. misconfigured LLM provider/auth). Surface it instead.
            log.error(f"Planner failed: {e}")
            raise RuntimeError(f"Planning failed for goal '{goal[:80]}': {e}") from e

    # Validate and normalise steps
    start_index = idx if is_tail_replan else 0
    normalised: list[PlanStep] = []
    for i, raw in enumerate(steps):
        normalised.append(PlanStep(
            index=start_index + i,
            action=str(raw.get("action", "click")),
            target=str(raw.get("target", "")),
            value=_normalise_value(raw.get("value", "")),
            app=str(raw.get("app", app_type)),
            description=str(raw.get("description", "")),
            optional=bool(raw.get("optional", False)),
            timeout_ms=int(raw.get("timeout_ms", 0)),
            verify_after=bool(raw.get("verify_after", True)),
            data_key=str(raw.get("data_key", "")),
        ))

    new_plan = (existing_plan[:idx] + normalised) if is_tail_replan else normalised

    return {
        **state,
        "plan": new_plan,
        "total_steps": len(new_plan),
        "current_step_index": idx if is_tail_replan else 0,
        "current_heal_stage": 0,
        "heal_attempts": 0,
        "last_error": "",
        "route_signal": "",
    }
