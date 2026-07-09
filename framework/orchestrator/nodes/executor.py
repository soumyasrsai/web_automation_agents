"""Node: execute the current plan step using the appropriate agent."""
from __future__ import annotations
import json
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from framework.core.state import AgentState, StepResult
from framework.utils.logger import get_logger

log = get_logger("agentui.node.executor")

# Actions that target a specific on-screen element — these are the ones
# worth routing through the detection engine / KG cache, validating against
# popups, and hard-failing (→ self-heal) on a genuine miss.
_ELEMENT_ACTIONS = {"click", "type", "fill", "select", "check", "hover", "upload", "wait", "click_all"}
_TAB_SWITCH_ACTIONS = {"switch_to_new_tab", "switch_to_newest_tab", "open_in_child_tab", "return_to_parent_tab"}

# Defense-in-depth against planner LLMs inventing synonym verbs instead of the
# exact vocabulary pinned in the planner prompt (framework/utils/llm.py's
# _ACTION_VOCAB) — e.g. a smaller/faster model emitting "launch" instead of
# "navigate". Normalizing here means an occasional prompt miss doesn't turn
# into a silently no-op'd step.
_BROWSER_ACTION_ALIASES = {
    "launch": "navigate", "goto": "navigate", "go_to": "navigate",
    "open": "navigate", "open_url": "navigate", "load": "navigate",
    "input_text": "type", "enter_text": "type", "input": "type",
    "set_value": "fill", "submit": "click", "tap": "click",
    "wait_for_element": "wait", "wait_for": "wait", "wait_until": "wait",
}

_ACTION_AGENTS = {
    "browser": "browser_agent",
    "desktop": "desktop_agent",
    "sap": "sap_agent",
    "email": "email_agent",
    "excel": "excel_agent",
    "pdf": "pdf_agent",
    "database": "database_agent",
    "file": "file_agent",
    "api": "api_agent",
    "terminal": "terminal_agent",
    "sharepoint": "sharepoint_agent",
    "m365": "m365_agent",
}


def executor_node(state: AgentState) -> AgentState:
    plan = state.get("plan", [])
    idx = state.get("current_step_index", 0)

    if idx >= len(plan):
        return {**state, "route_signal": "done"}

    step = plan[idx]
    t0 = time.perf_counter()
    log.step_start(idx, step["action"], step["target"])
    step_tag = f"{idx:03d}_{step['action']}"
    _emit_step(state, f"▶ START {step['action']} target='{step['target']}' value='{step['value']}'")
    _capture_step_screenshot(state, f"{step_tag}_before")

    result: StepResult = {
        "step_index": idx,
        "action": step["action"],
        "target": step["target"],
        "value": step["value"],
        "success": False,
        "detection_layer": "",
        "heal_stage": 0,
        "duration_ms": 0,
        "screenshot_path": state.get("screenshot_path", ""),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "error": "",
    }

    # Cheap (title/url property reads, no screenshot) — captured unconditionally
    # rather than gated on the raw action name, since that name may still be an
    # un-normalized synonym (e.g. "launch") at this point; alias resolution
    # only happens inside _browser_action. _browser_signature itself returns
    # None harmlessly for non-browser steps / no live page.
    pre_signature = _browser_signature(state)

    try:
        if step["action"] == "for_each_link":
            success, detection_layer, extracted = _execute_for_each_link(step, state)
        elif step.get("app") == "framework":
            success, detection_layer, extracted = _framework_action(step, state)
        else:
            success, detection_layer, extracted = _dispatch(step, state)
        result["success"] = success
        result["detection_layer"] = detection_layer

        # Store extracted data
        new_extracted = dict(state.get("extracted_data", {}))
        if step.get("data_key") and extracted is not None:
            new_extracted[step["data_key"]] = extracted
        if isinstance(extracted, dict):
            new_extracted.update(extracted)

        result["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        log.step_done(idx, result["duration_ms"], detection_layer)
        _emit_step(state, f"→ {step['action']} '{step['target']}' ({detection_layer}, {result['duration_ms']}ms)")
        _capture_step_screenshot(state, f"{step_tag}_after")

        # Did the page actually change? Computed here (not in screen_observer)
        # because this is the only place with a "before" and "after" signature
        # for the exact step that just ran — a click/navigate that reports
        # success but leaves title+url untouched is a strong signal the action
        # never really registered, even though no exception was raised.
        screen_changed = state.get("screen_changed", False)
        if pre_signature is not None:
            post_signature = _browser_signature(state)
            screen_changed = pre_signature != post_signature
            if not screen_changed:
                log.debug(f"Step {idx} ({step['action']} '{step['target']}'): page title/url unchanged after action")

        return {
            **state,
            "current_step_index": idx + 1,
            "completed_steps": state.get("completed_steps", []) + [result],
            "extracted_data": new_extracted,
            "last_error": "",
            "heal_attempts": 0,
            "current_heal_stage": 0,
            "screen_changed": screen_changed,
            "route_signal": "",
        }

    except Exception as e:
        result["error"] = str(e)
        result["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        log.error(f"Step {idx} failed: {e}")
        _emit_step(state, f"✗ {step['action']} '{step['target']}' failed: {e}", level="warn")
        _capture_step_screenshot(state, f"{step_tag}_failed")

        if step.get("optional"):
            # Skip optional failed steps
            return {
                **state,
                "current_step_index": idx + 1,
                "completed_steps": state.get("completed_steps", []) + [result],
                "last_error": "",
                "route_signal": "",
            }

        return {
            **state,
            "completed_steps": state.get("completed_steps", []) + [result],
            "last_error": str(e),
            "route_signal": "heal",
        }


def _browser_signature(state: AgentState):
    """(title, url) snapshot of the live Playwright page, or None if not a
    browser step / no page available. Used to detect whether a step actually
    changed anything on screen, independent of what the agent itself reports."""
    page = state.get("config", {}).get("_playwright_page")
    if not page:
        return None
    try:
        return (page.title(), page.url)
    except Exception:
        return None


def _emit_step(state: AgentState, message: str, level: str = "step") -> None:
    """Best-effort: forward one line of per-step detail to the run's persisted
    log (and therefore the live console) via the optional config["_step_logger"]
    hook set up by WorkflowExecutor. A no-op when run outside a workflow."""
    logger = state.get("config", {}).get("_step_logger")
    if logger:
        try:
            logger(level, message)
        except Exception:
            pass


def _capture_step_screenshot(state: AgentState, name: str) -> None:
    """Best-effort: persist a PNG of the current screen into this run's
    RunStore via config["_screenshot_saver"] (set by WorkflowExecutor /
    api/main.py's task_runner, mirroring the "_step_logger" hook).

    Previously the only screenshot taken anywhere in a run was a single
    transient one per LangGraph cycle in screen_observer_node, written to an
    OS temp file and never persisted — useful for the self-healer's vision
    LLM call, useless for a human debugging "the bot got stuck on page 3"
    after the fact. Capturing one before AND after every single step, saved
    into the run's own screenshots/ folder, makes every step visually
    replayable from output/runs/<run_id>/ alongside the logs and video.
    Never raises — a failed screenshot must not fail the step itself.
    """
    saver = state.get("config", {}).get("_screenshot_saver")
    if not saver:
        return
    try:
        page = state.get("config", {}).get("_playwright_page")
        if page is not None:
            data = page.screenshot()
        else:
            from framework.vision.screen_capture import capture_full_screen, resize_for_llm
            data = resize_for_llm(capture_full_screen())
        saver(data, name)
    except Exception as e:
        log.debug(f"Step screenshot capture skipped ('{name}'): {e}")


def _framework_action(step: dict, state: AgentState):
    """Handle framework-level actions that operate on variables, not on a live app.

    These actions execute entirely within the framework's state machine — they
    read/write the variable store, loop over data, format strings, emit logs, or
    pause for human review.  They never touch a browser, SAP session, or file
    directly; they only manipulate the shared ``input_data`` dict that every
    downstream step will see via ``$ref:`` and ``{{key}}`` references.

    Returns (success, detection_layer, extracted) to match the _dispatch contract.
    """
    action = step["action"]
    target = step.get("target", "")
    value  = step.get("value", "")
    input_data = state.get("input_data", {})
    config = state.get("config", {})

    # ── set_var ───────────────────────────────────────────────────────────────
    if action == "set_var":
        # target = variable name, value = the (already-substituted) string value
        # Also try to parse as JSON so structured data flows as dict/list
        parsed = value
        try:
            parsed = json.loads(value)
        except Exception:
            pass
        input_data[target] = parsed
        # Reflect into var_store if one is live in config
        vs = config.get("_var_store")
        if vs is not None:
            vs.set(target, parsed)
        log.info(f"set_var '{target}' = {repr(str(parsed)[:120])}")
        return True, "framework", {target: parsed}

    # ── append_to_list ────────────────────────────────────────────────────────
    if action == "append_to_list":
        current = input_data.get(target)
        if not isinstance(current, list):
            current = [] if current is None else [current]
        parsed = value
        try:
            parsed = json.loads(value)
        except Exception:
            pass
        current.append(parsed)
        input_data[target] = current
        vs = config.get("_var_store")
        if vs is not None:
            vs.set(target, current)
        log.info(f"append_to_list '{target}' → now {len(current)} item(s)")
        return True, "framework", {target: current}

    # ── format_str ────────────────────────────────────────────────────────────
    if action == "format_str":
        # target = output variable name, value = already-substituted template
        input_data[target] = value
        vs = config.get("_var_store")
        if vs is not None:
            vs.set(target, value)
        log.info(f"format_str '{target}' = {repr(value[:120])}")
        return True, "framework", {target: value}

    # ── log_msg ───────────────────────────────────────────────────────────────
    if action == "log_msg":
        log.info(f"[workflow log] {value}")
        _emit_step(state, f"ℹ {value}")
        return True, "framework", None

    # ── hitl ──────────────────────────────────────────────────────────────────
    if action == "hitl":
        # Trigger human-in-the-loop pause.  The response variable (target) is
        # set to the human's answer once the session is resumed.
        log.warning(f"HITL required: {value}", hitl=True, reason=value)
        _emit_step(state, f"⏸ HITL — awaiting human input: {value}")
        # Set a placeholder so downstream steps don't error on a missing key
        if target:
            input_data[target] = ""
        raise RuntimeError(f"HITL_REQUIRED: {value}")

    # ── loop_n_times ──────────────────────────────────────────────────────────
    if action == "loop_n_times":
        # target = count (already variable-substituted by workflow/executor.py)
        try:
            count = max(0, int(float(target))) if target else 1
        except (ValueError, TypeError):
            count = 1

        try:
            opts = json.loads(value) if value else {}
        except Exception:
            opts = {}

        sub_steps  = opts.get("steps", [])
        output_var = step.get("data_key", "")
        vs = config.get("_var_store")

        for i in range(count):
            input_data["_loop_index"] = i
            input_data["_loop_index_1"] = i + 1   # 1-based for click_nth_row
            if vs is not None:
                vs.set("_loop_index", i)
                vs.set("_loop_index_1", i + 1)

            for sub in sub_steps:
                if not isinstance(sub, dict) or not sub.get("action"):
                    continue
                sub_app = sub.get("app", state.get("app_type", "browser"))
                try:
                    sub_state = {**state, "input_data": input_data}
                    if sub_app == "framework":
                        ok, _, ext = _framework_action(sub, sub_state)
                    else:
                        ok, _, ext = _dispatch(sub, sub_state)
                    if isinstance(ext, dict):
                        input_data.update(ext)
                        if vs is not None:
                            for k, v_val in ext.items():
                                vs.set(k, v_val)
                except Exception as exc:
                    if not sub.get("optional"):
                        log.warning(f"loop_n_times sub-step failed at iteration {i}: {exc}")
                    break

        if output_var:
            input_data[output_var] = count
            if vs is not None:
                vs.set(output_var, count)

        log.info(f"loop_n_times: {count} iteration(s) completed")
        return True, "framework", {output_var: count} if output_var else None

    # ── for_each_json ─────────────────────────────────────────────────────────
    if action == "for_each_json":
        # target = items variable name (already resolved), value = JSON opts
        # Resolve the actual list from input_data; target may be the raw list
        # (substituted) or a variable name that holds the list.
        items = input_data.get(target)
        if items is None:
            try:
                items = json.loads(target)
            except Exception:
                items = []
        if not isinstance(items, list):
            items = [items] if items else []

        try:
            opts = json.loads(value) if value else {}
        except Exception:
            opts = {}

        item_var   = opts.get("item_var", "current_item")
        sub_steps  = opts.get("steps", [])
        output_var = step.get("data_key", "")
        results    = []

        for i, item in enumerate(items):
            # Make current item available as a variable
            input_data[item_var] = item
            input_data[f"{item_var}_index"] = i
            input_data[f"{item_var}_index_1"] = i + 1   # 1-based for click_nth_row
            vs = config.get("_var_store")
            if vs is not None:
                vs.set(item_var, item)
                vs.set(f"{item_var}_index", i)
                vs.set(f"{item_var}_index_1", i + 1)

            for sub in sub_steps:
                if not isinstance(sub, dict) or not sub.get("action"):
                    continue
                sub_app = sub.get("app", state.get("app_type", "browser"))
                try:
                    sub_state = {**state, "input_data": input_data}
                    if sub_app == "framework":
                        ok, _, ext = _framework_action(sub, sub_state)
                    else:
                        ok, _, ext = _dispatch(sub, sub_state)
                    if isinstance(ext, dict):
                        input_data.update(ext)
                        if vs is not None:
                            for k, v in ext.items():
                                vs.set(k, v)
                except Exception as exc:
                    if not sub.get("optional"):
                        log.warning(f"for_each_json sub-step failed at item {i}: {exc}")
                    break

            results.append(dict(input_data))  # snapshot per iteration (lightweight)

        if output_var:
            input_data[output_var] = results
            vs = config.get("_var_store")
            if vs is not None:
                vs.set(output_var, results)

        log.info(f"for_each_json over '{target}': {len(items)} item(s) processed")
        return True, "framework", {output_var: results} if output_var else None

    # ── wait_seconds ──────────────────────────────────────────────────────────
    if action == "wait_seconds":
        try:
            secs = float(target) if target else float(value) if value else 1.0
        except (ValueError, TypeError):
            secs = 1.0
        time.sleep(max(0.0, secs))
        log.info(f"wait_seconds: paused {secs}s")
        return True, "framework", None

    raise ValueError(f"Unknown framework action: '{action}'")


def _dispatch(step: dict, state: AgentState):
    """Route to the correct agent based on step['app'] or state['app_type']."""
    app = step.get("app", state.get("app_type", "desktop"))
    # The planner prompt advertises agents as "pdf_agent", "sharepoint_agent",
    # etc. (framework/orchestrator/nodes/planner.py's _AVAILABLE_AGENTS), but
    # every branch below matches the short form ("pdf", "sharepoint"). Strip
    # the suffix so either form routes correctly instead of silently falling
    # through to the desktop-automation catch-all.
    if app.endswith("_agent"):
        app = app[: -len("_agent")]
    action = step["action"]
    target = step["target"]
    value = step.get("value", "")
    config = state.get("config", {})
    input_data = state.get("input_data", {})

    # Resolve data references in value.
    # "$ref:name" hands the LIVE python object (list/dict) straight through —
    # needed for bulk payloads like a 250-row extracted table going into
    # excel write_table / db bulk_insert, where a string round-trip would be
    # both wasteful and (see below) lossy.
    # "{{name}}" stringifies for actions that genuinely want a string value;
    # json.dumps is used (not str()) for non-string types so the result is
    # valid JSON — str() on a list/dict produces Python's single-quoted repr,
    # which silently breaks every json.loads() call downstream (Excel
    # append_row/write_range, API post bodies, DB query params, ...).
    if isinstance(value, str) and value.startswith("$ref:"):
        key = value[len("$ref:"):].strip()
        value = input_data.get(key, value)
    elif isinstance(value, str) and value.startswith("{{") and value.endswith("}}"):
        key = value[2:-2].strip()
        resolved = input_data.get(key, value)
        value = json.dumps(resolved) if isinstance(resolved, (dict, list)) else str(resolved)
    elif isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        # Defensive alias for "{{name}}": planner.py's prompt asks the LLM to
        # use only "{{key}}"/"$ref:key", but different providers/models (the
        # framework is multi-provider via .env LLM_PROVIDER) sometimes default
        # to shell/JS-style "${name}" regardless of prompt wording. Resolve it
        # the same way IF the key genuinely exists in input_data; otherwise
        # leave it untouched rather than guessing — a key that was never
        # provided isn't this resolver's problem to invent.
        key = value[2:-1].strip()
        if key in input_data:
            resolved = input_data[key]
            value = json.dumps(resolved) if isinstance(resolved, (dict, list)) else str(resolved)

    if app == "browser":
        return _browser_action(action, target, value, config, state.get("credentials", {}), state)
    elif app == "sap":
        return _sap_action(action, target, value, config)
    elif app == "excel":
        return _excel_action(action, target, value, config)
    elif app == "google_sheets":
        return _google_sheets_action(action, target, value, config)
    elif app == "email":
        return _email_action(action, target, value, config)
    elif app == "api":
        return _api_action(action, target, value, config)
    elif app == "file":
        return _file_action(action, target, value, config)
    elif app == "database":
        return _db_action(action, target, value, config)
    elif app == "pdf":
        return _pdf_action(action, target, value, config)
    elif app == "terminal":
        return _terminal_action(action, target, value, config)
    elif app == "sharepoint":
        return _sharepoint_action(action, target, value, config)
    elif app == "m365":
        return _m365_action(action, target, value, config)
    elif app == "doc_understanding":
        return _doc_understanding_action(action, target, value, config)
    else:
        return _desktop_action(action, target, value, config)


def _execute_for_each_link(step: dict, state: AgentState):
    """Dynamic-count loop: discover however many elements currently match
    step['target'] (1, 3, 100 — whatever is really on the page right now,
    never assumed upfront) and, for each one, open it in a child tab, run a
    freshly LLM-planned micro-flow to extract its data, then return to the
    parent page before moving to the next link.

    This is what makes "click every link on page 3" expressible at all: the
    upfront planner (one LLM call, see planner.py) cannot emit one step per
    link because the count is unknown until this page is actually observed.
    Instead it emits ONE for_each_link step, and the per-link plan is
    generated just-in-time, here, via the same call_planner() multi-provider
    abstraction (.env LLM_PROVIDER) used everywhere else in the framework.

    step['value'] is a JSON object: {"loop_goal": str, "max_iterations": int,
    "data_key": str}. A single iteration's failure is recorded and the loop
    continues to the next link rather than aborting the whole run — with up
    to 100 independently-rendered child pages, one broken link is expected,
    not exceptional.
    """
    import json
    config = state.get("config", {})
    page = config.get("_playwright_page")
    if not page:
        raise RuntimeError("No Playwright page in config['_playwright_page']")

    try:
        opts = json.loads(step.get("value") or "{}")
    except Exception:
        opts = {}
    discover_selector = step["target"]
    loop_goal = opts.get("loop_goal") or "Extract all visible data on this page."
    max_iterations = int(opts.get("max_iterations", 200))
    data_key = step.get("data_key") or opts.get("data_key") or "loop_results"

    from framework.agents.browser_agent import BrowserAgent
    tab_stack = config.setdefault("_tab_stack", [])

    try:
        link_count = min(page.locator(discover_selector).count(), max_iterations)
    except Exception as e:
        raise RuntimeError(f"for_each_link: could not count elements matching '{discover_selector}': {e}")

    if link_count == 0:
        # discover_selector may be plain English (the planner emitted a
        # description, not a CSS selector). Try DOM-only fast resolution on the
        # original and humanized forms to find a real selector that matches the
        # repeating element set, then re-count with that real selector.
        for candidate in (discover_selector, _humanize_selector(discover_selector)):
            if not candidate or candidate.lower() == discover_selector.lower() and candidate != discover_selector:
                continue
            resolved_sel = _resolve_dom_only(page, "click", candidate)
            if resolved_sel and not resolved_sel.startswith("coord:"):
                try:
                    n = page.locator(resolved_sel).count()
                    if n > 0:
                        log.info(f"for_each_link: resolved '{discover_selector}' → '{resolved_sel}' ({n} elements)")
                        discover_selector = resolved_sel
                        link_count = min(n, max_iterations)
                        break
                except Exception:
                    pass
        if link_count == 0:
            # Try button:has-text / a:has-text with humanized text as a direct
            # multi-match strategy (detection engine returns first-match only,
            # but the has-text selector itself matches all occurrences).
            humanized = _humanize_selector(discover_selector)
            if humanized:
                for tpl in (f"button:has-text('{humanized}')", f"a:has-text('{humanized}')"):
                    try:
                        n = page.locator(tpl).count()
                        if n > 0:
                            log.info(f"for_each_link: text-match '{humanized}' → '{tpl}' ({n} elements)")
                            discover_selector = tpl
                            link_count = min(n, max_iterations)
                            break
                    except Exception:
                        pass

    log.info(f"for_each_link: discovered {link_count} link(s) matching '{discover_selector}'")

    results: list = []
    parent_page = page
    for i in range(link_count):
        _emit_step(state, f"▶ for_each_link [{i + 1}/{link_count}] opening child tab for '{discover_selector} >> nth={i}'")
        _capture_step_screenshot(state, f"loop_{i:03d}_open_before")
        agent = BrowserAgent(parent_page, tab_stack=tab_stack)
        open_result = agent.open_in_child_tab(f"{discover_selector} >> nth={i}")
        if not open_result.get("success"):
            _emit_step(state, f"✗ for_each_link [{i + 1}/{link_count}] open failed: {open_result.get('error')}", level="warn")
            results.append({"link_index": i, "success": False, "error": open_result.get("error", "open failed")})
            continue

        child_page = agent.page
        child_state_for_shots = {**state, "config": {**config, "_playwright_page": child_page}}
        _capture_step_screenshot(child_state_for_shots, f"loop_{i:03d}_open_after")
        try:
            from framework.utils.llm import call_planner
            child_steps = call_planner(
                goal=loop_goal,
                app_type="browser",
                context=(
                    f"You are now on a child tab opened from link {i + 1} of {link_count}. "
                    f"Page title: '{child_page.title()}', URL: '{child_page.url}'. "
                    "Extract the requested data only; do not navigate away or close this tab."
                ),
                available_apps=["browser_agent"],
            )
        except Exception as e:
            results.append({"link_index": i, "success": False, "error": f"planning failed: {e}"})
            agent.return_to_parent_tab()
            parent_page = agent.page
            config["_playwright_page"] = parent_page
            continue

        child_config = {**config, "_playwright_page": child_page}
        child_state = {**state, "config": child_config}
        child_extracted: Dict[str, Any] = {}
        iter_success, iter_error = True, ""
        for sub_idx, raw in enumerate(child_steps):
            raw_value = raw.get("value", "")
            sub_step = {
                "action": str(raw.get("action", "extract")), "target": str(raw.get("target", "")),
                "value": json.dumps(raw_value) if isinstance(raw_value, (dict, list)) else str(raw_value or ""),
                "app": "browser", "data_key": str(raw.get("data_key", "")),
            }
            sub_tag = f"loop_{i:03d}_sub_{sub_idx:02d}_{sub_step['action']}"
            _emit_step(child_state, f"▶ for_each_link[{i}] sub-step {sub_step['action']} target='{sub_step['target']}'")
            _capture_step_screenshot(child_state, f"{sub_tag}_before")
            try:
                _sub_success, _layer, sub_extracted = _dispatch(sub_step, child_state)
                if sub_step["data_key"] and sub_extracted is not None:
                    child_extracted[sub_step["data_key"]] = sub_extracted
                elif isinstance(sub_extracted, dict):
                    child_extracted.update(sub_extracted)
                _emit_step(child_state, f"→ for_each_link[{i}] sub-step {sub_step['action']} OK ({_layer})")
                _capture_step_screenshot(child_state, f"{sub_tag}_after")
            except Exception as e:
                iter_success, iter_error = False, str(e)
                _emit_step(child_state, f"✗ for_each_link[{i}] sub-step {sub_step['action']} failed: {e}", level="warn")
                _capture_step_screenshot(child_state, f"{sub_tag}_failed")
                break

        results.append({
            "link_index": i, "success": iter_success, "error": iter_error,
            "url": child_page.url, "data": child_extracted,
        })

        # The child micro-plan may itself have followed further tabs — resolve
        # through whatever child_config now points at, not the page we started on.
        agent.page = child_config.get("_playwright_page", child_page)
        back = agent.return_to_parent_tab()
        if not back.get("success"):
            log.warning(f"for_each_link: failed to return to parent after link {i}: {back.get('error')}")
        parent_page = agent.page
        config["_playwright_page"] = parent_page

    success_count = sum(1 for r in results if r.get("success"))
    log.info(f"for_each_link: completed {success_count}/{link_count} iterations successfully")
    return True, "loop_executor", {data_key: results}


def _resolve_via_detection_engine(page, action: str, target: str) -> Optional[str]:
    """Best-effort: ask the 7-layer ElementDetectionEngine (DOM → UIA → OmniParser →
    Vision LLM → OCR, with a KG-cache fast path) for a selector/coordinate before
    falling back to BrowserAgent's fixed heuristic guess list. Never raises — a
    miss or exception here simply means "use the original target unchanged",
    so wiring this in carries no regression risk over the previous behavior."""
    # The startswith() prefixes catch selectors like "#id" or "[attr=x]" that
    # open with the special character, but miss tag-qualified CSS selectors
    # like "input[name='user-name']" or "button[data-test='login-button']" —
    # square brackets essentially never appear in a plain-English target
    # ("username", "login button"), so treat any bracket pair as a concrete-
    # selector signal too. Without this, an already-exact selector the planner
    # emitted gets routed through the full 7-layer detection cascade anyway,
    # which can land on the (much less reliable) Vision LLM/OCR layers.
    if not target or target.startswith(("coord:", "//", "xpath=", "#", ".", "[", "text=", "role=")) or ":has-text(" in target or ("[" in target and "]" in target):
        return None  # already a concrete selector/coord; nothing for the engine to add
    try:
        from framework.detection.engine import ElementDetectionEngine
        from framework.core.context import AppContext, AppType, BrowserContext
        ctx = AppContext(app_type=AppType.BROWSER, browser=BrowserContext(url=page.url, page_object=page))
        el = ElementDetectionEngine().find(target, action, ctx)
        if el.css_selector:
            return el.css_selector
        if el.bbox:
            x, y = el.click_point()
            return f"coord:{x},{y}"
    except Exception as e:
        log.debug(f"Detection engine miss for '{target}': {e}")
    return None


# Trailing words that describe an element's ROLE rather than its visible text
# (e.g. ".add-to-cart-button" really means a thing whose text is "add to
# cart"). Stripped so the humanized phrase matches real button/link text via
# Playwright's :has-text()/get_by_role(name=...) substring matching.
_STRUCTURAL_SUFFIX_WORDS = {"button", "btn", "field", "input", "box", "icon", "link", "label", "element"}


def _humanize_selector(selector: str) -> str:
    """Best-effort: turn a CSS-selector-shaped GUESS (e.g. a planner-invented
    class like ".add-to-cart-button") or a planner quantifier phrase (e.g.
    "Add to cart button for each product") into a plain-English phrase the
    detection engine's text/semantic strategies can match against the page's
    actual visible labels."""
    # "for each/all <X>" and "for every <X>" are bulk-operation quantifiers
    # meaning "apply to all matching elements" — strip them so the remaining
    # phrase describes the actual element to locate.
    text = re.sub(r"\s+for\s+(each|all|every)\s+\S.*$", "", selector, flags=re.IGNORECASE)
    text = re.sub(r"\[[^\]]*\]", " ", text)   # drop [attr=val] qualifiers
    text = re.sub(r"[.#\-_'\"\[\]=:>~+]+", " ", text)
    words = [w for w in text.split() if w]
    while words and words[-1].lower() in _STRUCTURAL_SUFFIX_WORDS:
        words.pop()
    return " ".join(words)


def _resolve_dom_only(page, action: str, target: str) -> Optional[str]:
    """DOM layer only — no OmniParser / Vision / OCR. Returns in <1s.
    Used as a fast pre-check before committing to the full 7-layer cascade."""
    if not target or target.startswith(("coord:", "//", "xpath=", "#", ".", "[", "text=", "role=")) or ":has-text(" in target or ("[" in target and "]" in target):
        return None
    try:
        from framework.detection.layer_dom import DOMLayer
        from framework.core.context import AppContext, AppType, BrowserContext
        ctx = AppContext(app_type=AppType.BROWSER, browser=BrowserContext(url=page.url, page_object=page))
        el = DOMLayer().find(target, action, ctx)
        if el:
            if el.css_selector:
                return el.css_selector
            if el.bbox:
                x, y = el.click_point()
                return f"coord:{x},{y}"
    except Exception as e:
        log.debug(f"DOM-only fast check miss for '{target}': {e}")
    return None


def _a11y_to_text(node: dict, max_chars: int = 3000, _depth: int = 0) -> str:
    """Flatten Playwright accessibility snapshot to compact text for Vision LLM context.

    Produces lines like:
      [button] Login
      [textbox] Username = standard_user
    Depth-indented so the model understands hierarchy without verbose JSON.
    Mirrors the same helper in layer_vision.py — kept here to avoid import
    cycles (executor.py must not import from detection layers at module level)."""
    if not isinstance(node, dict):
        return ""
    role = node.get("role", "")
    name = node.get("name", "")
    value = node.get("value", "")
    parts: list = []
    if role and name:
        line = f"{'  ' * _depth}[{role}] {name}"
        if value:
            line += f" = {value}"
        parts.append(line)
    for child in (node.get("children") or []):
        child_text = _a11y_to_text(child, max_chars, _depth + 1)
        if child_text:
            parts.append(child_text)
    result = "\n".join(parts)
    return result[:max_chars]


def _resolve_via_vision_llm_direct(
    page, action: str, target: str, humanized: str = ""
) -> Optional[str]:
    """Stage 1.5 — Vision-first element resolution: screenshot + A11Y snapshot → Vision LLM.

    Inspired by UFO² dual observation (UIA tree + OmniParser visual grounding)
    and Claude Computer Use.  For any NL target that DOM misses, the Vision
    LLM acts like a human engineer: looks at the screen, reads the semantic
    structure, and identifies the element by name/role/position.

    Runs BEFORE OmniParser so that a named element ("Add to Cart button",
    "Username field") resolves in ~2s via one LLM vision call instead of
    waiting ~5-10s for OmniParser + a second LLM call.

    Returns:
        "coord:x,y"  — when Vision LLM confidence ≥ 0.7
        CSS selector  — when Vision LLM suggests one AND it actually resolves
        None          — on any miss or exception (falls through to Stage 2)
    """
    search_target = humanized if humanized else target
    if not search_target or search_target.startswith(
        ("coord:", "//", "xpath=", "#", ".", "[", "text=", "role=")
    ):
        return None
    if ":has-text(" in search_target or ("[" in search_target and "]" in search_target):
        return None

    import os
    import tempfile as _tf

    try:
        from framework.vision.vision_llm import locate_element_dual_obs

        # Viewport screenshot — same coordinate space as page.mouse.click(x,y)
        data = page.screenshot()
        tmp = _tf.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.write(data)
        tmp.close()

        # Build accessibility snapshot for semantic context (the "second eye")
        dom_snapshot = ""
        try:
            a11y = page.accessibility.snapshot()
            if a11y:
                dom_snapshot = _a11y_to_text(a11y)
        except Exception:
            pass

        result = locate_element_dual_obs(
            screenshot_path=tmp.name,
            target=search_target,
            action=action,
            dom_snapshot=dom_snapshot,
            page_url=page.url,
        )

        try:
            os.unlink(tmp.name)
        except Exception:
            pass

        if not result or not result.get("found"):
            return None

        confidence = result.get("confidence", 0.0)

        # High confidence → use Vision coordinates directly
        if confidence >= 0.7:
            x, y = result.get("x", 0), result.get("y", 0)
            log.debug(
                f"Vision-direct found '{search_target}' at ({x},{y}) "
                f"conf={confidence:.2f}"
            )
            return f"coord:{x},{y}"

        # Medium confidence → accept suggested CSS selector if it resolves live
        if confidence >= 0.5:
            suggested = (result.get("suggested_selector") or "").strip()
            if suggested:
                try:
                    if page.locator(suggested).count() > 0:
                        log.debug(
                            f"Vision-direct '{search_target}' → suggested selector "
                            f"'{suggested}' (conf={confidence:.2f})"
                        )
                        return suggested
                except Exception:
                    pass

    except Exception as e:
        log.debug(f"Vision-direct stage skipped for '{target}': {e}")

    return None


def _resolve_element_target(page, action: str, target: str) -> Optional[str]:
    """Three-stage resolution — eliminates the 30-70s performance trap:

    Stage 1 (fast, <1s): DOM-only — tries original target, then humanized.
    Stage 1.5 (vision-first, ~2s): Screenshot + accessibility tree → Vision LLM.
      Inspired by UFO²/Claude Computer Use dual-observation approach: the model
      looks at the screen (visual) AND reads the semantic tree (structural) to
      locate the element the way a human engineer would.  Runs BEFORE the heavy
      OmniParser pipeline so common NL targets ("Login button", "Username field")
      resolve in 2-3s total rather than 10-15s.
    Stage 2 (full cascade, up to ~10s): OmniParser + Vision LLM fallback via the
      7-layer ElementDetectionEngine for canvas UIs, overlays, etc.

    Most steps resolve in Stage 1 (<1s). NL targets that DOM can't find use
    Stage 1.5 (~2s). Stage 2 is the last resort for complex/hidden elements.

    IMPORTANT: concrete CSS selectors / coordinates already understood by
    Playwright (#id, .class, [attr], coord:x,y, //xpath, text=, role=) are
    returned as-is by the browser agent's _locate() — no pre-resolution needed.
    Returning None here tells the caller to use the target string directly."""
    # Short-circuit for concrete selectors — skips all 3 stages so a CSS-
    # selector step never wastes time in Vision LLM or OmniParser.
    if not target or target.startswith(
        ("coord:", "//", "xpath=", "#", ".", "[", "text=", "role=")
    ) or ":has-text(" in target or ("[" in target and "]" in target):
        return None

    humanized = _humanize_selector(target)
    is_different = humanized and humanized.lower() != target.lower()

    # Stage 1: DOM-only, original then humanized (fast, <1s each)
    resolved = _resolve_dom_only(page, action, target)
    if resolved:
        return resolved
    if is_different:
        resolved = _resolve_dom_only(page, action, humanized)
        if resolved:
            return resolved

    # Stage 1.5: Vision LLM with dual observation (UFO²-style: screenshot + A11Y)
    # Human-like visual understanding before the heavy OmniParser cascade.
    resolved = _resolve_via_vision_llm_direct(
        page, action, target, humanized if is_different else ""
    )
    if resolved:
        return resolved

    # Stage 2: Full cascade, original then humanized (OmniParser → Vision LLM)
    resolved = _resolve_via_detection_engine(page, action, target)
    if resolved:
        return resolved
    if is_different:
        resolved = _resolve_via_detection_engine(page, action, humanized)
        if resolved:
            return resolved

    return None


def _evaluate_branch_inline(target: str, value: str, config: dict, state: dict = None):
    """Evaluate an if_branch condition and run the appropriate sub-steps inline.

    target    — the selector OR already-substituted variable value to test
    value     — JSON: {"condition", "yes_steps", "no_steps", optionally "match"}
    state     — full agent state (for variable_* conditions that need input_data)

    Supports two classes of conditions:
    • DOM/page conditions (handled by BrowserAgent.condition_met):
        element_exists, element_visible, element_not_exists, element_not_visible,
        url_contains, url_matches, text_contains
    • Variable conditions (handled here, no browser needed):
        variable_equals, variable_not_equals, variable_contains,
        variable_not_contains, variable_not_empty, variable_empty,
        variable_matches (regex), variable_greater_than, variable_less_than
    """
    import re as _re
    page = config.get("_playwright_page")
    try:
        opts = json.loads(value) if value else {}
    except Exception:
        opts = {}

    condition   = opts.get("condition", "element_exists")
    match_val   = str(opts.get("match", ""))
    branch_taken = True

    if condition.startswith("variable_"):
        # Variable conditions work purely on the already-substituted target string.
        # 'target' has been substituted by _steps_to_plan before being stored in the
        # plan, so it already holds the runtime value of the variable (e.g. "KGP
        # TELECOMMUNICATIONS INC" instead of "{supplier_name}").
        t = str(target).strip()
        m = match_val.strip()
        if condition == "variable_equals":
            branch_taken = t == m
        elif condition == "variable_not_equals":
            branch_taken = t != m
        elif condition == "variable_contains":
            branch_taken = m.lower() in t.lower()
        elif condition == "variable_not_contains":
            branch_taken = m.lower() not in t.lower()
        elif condition == "variable_not_empty":
            branch_taken = bool(t)
        elif condition == "variable_empty":
            branch_taken = not bool(t)
        elif condition == "variable_matches":
            try:
                branch_taken = bool(_re.search(m, t))
            except Exception:
                branch_taken = False
        elif condition == "variable_greater_than":
            try:
                branch_taken = float(t) > float(m)
            except Exception:
                branch_taken = False
        elif condition == "variable_less_than":
            try:
                branch_taken = float(t) < float(m)
            except Exception:
                branch_taken = False
        else:
            branch_taken = True  # unknown variable condition → optimistic
    elif page:
        try:
            from framework.agents.browser_agent import BrowserAgent
            tab_stack = config.setdefault("_tab_stack", [])
            agent = BrowserAgent(page, tab_stack=tab_stack)
            branch_taken = agent.condition_met(condition, target)
        except Exception:
            pass

    sub_steps = opts.get("yes_steps" if branch_taken else "no_steps", [])
    log.info(
        f"Branch '{condition}' on '{target[:60]}': "
        f"{'YES' if branch_taken else 'NO'} → {len(sub_steps)} sub-step(s)"
    )
    for sub in sub_steps:
        if not isinstance(sub, dict) or not sub.get("action"):
            continue
        try:
            sub_app = sub.get("app", "browser")
            if sub_app == "framework":
                _framework_action(sub, state or {})
            else:
                _browser_action(sub["action"], sub.get("target", ""), sub.get("value", ""), config)
        except Exception as exc:
            log.debug(f"Branch sub-step '{sub.get('action')} {sub.get('target')}' failed (non-fatal): {exc}")

    return True, "branch_eval", None


def _browser_action(action, target, value, config, credentials=None, state=None):
    page = config.get("_playwright_page")
    if not page:
        raise RuntimeError("No Playwright page in config['_playwright_page']")
    action = _BROWSER_ACTION_ALIASES.get(action, action)

    # if_branch steps converted by workflow/executor.py arrive here as "branch"
    # actions carrying the condition + serialised sub-steps in `value`.
    if action == "branch":
        return _evaluate_branch_inline(target, value, config, state)

    # A planner LLM sometimes opens a page's plan with a reflexive "navigate"
    # step even when the goal never gave it a URL (e.g. a goal that continues
    # in the same browser session right after a previous page, like "Add
    # products to cart") — it has nothing to put in target, so it leaves it
    # blank. Playwright then hard-errors on page.goto("") ("Cannot navigate
    # to invalid URL"), and since the step itself never changes, every
    # self-heal retry fails identically until all attempts are exhausted and
    # the run escalates to a human for something that was never actionable.
    # The page is already open and on the right screen in this scenario, so
    # treat a target-less navigate as a no-op instead of a hard failure.
    if action == "navigate" and not (target or "").strip():
        log.warning("navigate step had an empty target — skipping as a no-op (page is presumably already correct)")
        return True, "skipped", None

    from framework.agents.browser_agent import BrowserAgent
    # Same list object every step (config is shared by reference across the
    # whole run) so a push in one step's open_in_child_tab is still on the
    # stack when a later step's return_to_parent_tab runs.
    tab_stack = config.setdefault("_tab_stack", [])
    agent = BrowserAgent(page, tab_stack=tab_stack)
    agent.credentials = credentials or {}

    exec_target = target
    detection_layer = "dom"
    if action in _ELEMENT_ACTIONS:
        # Two-stage resolution: DOM-only fast check first (<1s), then full
        # 7-layer cascade only if DOM misses. Also tries the humanized form
        # ("username input field" → "username") in each stage, so a planner
        # that emits a descriptive English phrase rather than a real selector
        # resolves instantly instead of burning 30-40s on a bad locator.
        resolved = _resolve_element_target(page, action, target)
        if resolved:
            exec_target = resolved
            detection_layer = "detection_engine"
            log.debug(f"Pre-resolved '{target}' → '{resolved}'")

    result = agent.execute(action, exec_target, value)

    if not result.get("success") and action in _ELEMENT_ACTIONS:
        # A stacked cookie banner / modal may be blocking the interaction.
        # Clear known popups once and retry before escalating to self-heal.
        try:
            from framework.scenarios.popup_handler import dismiss_dom_popups
            if dismiss_dom_popups(page):
                result = agent.execute(action, exec_target, value)
        except Exception as e:
            log.debug(f"Popup-clear retry skipped: {e}")

    if not result.get("success") and action in _ELEMENT_ACTIONS and exec_target == target:
        # exec_target was NOT improved by pre-resolution (target was concrete-
        # selector shaped, e.g. ".add-to-cart-button", and _resolve_dom_only
        # returns None for those). The selector is probably a wrong guess —
        # humanize it and let the detection engine try the real page content.
        humanized = _humanize_selector(target)
        if humanized and humanized.lower() != target.lower():
            fallback_target = _resolve_element_target(page, action, humanized)
            if not fallback_target:
                fallback_target = _resolve_via_detection_engine(page, action, humanized)
            if fallback_target:
                fallback_result = agent.execute(action, fallback_target, value)
                if fallback_result.get("success"):
                    log.info(f"Selector '{target}' not found — recovered via detection engine as '{fallback_target}' (humanized: '{humanized}')")
                    result = fallback_result
                    exec_target = fallback_target
                    detection_layer = "detection_engine_fallback"

    if action in _TAB_SWITCH_ACTIONS and agent.page is not page:
        # Persist the tab switch forward: config is shared by reference across
        # every step in this run, so later steps must execute against the new tab.
        config["_playwright_page"] = agent.page

    if not result.get("success"):
        # Previously this only raised for _ELEMENT_ACTIONS, so a failed
        # navigate/wait/extract/etc. — or an action name the agent didn't
        # recognize at all (e.g. a planner synonym that slipped past the
        # alias map above) — was silently treated as a completed step: the
        # browser never actually did anything, but the run reported success.
        # Any failure must surface so it can self-heal or fail the run loudly.
        from framework.core.exceptions import ElementInteractionError
        raise ElementInteractionError(target, action, result.get("error", "unknown failure"))

    return result.get("success", True), detection_layer, result.get("extracted")


def _raise_if_failed(result: dict, action: str, target: str) -> None:
    # Mirrors _browser_action's failure gate above. Every non-browser agent's
    # execute() returns {"success": False, "error": ...} on failure instead of
    # raising, and executor_node's happy-path only reacts to raised exceptions
    # — so without this, a broken Excel write, a bad SQL query, or a
    # misconfigured SharePoint/M365 client silently "completes" the step and
    # the run reports success having done nothing.
    if not result.get("success", True):
        from framework.core.exceptions import ElementInteractionError
        raise ElementInteractionError(target, action, result.get("error", "unknown failure"))


def _sap_action(action, target, value, config):
    from framework.agents.sap_agent import SAPAgent
    session = config.get("_sap_session")
    agent = SAPAgent(session)
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "sap_scripting", result.get("extracted")


# Read-only Excel actions never change file_path's contents — archiving after
# these would just re-copy an unchanged file on every read. Every action NOT
# in this set is treated as a write and triggers archiving.
_EXCEL_READONLY_ACTIONS = {"read_range", "read_cell", "get_last_row", "filter_range", "get_sheet_names", "filter", "get_sheets"}


def _archive_export_artifact(file_path: str, config: dict) -> None:
    """Best-effort: copy a freshly-written export file (Excel workbook, or a
    Google-Sheets local snapshot from export_local) into this run's
    output/runs/<run_id>/artifacts/ folder and the current OS user's
    Downloads folder.

    Deterministic and framework-driven — mirrors the existing auto-screenshot
    pattern in RunStore — rather than relying on the planner LLM to author a
    path-aware copy step. Producing the audit artifact in the run directory
    and getting it into the user's hands are operational concerns the
    framework must guarantee on every run, not business logic the goal/plan
    should need to know about. Never raises — a failed copy must not fail an
    otherwise-successful export.
    """
    try:
        src = Path(file_path)
        if not src.exists():
            return

        run_dir = config.get("_run_dir")
        if run_dir:
            artifacts_dir = Path(run_dir) / "artifacts"
            artifacts_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, artifacts_dir / src.name)

        from framework.utils.downloads import resolve_downloads_dir
        downloads_dir = Path(resolve_downloads_dir())
        downloads_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, downloads_dir / src.name)
    except Exception as e:
        log.warning(f"Failed to archive export artifact '{file_path}': {e}")


def _excel_action(action, target, value, config):
    from framework.agents.excel_agent import ExcelAgent
    file_path = config.get("excel_file", "")
    agent = ExcelAgent(file_path)
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    if file_path and action not in _EXCEL_READONLY_ACTIONS:
        _archive_export_artifact(file_path, config)
    return result.get("success", True), "native_api", result.get("extracted")


def _google_sheets_action(action, target, value, config):
    from framework.agents.google_sheets_agent import GoogleSheetsAgent
    agent = GoogleSheetsAgent(
        spreadsheet_id=config.get("spreadsheet_id", ""),
        spreadsheet_url=config.get("spreadsheet_url", ""),
    )
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    if action == "export_local" and isinstance(result.get("extracted"), str):
        _archive_export_artifact(result["extracted"], config)
    return result.get("success", True), "native_api", result.get("extracted")


def _email_action(action, target, value, config):
    from framework.agents.email_agent import EmailAgent
    agent = EmailAgent(config)
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _api_action(action, target, value, config):
    from framework.agents.api_agent import APIAgent
    # config used to be passed whole, positionally, as base_url — a dict
    # landing in a `str` parameter that immediately does .rstrip("/") on it,
    # guaranteed AttributeError on the very first call. Pull out the fields
    # APIAgent's constructor actually accepts instead.
    agent = APIAgent(base_url=config.get("base_url", ""), headers=config.get("headers"))
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _file_action(action, target, value, config):
    from framework.agents.file_agent import FileAgent
    agent = FileAgent()
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _db_action(action, target, value, config):
    from framework.agents.database_agent import DatabaseAgent
    agent = DatabaseAgent(config.get("db_url", ""))
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _pdf_action(action, target, value, config):
    from framework.agents.pdf_agent import PDFAgent
    agent = PDFAgent(config.get("pdf_file", config.get("file_path", "")))
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _terminal_action(action, target, value, config):
    from framework.agents.terminal_agent import TerminalAgent
    agent = TerminalAgent(config.get("ssh_config"), config.get("working_dir", ""))
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _sharepoint_action(action, target, value, config):
    from framework.agents.sharepoint_agent import SharePointAgent
    agent = SharePointAgent(config)
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _m365_action(action, target, value, config):
    from framework.agents.m365_agent import M365Agent
    agent = M365Agent(config)
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


def _doc_understanding_action(action, target, value, config):
    from framework.agents.doc_understanding import DocUnderstandingAgent
    agent = DocUnderstandingAgent()
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), "native_api", result.get("extracted")


_DESKTOP_ELEMENT_ACTIONS = {"click", "double_click", "right_click", "type", "set_text", "check", "focus"}


def _resolve_via_detection_engine_desktop(action: str, target: str):
    """Best-effort KG-cached lookup for desktop targets (UIA -> OmniParser -> Vision LLM -> OCR).
    Returns (x, y) screen coords on a hit, or None on any miss/exception (falls back unchanged)."""
    if not target:
        return None
    try:
        from framework.detection.engine import ElementDetectionEngine
        from framework.core.context import AppContext, AppType, WindowInfo
        title = ""
        try:
            import win32gui
            title = win32gui.GetWindowText(win32gui.GetForegroundWindow())
        except Exception:
            pass
        ctx = AppContext(app_type=AppType.DESKTOP, window=WindowInfo(title=title))
        el = ElementDetectionEngine().find(target, action, ctx)
        if el.bbox:
            return el.click_point()
    except Exception as e:
        log.debug(f"Desktop detection engine miss for '{target}': {e}")
    return None


def _desktop_action(action, target, value, config):
    from framework.agents.desktop_agent import DesktopAgent
    agent = DesktopAgent()
    if action in _DESKTOP_ELEMENT_ACTIONS:
        coords = _resolve_via_detection_engine_desktop(action, target)
        if coords:
            result = agent.execute_at_coords(action, coords[0], coords[1], value)
            if result.get("success"):
                return True, result.get("layer", "detection_engine"), result.get("extracted")
            # else: coordinate-based attempt failed — fall through and retry
            # via the agent's own target-based execute() rather than silently
            # accepting the failed coordinate result (previous behavior
            # dropped it entirely whether it succeeded or not).
    result = agent.execute(action, target, value)
    _raise_if_failed(result, action, target)
    return result.get("success", True), result.get("layer", "uia"), result.get("extracted")
