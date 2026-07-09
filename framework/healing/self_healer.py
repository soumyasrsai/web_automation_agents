"""
7-Stage Self-Healing Cascade.

Tries increasingly powerful recovery strategies before escalating to human.
Learns from every successful heal via the Knowledge Graph.
"""
from __future__ import annotations
import time
from typing import Optional

from framework.core.state import AgentState
from framework.healing.heal_result import HealResult
from framework.utils.logger import get_logger

log = get_logger("agentui.healer")

MAX_HEAL_STAGES = 7
MAX_TOTAL_HEAL_ATTEMPTS = 3    # total retries per step before giving up

# After this many failed executor attempts on the same step, escalate to the
# LLM dynamic re-planner instead of continuing with mechanical stages 2-7.
# Value of 2 means: stage-1 (wait+retry) ran once and the retry still failed →
# the element is probably genuinely absent or the page flow diverged, so
# mechanical selector-guessing stages won't help.
_DYNAMIC_REPLAN_TRIGGER_ATTEMPTS = 2
# Maximum number of successive LLM re-plans across the whole run before
# giving up and going to HITL (mirrors the cap in dynamic_replanner.py).
_MAX_DYNAMIC_REPLAN_COUNT = 3


def self_healer_node(state: AgentState) -> AgentState:
    """LangGraph node that runs the next healing stage."""
    stage = state.get("current_heal_stage", 0) + 1
    attempts = state.get("heal_attempts", 0) + 1
    last_error = state.get("last_error", "")
    plan = state.get("plan", [])
    idx = state.get("current_step_index", 0)

    # ── Dynamic re-plan trigger ───────────────────────────────────────────────
    # After the stage-1 "wait 2 s + retry" still didn't fix the step, the
    # failure is structural: wrong/absent element, changed page flow, or the
    # LLM planner emitted a step for a UI state that no longer exists.
    # Mechanical stages 2-5 (KG alternatives, adjacent guess, OmniParser,
    # Vision LLM) can only find an element that IS on the page — they cannot
    # recover a missing button or re-route around a diverged flow.
    # The LLM dynamic re-planner CAN, because it sees the entire goal, all
    # completed steps, the live page content, and the failure reason.
    #
    # EXCEPTION: when the workflow provided explicit CSS-selector steps via
    # config["steps"], the LLM re-planner must NOT replace them — it would
    # throw away the user-defined selectors and generate its own NL plan,
    # which caused the add_products page to use wrong steps in the previous
    # run. With explicit steps, only the mechanical stages run; the failing
    # step is retried up to MAX_TOTAL_HEAL_ATTEMPTS then the page fails.
    has_explicit_steps = bool(state.get("config", {}).get("steps"))
    replan_count = state.get("_dynamic_replan_count", 0)
    if (attempts >= _DYNAMIC_REPLAN_TRIGGER_ATTEMPTS
            and replan_count < _MAX_DYNAMIC_REPLAN_COUNT
            and not has_explicit_steps):
        log.info(
            f"Stage-1 heal exhausted (attempts={attempts}, stage={stage}) — "
            f"routing to LLM dynamic re-planner "
            f"(replan #{replan_count + 1}/{_MAX_DYNAMIC_REPLAN_COUNT})"
        )
        return {
            **state,
            "current_heal_stage": stage,
            "heal_attempts":      attempts,
            "route_signal":       "dynamic_replan",
        }

    if attempts > MAX_TOTAL_HEAL_ATTEMPTS or stage > MAX_HEAL_STAGES:
        log.error(f"All healing options exhausted (stage={stage}, attempts={attempts})")
        return {**state, "route_signal": "human", "current_heal_stage": stage, "heal_attempts": attempts}

    step = plan[idx - 1] if 0 < idx <= len(plan) else {}
    target = step.get("target", "")
    action = step.get("action", "click")

    result = _run_stage(stage, target, action, last_error, state)

    log.heal(stage, result.strategy)

    if result.success and stage == 6:
        # Stage 6 ("full replan") validated that the LLM can see a viable
        # next action on the current screen — but a single plan_update patch
        # discards everything the planner knows about the goal beyond this
        # one step. Route to "replan" instead of "retry" so planner_node's
        # tail-replan path (see planner.py is_tail_replan) regenerates every
        # remaining step with full context, rather than limping forward on
        # one patched step that ignores the rest of the original plan.
        log.info(f"Heal stage 6 succeeded — routing to planner for full tail replan: {result.strategy}")
        return {
            **state,
            "current_heal_stage": 0,
            "heal_attempts": attempts,
            "route_signal": "replan",
        }

    if result.success:
        log.info(f"Heal stage {stage} succeeded: {result.strategy}")
        new_state = {
            **state,
            "last_error": "",
            "current_heal_stage": 0,
            "heal_attempts": attempts,
            "route_signal": "retry",
        }
        # Rollback-on-invalid-heal gate already rejected bad candidates inside
        # _run_stage(); here we only need to persist a *validated* candidate
        # back into the plan so the retried step actually uses it instead of
        # silently re-trying the original (broken) target.
        if 0 < idx <= len(plan):
            patched_step = dict(plan[idx - 1])
            if result.plan_update:
                patched_step.setdefault("_original_action", patched_step.get("action"))
                patched_step.setdefault("_original_target", patched_step.get("target"))
                patched_step["action"] = result.plan_update.get("action", patched_step.get("action"))
                patched_step["target"] = result.plan_update.get("target", patched_step.get("target"))
                if result.plan_update.get("value") is not None:
                    patched_step["value"] = result.plan_update.get("value")
                new_plan = list(plan)
                new_plan[idx - 1] = patched_step
                new_state["plan"] = new_plan
            elif result.selector:
                patched_step.setdefault("_original_target", patched_step.get("target"))
                patched_step["target"] = result.selector
                patched_step["_healed_via"] = result.detection_layer or f"heal_stage_{stage}"
                new_plan = list(plan)
                new_plan[idx - 1] = patched_step
                new_state["plan"] = new_plan
        return new_state

    if result.escalate:
        return {
            **state,
            "current_heal_stage": stage,
            "heal_attempts": attempts,
            "hitl_required": True,
            "hitl_reason": last_error,
            "route_signal": "human",
        }

    # Stage failed but not exhausted — try next stage next iteration
    return {
        **state,
        "current_heal_stage": stage,
        "heal_attempts": attempts,
        "route_signal": "retry",  # verifier will route back to healer if still failing
    }


def _run_stage(stage: int, target: str, action: str, error: str, state: AgentState) -> HealResult:
    handlers = {
        1: _stage1_retry_with_wait,
        2: _stage2_kg_alternatives,
        3: _stage3_adjacent_element,
        4: _stage4_omniparser_fresh,
        5: _stage5_vision_llm,
        6: _stage6_full_replan,
        7: _stage7_human_escalation,
    }
    handler = handlers.get(stage, _stage7_human_escalation)
    try:
        result = handler(target, action, error, state)
    except Exception as e:
        return HealResult(stage=stage, strategy=f"Stage {stage} threw exception", success=False, error_message=str(e))

    # ── Rollback-on-invalid-heal gate ────────────────────────────────────────
    # A heal stage can report success while handing back a candidate that
    # doesn't actually resolve to a real, visible element (e.g. stage 3's
    # naive substring guess, or a stale KG selector from stage 2). Never
    # commit to such a candidate — reject it and let the cascade try the
    # next stage, mirroring the "reject invalid patch, keep original" gate
    # used by the source repo's code-level self-healer.
    if result.success and not result.skip_validation and not result.requires_human:
        candidate = result.selector or (result.plan_update or {}).get("target", "")
        if candidate and not _validate_candidate(candidate, action, state):
            log.warning(f"Heal stage {stage} candidate rejected by validation gate: {candidate}")
            return HealResult(
                stage=stage,
                strategy=f"{result.strategy} (rejected: failed live validation)",
                success=False,
                error_message="healed candidate failed live validation",
            )
    return result


def _get_playwright_page(state: AgentState):
    try:
        ctx = state.get("app_context")
        if ctx is not None and getattr(ctx, "playwright_page", None):
            return ctx.playwright_page
        return state.get("config", {}).get("_playwright_page")
    except Exception:
        return None


def _validate_candidate(candidate: str, action: str, state: AgentState) -> bool:
    """Confirm a healed selector/coordinate actually resolves before accepting it."""
    if candidate.startswith("coord:"):
        try:
            x_str, y_str = candidate[len("coord:"):].split(",")
            return float(x_str) >= 0 and float(y_str) >= 0
        except Exception:
            return False

    page = _get_playwright_page(state)
    if not page:
        return True  # not a browser step (or no live page) — can't validate, accept optimistically

    try:
        from framework.agents.browser_agent import BrowserAgent
        loc = BrowserAgent(page)._locate(candidate)
        return loc.count() > 0 and loc.first.is_visible()
    except Exception:
        return False


def _stage1_retry_with_wait(target, action, error, state) -> HealResult:
    """Stage 1: wait 2 seconds and retry — fixes transient loading/race conditions."""
    time.sleep(2)
    return HealResult(stage=1, strategy="wait 2s and retry", success=True, skip_validation=True)


def _stage2_kg_alternatives(target, action, error, state) -> HealResult:
    """Stage 2: try all alternative selectors recorded in the Knowledge Graph."""
    app_name = state.get("app_name") or state.get("app_type", "default")
    page_url = state.get("page_url") or state.get("page_title", "")
    try:
        from framework.memory.knowledge_graph import KGRegistry
        kg = KGRegistry.get(app_name)
        page = kg._pages.get(page_url)
        if not page:
            return HealResult(stage=2, strategy="KG alternatives — no page record", success=False)
        elem_record = page.get_element(target)
        if not elem_record:
            return HealResult(stage=2, strategy="KG alternatives — no element record", success=False)
        for strategy in elem_record.strategies:
            if strategy.wins > 0 and strategy.selector:
                log.debug(f"KG alternative: {strategy.layer} / {strategy.selector}")
                return HealResult(
                    stage=2, strategy=f"KG alternative: {strategy.selector}",
                    success=True, selector=strategy.selector, detection_layer=strategy.layer
                )
    except Exception:
        pass
    return HealResult(stage=2, strategy="KG alternatives — none found", success=False)


def _stage3_adjacent_element(target, action, error, state) -> HealResult:
    """Stage 3: search relative to a known adjacent/anchor element."""
    # Simplified: attempt a broader search using partial name
    shorter = target.split()[0] if " " in target else target[:len(target)//2 + 1]
    if shorter and shorter != target:
        return HealResult(
            stage=3, strategy=f"adjacent search using partial name '{shorter}'",
            success=True, selector=shorter
        )
    return HealResult(stage=3, strategy="adjacent element — no anchor available", success=False)


def _stage4_omniparser_fresh(target, action, error, state) -> HealResult:
    """Stage 4: fresh OmniParser scan regardless of cache."""
    screenshot_path = state.get("screenshot_path", "")
    if not screenshot_path:
        return HealResult(stage=4, strategy="OmniParser fresh — no screenshot", success=False)
    try:
        from framework.vision.omniparser_client import OmniParserClient
        from framework.vision.screen_capture import capture_full_screen
        fresh_bytes = capture_full_screen()
        client = OmniParserClient()
        client._cache.clear()  # bypass cache
        elements = client.parse(fresh_bytes)
        match = client.find_element(elements, target, action)
        if match:
            x, y = match.click_point() if match.bbox else (0, 0)
            return HealResult(
                stage=4, strategy=f"OmniParser fresh scan — found at ({x},{y})",
                success=True, selector=f"coord:{x},{y}", detection_layer="omniparser"
            )
    except Exception as e:
        return HealResult(stage=4, strategy="OmniParser fresh — error", success=False, error_message=str(e))
    return HealResult(stage=4, strategy="OmniParser fresh — element not found", success=False)


def _stage5_vision_llm(target, action, error, state) -> HealResult:
    """Stage 5: full vision LLM with entire screenshot + goal context."""
    screenshot_path = state.get("screenshot_path", "")
    if not screenshot_path:
        return HealResult(stage=5, strategy="Vision LLM — no screenshot", success=False)
    try:
        from framework.vision.vision_llm import locate_element
        result = locate_element(screenshot_path, target, action, context=f"Self-healing attempt. Error was: {error}")
        if result and result.get("found"):
            x, y = result.get("x", 0), result.get("y", 0)
            return HealResult(
                stage=5, strategy=f"Vision LLM grounding — ({x},{y})",
                success=True, selector=f"coord:{x},{y}", detection_layer="vision_llm"
            )
    except Exception as e:
        return HealResult(stage=5, strategy="Vision LLM — exception", success=False, error_message=str(e))
    return HealResult(stage=5, strategy="Vision LLM — element not found", success=False)


def _stage6_full_replan(target, action, error, state) -> HealResult:
    """Stage 6: ask LLM to generate an entirely new plan given current screen state."""
    screenshot_path = state.get("screenshot_path", "")
    goal = state.get("goal", "")
    try:
        from framework.utils.llm import call_llm, _ACTION_VOCAB
        app_type = state.get("app_type", "browser")
        vocab = _ACTION_VOCAB.get(app_type, "")
        vocab_rule = f" The action field MUST be exactly one of: {vocab}." if vocab else ""
        system = (
            "You are an automation recovery expert. The previous plan has failed. "
            "Look at the current screen and generate a new step to achieve the goal."
            f"{vocab_rule} "
            "Return JSON: {\"action\": str, \"target\": str, \"value\": str, \"reasoning\": str}"
        )
        user = (
            f"Goal: {goal}\n"
            f"Failed step target: {target}\n"
            f"Error: {error}\n"
            "Generate a recovery action."
        )
        kwargs = {"system": system, "user": user, "json_response": True, "max_tokens": 512, "temperature": 0.2}
        if screenshot_path:
            kwargs["image_paths"] = [screenshot_path]
        raw = call_llm(**kwargs)
        import json
        plan_update = json.loads(raw)
        new_action = plan_update.get("action")
        new_target = plan_update.get("target")
        if not new_action or not new_target:
            return HealResult(stage=6, strategy="LLM replan — incomplete response", success=False,
                               error_message="LLM did not return both action and target")
        return HealResult(
            stage=6, strategy=f"LLM replan: {new_action} → {new_target}",
            success=True,
            plan_update={"action": new_action, "target": new_target, "value": plan_update.get("value", "")},
        )
    except Exception as e:
        return HealResult(stage=6, strategy="LLM replan — failed", success=False, error_message=str(e))


def _stage7_human_escalation(target, action, error, state) -> HealResult:
    """Stage 7: all automated options exhausted — escalate to human."""
    return HealResult(
        stage=7, strategy="human escalation", success=False,
        requires_human=True, error_message=error
    )
