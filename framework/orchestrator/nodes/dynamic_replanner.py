"""Node: LLM-powered dynamic re-planner invoked after the first self-heal fails.

Unlike the 7-stage mechanical self-healer (which patches one broken selector),
this agent sees the COMPLETE picture — original goal, every completed step,
the live page content right now, why the failed step failed, and what the
original remaining plan was — and generates a brand-new step sequence from the
current page to reach the end of the goal.

Typical recovery examples:
  • "back to products" button is missing → emit go_back or breadcrumb click
  • Checkout button text changed         → use the visible button text instead
  • Page navigated elsewhere after click → re-anchor remaining steps to new URL
  • Wrong item selected from a list      → add a step to correct the selection
"""
from __future__ import annotations
import base64
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.node.dynamic_replanner")

# Safety cap: if 3 successive LLM re-plans still cannot move the workflow
# forward, stop trying and escalate to a human.
_MAX_REPLAN_ATTEMPTS = 3


def dynamic_replanner_node(state: AgentState) -> AgentState:
    """Full-context LLM re-planning node.

    Triggered by route_signal='dynamic_replan' from the self-healer after the
    first mechanical heal attempt (stage-1 wait+retry) did not fix the step.

    Flow on success:
        1. Gather current page state (URL, title, visible elements, screenshot).
        2. Call call_recovery_planner() with full context.
        3. Validate + normalise the returned steps.
        4. Splice new steps into the plan from the failed step onwards.
        5. Reset heal counters and route back to 'executor'.

    Flow on failure (LLM error / empty plan / too many replan attempts):
        Route to 'human' for manual intervention.
    """
    replan_count = state.get("_dynamic_replan_count", 0)
    if replan_count >= _MAX_REPLAN_ATTEMPTS:
        log.error(
            f"Dynamic re-plan limit ({_MAX_REPLAN_ATTEMPTS}) reached — escalating to human"
        )
        return {
            **state,
            "route_signal": "human",
            "hitl_reason": (
                f"Dynamic re-planner exhausted ({_MAX_REPLAN_ATTEMPTS} attempts): "
                + (state.get("last_error") or "repeated failure")
            ),
        }

    goal       = state.get("goal", "")
    app_type   = state.get("app_type", "browser")
    plan       = state.get("plan", [])
    idx        = state.get("current_step_index", 0)
    last_error = state.get("last_error", "")
    config     = state.get("config", {})

    # current_step_index points at the FAILED step (executor does NOT increment
    # it on failure — it stays at 'idx', the step that was being attempted).
    failed_plan_idx = idx if idx < len(plan) else max(0, len(plan) - 1)
    failed_step_raw = dict(plan[failed_plan_idx]) if plan else {}
    failed_step_raw["error"] = last_error

    # Steps that completed (including the last failed attempt so the LLM sees it)
    completed_steps = state.get("completed_steps", [])

    # Remaining steps from the failed one onwards (what still needs to happen)
    remaining_steps = list(plan[failed_plan_idx:])

    # ── Live page context ─────────────────────────────────────────────────────
    page = config.get("_playwright_page")
    current_page  = _get_page_context(page)
    screenshot_b64 = _take_screenshot_b64(page)

    log.info(
        f"Dynamic re-plan #{replan_count + 1}/{_MAX_REPLAN_ATTEMPTS} | "
        f"failed='{failed_step_raw.get('action')} → {failed_step_raw.get('target')}' | "
        f"page='{current_page['title']}' ({current_page['url']})"
    )

    # ── Call the recovery planner ─────────────────────────────────────────────
    try:
        from framework.utils.llm import call_recovery_planner
        new_steps = call_recovery_planner(
            goal=goal,
            app_type=app_type,
            completed_steps=[
                {
                    "app":     s.get("app", app_type),
                    "action":  s.get("action", ""),
                    "target":  s.get("target", ""),
                    "value":   s.get("value", ""),
                    "success": s.get("success", False),
                }
                for s in completed_steps
            ],
            current_page=current_page,
            failed_step=failed_step_raw,
            remaining_steps=remaining_steps,
            screenshot_b64=screenshot_b64,
        )
    except Exception as exc:
        log.error(f"Dynamic re-planner LLM call failed: {exc}")
        return {
            **state,
            "route_signal": "human",
            "hitl_reason": f"Dynamic re-planner LLM call failed: {exc}",
        }

    # ── Validate & normalise returned steps ───────────────────────────────────
    valid_steps = _normalise_steps(new_steps, app_type)
    if not valid_steps:
        log.error("Dynamic re-planner returned no usable steps — escalating to human")
        return {
            **state,
            "route_signal": "human",
            "hitl_reason": "Dynamic re-planner returned an empty or malformed plan",
        }

    # ── Splice new steps into the plan ────────────────────────────────────────
    # Keep the already-completed portion of the original plan intact (for KG /
    # history), then replace everything from the failed step onwards with the
    # newly generated recovery steps.
    new_plan = list(plan[:failed_plan_idx]) + valid_steps

    log.info(
        f"Dynamic re-plan #{replan_count + 1} succeeded: "
        f"{len(valid_steps)} recovery steps replace "
        f"{len(remaining_steps)} original remaining steps. "
        f"Resuming execution from plan[{failed_plan_idx}]."
    )
    _log_new_steps(valid_steps)

    return {
        **state,
        "plan":                  new_plan,
        "current_step_index":    failed_plan_idx,   # retry from the failed position
        "total_steps":           len(new_plan),
        "last_error":            "",
        "heal_attempts":         0,
        "current_heal_stage":    0,
        "_dynamic_replan_count": replan_count + 1,
        "route_signal":          "executor",
    }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_page_context(page) -> dict:
    """Return {url, title, visible_text} from the live Playwright page."""
    if not page:
        return {"url": "", "title": "", "visible_text": "(no browser page available)"}
    try:
        url   = page.url
        title = page.title()

        # Prefer accessibility snapshot for structured element names/roles.
        try:
            snapshot = page.accessibility.snapshot(interesting_only=True)
            lines: list = []

            def _collect(node, depth=0):
                if depth > 4 or len(lines) >= 60:
                    return
                name = (node.get("name") or "").strip()
                role = node.get("role", "")
                if name and role not in (
                    "none", "generic", "presentation", "document", "RootWebArea"
                ):
                    lines.append(f"  [{role}] {name}")
                for child in node.get("children", []):
                    _collect(child, depth + 1)

            if snapshot:
                _collect(snapshot)
            visible_text = "\n".join(lines) if lines else "(empty)"
        except Exception:
            # Fallback: plain innerText (first 1500 chars)
            try:
                visible_text = page.evaluate(
                    "() => (document.body?.innerText || '').slice(0, 1500)"
                )
            except Exception:
                visible_text = "(not available)"

        return {"url": url, "title": title, "visible_text": visible_text}
    except Exception as exc:
        return {"url": "", "title": "", "visible_text": f"(error: {exc})"}


def _take_screenshot_b64(page) -> str:
    """Return a base64 PNG of the current page, or '' when unavailable."""
    if not page:
        return ""
    try:
        from framework.utils.llm import supports_vision
        if not supports_vision():
            return ""                        # text-only model — skip screenshot
        data = page.screenshot()
        return base64.standard_b64encode(data).decode("utf-8")
    except Exception:
        return ""


def _normalise_steps(raw: list, app_type: str) -> list:
    """Validate the LLM-returned steps and fill in missing optional fields."""
    if not isinstance(raw, list):
        return []
    out = []
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            continue
        action = s.get("action", "")
        if not action or not isinstance(action, str):
            continue                         # action is mandatory — skip invalid
        out.append({
            "index":        i,
            "app":          s.get("app") or app_type,
            "action":       action.strip(),
            "target":       s.get("target", ""),
            "value":        s.get("value", ""),
            "description":  s.get("description", ""),
            "optional":     bool(s.get("optional", False)),
            "timeout_ms":   int(s.get("timeout_ms", 0)),
            "verify_after": bool(s.get("verify_after", True)),
            "data_key":     s.get("data_key", ""),
        })
    return out


def _log_new_steps(steps: list) -> None:
    for s in steps:
        log.info(
            f"  → [{s['app']}] {s['action']} | target='{s['target']}'"
            + (f" | value='{s['value']}'" if s.get("value") else "")
        )
