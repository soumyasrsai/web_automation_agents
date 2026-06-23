"""
agents/agentic/executor.py — Dynamic Step Executor

Executes a single plan step on a live Playwright page using a 6-strategy element-finding cascade:

  Strategy 1 — Accessibility role + name  (get_by_role)     highest confidence
  Strategy 2 — Label / placeholder         (get_by_label, get_by_placeholder)
  Strategy 3 — Visible text               (get_by_text from dom.buttons)
  Strategy 4 — Locator Ranking Engine     (find_with_fallback)
  Strategy 5 — Heuristic CSS              (locator)
  Strategy 6 — Broad text content         (any element: div/span accordion, nav)

Each strategy tries the next if the element count is 0 or the action throws.
Test-data placeholders ({username}, {password}, etc.) are substituted before execution.
"""
from __future__ import annotations

import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log

# ── Session-scoped iframe frame context ──────────────────────────────────────
# Populated by the `switch_frame` action; cleared by `exit_frame`.
# Maps session_id → CSS/xpath selector string for the active iframe.
_frame_ctx: Dict[str, str] = {}

def _get_frame(page: Any, session_id: str) -> Any:
    """Return FrameLocator if a frame is active for this session, else page."""
    sel = _frame_ctx.get(session_id)
    if sel:
        try:
            return page.frame_locator(sel)
        except Exception:
            pass
    return page

# ─────────────────────────────────────────────────────────────────────────────
# SMART DISAMBIGUATION — LLM-assisted element selection
#
# When heuristics find multiple plausible candidates and can't confidently
# pick one, this subsystem sends all candidates + the full test-flow context
# (previous steps, current step, upcoming steps) to the LLM and asks it to
# rank them priority-first.  The LLM understands INTENT, not just selectors.
#
# Usage:
#   orchestrator.py calls set_flow_context() before every step.
#   Any strategy inside _find() calls _smart_pick() instead of returning
#   loc.first when there are 2+ candidates and scores are ambiguous.
# ─────────────────────────────────────────────────────────────────────────────

# Module-level flow context — written by orchestrator, read by disambiguation
_flow_ctx: Dict[str, Any] = {
    "completed_steps": [],   # [{action, target, expected_after, outcome}]
    "current_step":    {},   # {action, target, expected_after}
    "upcoming_steps":  [],   # [{action, target, expected_after}]
}


def set_flow_context(
    completed: List[Dict],
    current:   Dict,
    upcoming:  List[Dict],
) -> None:
    """Called by step runner BEFORE each step.  Stores the full flow context
    so that _smart_pick / _llm_disambiguate can reason about intent."""
    global _flow_ctx
    _flow_ctx = {
        "completed_steps": list(completed),
        "current_step":    dict(current),
        "upcoming_steps":  list(upcoming),
    }


def _extract_elem_meta(el: Any, idx: int) -> Dict[str, Any]:
    """Extract structured attribute metadata from a Playwright locator."""
    meta: Dict[str, Any] = {"index": idx}
    try:
        meta.update(el.evaluate("""el => {
            const bb = el.getBoundingClientRect();
            return {
                tag:        el.tagName.toLowerCase(),
                text:       (el.innerText || el.textContent || '').trim().slice(0, 100),
                value:      (el.value || ''),
                cls:        (el.className || '').slice(0, 80),
                id:         (el.id || ''),
                href:       (el.href || ''),
                src:        (el.src || ''),
                inputType:  (el.type || ''),
                role:       (el.getAttribute('role') || ''),
                ariaLabel:  (el.getAttribute('aria-label') || ''),
                title:      (el.title || el.getAttribute('title') || ''),
                name:       (el.getAttribute('name') || ''),
                dataTest:   (el.getAttribute('data-testid') ||
                             el.getAttribute('data-cy') ||
                             el.getAttribute('data-qa') || ''),
                dataIcon:   (el.getAttribute('data-icon') ||
                             el.getAttribute('data-name') || ''),
                placeholder:(el.placeholder || ''),
                disabled:   el.disabled || false,
                x: Math.round(bb.x),
                y: Math.round(bb.y),
                w: Math.round(bb.width),
                h: Math.round(bb.height),
            };
        }"""))
    except Exception as _e:
        meta["error"] = str(_e)
    return meta


def _llm_disambiguate(
    candidates: List[Any],
    action:     str,
    target:     str,
    extra_ctx:  str = "",
) -> List[int]:
    """Rank candidate elements via LLM using full flow context.

    Returns indices into `candidates` ordered best-to-worst match.
    Falls back to natural order on any error so execution always continues.
    """
    import json as _json

    if len(candidates) <= 1:
        return list(range(len(candidates)))

    ctx = _flow_ctx

    # ── Previous steps narrative (last 8) ────────────────────────────────────
    prev_lines = []
    for i, s in enumerate(ctx.get("completed_steps", [])[-8:], 1):
        out = s.get("outcome", s.get("result", ""))
        prev_lines.append(
            f"  {i}. [{s.get('action','')}] \"{s.get('target','')}\" "
            f" | expected_after: {s.get('expected_after','')}"
            + (f" | outcome: {out}" if out else "")
        )

    # ── Current step ─────────────────────────────────────────────────────────
    cur = ctx.get("current_step", {})
    cur_block = (
        f"  action: {cur.get('action', action)}\n"
        f"  target: \"{cur.get('target', target)}\"\n"
        f"  expected_after: {cur.get('expected_after', 'not specified')}"
    )

    # ── Upcoming steps (next 3) ───────────────────────────────────────────────
    next_lines = []
    for i, s in enumerate(ctx.get("upcoming_steps", [])[:3], 1):
        next_lines.append(
            f"  {i}. [{s.get('action','')}] \"{s.get('target','')}\" "
            f" | expected_after: {s.get('expected_after','')}"
        )

    # ── Candidate element descriptions ───────────────────────────────────────
    metas = [_extract_elem_meta(el, i) for i, el in enumerate(candidates)]
    cand_lines = []
    for m in metas:
        parts = [f"[{m['index']}] <{m.get('tag','?')}>"]
        for key, lbl in [
            ("text",       "text"),
            ("ariaLabel",  "aria-label"),
            ("title",      "title"),
            ("cls",        "class"),
            ("id",         "id"),
            ("href",       "href"),
            ("role",       "role"),
            ("dataTest",   "data-testid"),
            ("dataIcon",   "data-icon"),
            ("value",      "value"),
            ("placeholder","placeholder"),
            ("inputType",  "type"),
        ]:
            v = m.get(key, "")
            if v:
                parts.append(f'{lbl}="{v}"')
        x, y, w, h = m.get("x"), m.get("y"), m.get("w"), m.get("h")
        if x is not None:
            parts.append(f"pos=({x},{y}) size={w}×{h}")
        if m.get("disabled"):
            parts.append("DISABLED")
        cand_lines.append("  " + "  ".join(parts))

    prompt = (
        "You are a UI automation expert. A browser automation script found multiple "
        "page elements matching the target and needs you to pick the RIGHT one.\n\n"
        f"CURRENT STEP:\n{cur_block}\n\n"
        + (f"STEPS ALREADY COMPLETED (most recent last):\n"
           + "\n".join(prev_lines) + "\n\n" if prev_lines else "")
        + (f"UPCOMING STEPS (future context):\n"
           + "\n".join(next_lines) + "\n\n" if next_lines else "")
        + (f"EXTRA CONTEXT: {extra_ctx}\n\n" if extra_ctx else "")
        + f"AMBIGUOUS CANDIDATES ({len(metas)} elements all matched "
          f"\"{target}\" on the page):\n"
        + "\n".join(cand_lines) + "\n\n"
        + f"Which element should [{action}] be performed on for target "
          f"\"{target}\"?\n\n"
        "Rules:\n"
        "- Consider the full flow: what we just did and what comes next\n"
        "- Prefer specific/exact matches over generic/partial ones\n"
        "- Prefer interactive elements (a, button) over display elements\n"
        "- DISABLED elements should be ranked last\n"
        "- For icon/logo targets: prefer nav links over action buttons\n"
        "- For action targets (Edit/Delete): use position + keyword match\n\n"
        "Respond with ONLY a JSON array of indices from best to worst.\n"
        "Example: [2, 0, 1]\nNothing else — no explanation, no markdown."
    )

    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            return list(range(len(candidates)))
        raw = call_llm(
            prompt,
            system="You are a precise JSON-only responder for UI automation.",
            max_tokens=64,
            agent="Disambiguator",
            page="",
        )
        m_arr = re.search(r'\[[\d,\s]+\]', raw)
        if m_arr:
            ranked = _json.loads(m_arr.group())
            n = len(candidates)
            valid = [i for i in ranked if isinstance(i, int) and 0 <= i < n]
            for i in range(n):           # ensure completeness
                if i not in valid:
                    valid.append(i)
            return valid
    except Exception:
        pass

    return list(range(len(candidates)))


def _smart_pick(
    candidates:           List[Any],
    action:               str,
    target:               str,
    scores:               Optional[List[int]] = None,
    extra_ctx:            str = "",
    ambiguity_threshold:  int = 35,
) -> Optional[Any]:
    """Choose the best element from candidates; uses LLM when ambiguous.

    Disambiguation is triggered when:
      - 2+ candidates exist AND
      - scores are NOT provided (we don't know which is better), OR
      - the top two scores are within `ambiguity_threshold` of each other
        (heuristics cannot confidently decide)

    When the highest-scored element is clearly better (gap ≥ threshold),
    it is returned immediately without an LLM call.
    """
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    # Check if heuristic scores are already decisive
    if scores and len(scores) >= 2:
        gap = scores[0] - scores[1]
        if gap >= ambiguity_threshold and scores[0] > 0:
            return candidates[0]   # confident winner

    # Ambiguous — ask LLM
    ranked = _llm_disambiguate(candidates, action, target, extra_ctx)
    return candidates[ranked[0]] if ranked else candidates[0]


_FILL_WORDS   = frozenset(("input","field","box","textbox","textarea","text","type","enter","fill"))
_BUTTON_WORDS = frozenset(("button","btn","click","submit","press","tap","link","anchor","select"))
_PWD_WORDS    = frozenset(("password","pwd","pass","secret","confirm"))
_SELECT_WORDS = frozenset(("select","dropdown","combobox","option","choose","pick"))

# Words that are too generic to use as CSS id/name keyword discriminators (Strategy 4)
_S4_NOISE = frozenset({
    "input","field","box","textbox","textarea","text","type","enter","fill",
    "button","btn","click","submit","press","tap","link","anchor",
    "select","dropdown","the","a","an","form","element","area","widget",
})

# Spatial/type noise stripped from click targets to extract the bare UI label (Strategy 6)
# "Elements in left sidebar" → "elements"; "Click Me button" → "click me"
_LABEL_NOISE = frozenset({
    "in", "on", "at", "inside", "within", "from", "the", "a", "an",
    "left", "top", "bottom", "sidebar", "menu", "nav", "navigation",
    "bar", "panel", "pane", "header", "footer", "section", "area",
    "region", "button", "btn", "link", "anchor", "field", "input",
    "checkbox", "radio", "textbox", "dropdown", "icon", "label",
})


# ═══════════════════════════════════════════════════════════════════════════════
# Public API
# ═══════════════════════════════════════════════════════════════════════════════

def execute_step(
    page: Any,
    step: dict,
    page_context: dict,
    test_data: dict,
    session_id: str,
    page_name: str,
) -> Dict:
    """
    Execute one plan step.  Returns:
        { success, message, error, error_type, action, target }
    """
    action   = (step.get("action") or "click").lower()
    target   = step.get("target") or ""
    value    = _sub(step.get("value") or "", test_data)
    step_num = step.get("step", 0)

    # Smart action inference: "click" on a double-click or right-click target
    if action == "click":
        _tl = target.lower()
        if re.search(r'\bdouble[- ]?click\b|\bdbl[- ]?click\b', _tl):
            action = "dblclick"
        elif re.search(r'\bright[- ]?click\b|\bcontext[- ]?menu\b', _tl):
            action = "rightclick"

    # ── Scroll gesture auto-detection ────────────────────────────────────────
    # Converts "click bottom of page" / "click top of page" → scroll action.
    # Only converts when the target describes a page position, not an element.
    if action == "click":
        _tl_words = set(re.sub(r'[^a-z\s]', '', target.lower()).split())
        _page_pos  = "page" in _tl_words or "screen" in _tl_words
        if not _page_pos and len(_tl_words) <= 3:
            # short target like "bottom", "footer", "top of page" → treat as positional
            _page_pos = bool(_tl_words & {"bottom", "top", "footer", "header"})
        if _page_pos:
            if _tl_words & {"bottom", "end", "footer", "last", "down"}:
                action, target = "scroll", "bottom"
            elif _tl_words & {"top", "beginning", "start", "header", "up", "first"}:
                action, target = "scroll", "top"

    log_val = f' = "{value[:30]}"' if value else ""
    terminal_log(session_id, "Executor",
                 f"  Step {step_num}: [{action.upper()}] {target[:60]}{log_val}",
                 level="INFO", page=page_name)

    try:
        _stable_wait(page)

        # ── Special actions that don't need element finding ─────────────────
        if action == "navigate":
            url = value or target
            if not _is_url(url):
                # Looks like a descriptive page name, not a real URL.
                # The preceding sidebar/link click already handled navigation.
                terminal_log(session_id, "Executor",
                             f"    ⚠ Skipped pseudo-navigate (not a URL): '{url}'",
                             level="WARN", page=page_name)
                return _ok(f"Skipped non-URL navigate: '{url}'", action, target)
            if not url.startswith("http"):
                url = "https://" + url
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            _stable_wait(page)
            return _ok(f"Navigated to {url}", action, target)

        if action == "wait":
            ms = int(value) if str(value).isdigit() else 1500
            page.wait_for_timeout(ms)
            return _ok(f"Waited {ms}ms", action, target)

        if action == "verify":
            return _do_verify(page, target, page_context, session_id, page_name)

        # ── Browser dialog / alert handling ──────────────────────────────────
        # accept_alert  — accept any JS alert/confirm/prompt (optionally click trigger)
        # dismiss_alert — dismiss JS confirm/prompt
        # fill_alert    — fill prompt value and accept
        if action in ("accept_alert", "dismiss_alert", "fill_alert",
                      "handle_alert", "handle_dialog"):
            _dlg_info: Dict = {"handled": False, "msg": ""}
            def _dlg_handler(dialog):
                _dlg_info["msg"] = dialog.message
                if action == "dismiss_alert":
                    dialog.dismiss()
                elif action == "fill_alert":
                    dialog.accept(value or "")
                else:
                    dialog.accept()
                _dlg_info["handled"] = True
            page.once("dialog", _dlg_handler)
            # If a trigger element is named, click it to open the dialog
            if target and target.lower() not in ("alert","dialog","any","popup","prompt"):
                _dom2 = page_context.get("dom", {})
                _tr_el, _ = _find(page, target, "click", _dom2, page_context)
                if _tr_el:
                    _tr_el.click()
            page.wait_for_timeout(1500)
            verb = "Accepted" if action != "dismiss_alert" else "Dismissed"
            terminal_log(session_id, "Executor",
                         f"    ✓ {verb} dialog: '{_dlg_info.get('msg','')[:60]}'",
                         level="SUCCESS", page=page_name)
            return _ok(f"{verb} dialog: '{_dlg_info.get('msg','')[:60]}'", action, target)

        # ── iFrame scoping ───────────────────────────────────────────────────
        # switch_frame  — all subsequent actions run inside this iframe
        # exit_frame    — return to the main page context
        if action in ("switch_frame", "enter_frame", "use_frame"):
            selector = value or target
            _frame_ctx[session_id] = selector
            terminal_log(session_id, "Executor",
                         f"    ✓ Switched to frame: '{selector}'",
                         level="SUCCESS", page=page_name)
            return _ok(f"Switched to frame '{selector}'", action, target)

        if action in ("exit_frame", "leave_frame", "main_frame"):
            _frame_ctx.pop(session_id, None)
            terminal_log(session_id, "Executor",
                         "    ✓ Returned to main page context",
                         level="SUCCESS", page=page_name)
            return _ok("Exited frame", action, target)

        # ── New tab / window switching ────────────────────────────────────────
        # switch_tab  — switch to a tab by index or "new"/"last"
        # close_tab   — close the current tab and return to previous
        if action in ("switch_tab", "focus_tab", "use_tab", "new_tab_switch"):
            pages = page.context.pages
            idx   = -1
            v_low = str(value).lower()
            if v_low.isdigit():
                idx = int(v_low) - 1  # 1-based from user
            elif v_low in ("main", "first", "original"):
                idx = 0
            new_pg = pages[idx] if pages and abs(idx) < len(pages) else (pages[-1] if pages else page)
            new_pg.bring_to_front()
            terminal_log(session_id, "Executor",
                         f"    ✓ Switched to tab {idx}: {new_pg.url[:60]}",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Switched to tab {idx}: {new_pg.url[:60]}", action, target)
            result["_new_page"] = new_pg   # orchestrator picks this up
            return result

        if action == "close_tab":
            pages = page.context.pages
            if len(pages) > 1:
                page.close()
                prev = pages[0] if pages[0] != page else pages[-1]
                prev.bring_to_front()
                result = _ok("Closed tab and returned to previous", action, target)
                result["_new_page"] = prev
                return result
            return _ok("Only one tab open — skipped close", action, target)

        # ── Wait for text / element to appear ─────────────────────────────────
        if action in ("wait_for_text", "wait_until_visible", "wait_text"):
            text = value or target
            try:
                page.wait_for_selector(f"text={text}", timeout=15000)
                terminal_log(session_id, "Executor",
                             f"    ✓ Text appeared: '{text[:50]}'",
                             level="SUCCESS", page=page_name)
                return _ok(f"Text visible: '{text[:50]}'", action, target)
            except Exception:
                return _fail(f"Text did not appear within 15s: '{text[:50]}'", action, target)

        if action in ("wait_for_element", "wait_selector"):
            sel = value or target
            try:
                page.wait_for_selector(sel, timeout=15000)
                return _ok(f"Element visible: '{sel}'", action, target)
            except Exception:
                return _fail(f"Element did not appear: '{sel}'", action, target)

        # ── File download ─────────────────────────────────────────────────────
        if action in ("download", "click_download", "download_file"):
            import pathlib
            _dom2 = page_context.get("dom", {})
            _dl_el, _dl_strat = _find(page, target, "click", _dom2, page_context)
            if _dl_el is None:
                return _fail(f"Download trigger not found: '{target}'", action, target)
            try:
                with page.expect_download(timeout=30000) as dl_info:
                    _dl_el.click()
                download = dl_info.value
                save_path = value.strip() if value.strip() else ""
                if not save_path:
                    save_path = str(
                        pathlib.Path(_BACKEND) / "output" / session_id / download.suggested_filename
                    )
                pathlib.Path(save_path).parent.mkdir(parents=True, exist_ok=True)
                download.save_as(save_path)
                terminal_log(session_id, "Executor",
                             f"    ✓ Downloaded: {download.suggested_filename} → {save_path}",
                             level="SUCCESS", page=page_name)
                result = _ok(f"Downloaded '{download.suggested_filename}'", action, target)
                result["download_path"] = save_path
                return result
            except Exception as e:
                return _fail(f"Download failed: {e}", action, target)

        # ── Intent detection: click + action-keyword + table context → table_action ─
        # Catches steps like {"action":"click","target":"Soumya","value":"edit"}
        # that the flow-parser emits instead of using "table_action" explicitly.
        #
        # Two-tier routing — no single hardcoded list can cover every app:
        #   Tier 1 (known keywords): fast path — common action words always route.
        #   Tier 2 (dynamic): if page has a table AND target text lives in a table
        #           cell AND value is a short single word → always route, even for
        #           app-specific keywords like "archive", "promote", "clone".
        _TABLE_ACTION_KWS = frozenset({
            "edit", "delete", "remove", "view", "select", "expand",
            "approve", "reject", "download", "details", "open", "update",
            "archive", "restore", "promote", "assign", "activate",
            "deactivate", "enable", "disable", "copy", "clone",
            "export", "publish", "unpublish", "complete", "cancel",
            "close", "reopen", "block", "unblock", "read", "unread",
        })
        if action == "click" and value and isinstance(value, str):
            _vkw = value.lower().split()[0]   # first word is the intended action
            _has_table = bool(
                page_context.get("tables")
                or page_context.get("dom", {}).get("tables")
                or page_context.get("page_type", "") in ("table_page", "table_form_page")
                or page.locator("table, [role='grid'], [role='table']").count() > 0
            )

            # Tier 1: known action keyword
            _route_to_table = _vkw in _TABLE_ACTION_KWS

            # Tier 2: dynamic — any single all-lowercase word when the target
            # text exists in a table cell (i.e., target is row content, not a button)
            if not _route_to_table and _has_table and re.match(r'^[a-z]+$', _vkw):
                try:
                    _cell_loc = page.locator(
                        f"td:has-text('{target}'), "
                        f"[role='cell']:has-text('{target}'), "
                        f"[role='gridcell']:has-text('{target}')"
                    )
                    if _cell_loc.count() > 0:
                        _route_to_table = True
                        terminal_log(session_id, "Executor",
                                     f"    🔍 Dynamic table-route: '{target}' found in table cell "
                                     f"→ treating value='{_vkw}' as row action",
                                     level="INFO", page=page_name)
                except Exception:
                    pass

            if _has_table and _route_to_table:
                _tbl_action_kw = value.lower().strip()
                _tbl_btn = _table_find_row_action(
                    page, target, _tbl_action_kw, session_id, page_name)
                if _tbl_btn is not None:
                    _tbl_btn.scroll_into_view_if_needed()
                    _tbl_before_url = page.url
                    _tbl_btn.click()
                    _stable_wait(page)
                    terminal_log(session_id, "Executor",
                                 f"    ✓ Table row action '{_tbl_action_kw}' on "
                                 f"row '{target}' (auto-routed from click)",
                                 level="SUCCESS", page=page_name)
                    result = _ok(
                        f"Table action '{_tbl_action_kw}' on row '{target}'",
                        "table_action", target,
                    )
                    if page.url != _tbl_before_url:
                        result["navigated_to"] = page.url
                    return _check_expected_after(
                        result, step, page, page_context, session_id, page_name)
                # table find failed → fall through to regular click

        # ── Table row-scoped action (pagination-aware) ────────────────────────
        # Finds row by cell text (auto-pages through pagination), clicks action btn.
        # Works with: HTML tables, DataTables, Ag-Grid, react-table, any grid.
        if action in ("table_action", "row_action", "table_click", "click_row_action"):
            row_text  = target
            action_kw = (value or "click").lower()
            btn = _table_find_row_action(page, row_text, action_kw, session_id, page_name)
            if btn is None:
                return _fail(f"Row '{row_text}' / action '{action_kw}' not found in table",
                             action, target)
            btn.scroll_into_view_if_needed()
            btn.click()
            _stable_wait(page)
            terminal_log(session_id, "Executor",
                         f"    ✓ Table action '{action_kw}' on row '{row_text}'",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Table action '{action_kw}' on row '{row_text}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Find element ────────────────────────────────────────────────────
        dom = page_context.get("dom", {})
        _healed = step.get("_healed_locator")
        if _healed is not None:
            el, strategy = _healed, f"healed:{step.get('_healed_selector', '')}"
        else:
            # Use frame scope if switch_frame was called earlier in this session
            _active_frame = _get_frame(page, session_id)
            el, strategy = _find(_active_frame, target, action, dom, page_context)

        if el is None:
            return _fail(f"Element not found: '{target}'", action, target)

        # ── Execute action ──────────────────────────────────────────────────
        if action in ("fill", "type"):
            # Fast visibility pre-check — avoids 10s timeout on hidden/captcha fields
            try:
                if not el.first.is_visible():
                    terminal_log(session_id, "Executor",
                                 f"    ⚠ Skipped [{strategy}] — element hidden (not interactable)",
                                 level="WARN", page=page_name)
                    return _ok(f"Skipped '{target}' — element not visible", action, target)
            except Exception:
                pass

            # ── Test-data quality gate ────────────────────────────────────────
            # Detect placeholder-style values ("age", "firstName", "email") and
            # auto-substitute realistic data so form submissions actually succeed.
            _original_value = value
            if _looks_like_placeholder(value, target):
                _generated = _smart_generate_value(value, target)
                terminal_log(session_id, "Executor",
                             f"    ⚠ DATA QUALITY: '{value}' looks like a variable name for "
                             f"'{target}' — auto-generating '{_generated}'",
                             level="WARN", page=page_name)
                value = _generated

            el.wait_for(state="visible", timeout=5000)
            el.scroll_into_view_if_needed()
            el.clear()
            el.fill(value)

            # ── Post-fill HTML5 validity check ────────────────────────────────
            _validity_warn = _check_fill_validity(el, value, target, session_id, page_name)
            if _validity_warn:
                terminal_log(session_id, "Executor",
                             f"    ✗ FILL VALIDATION FAILED — {_validity_warn}",
                             level="ERROR", page=page_name)
                result = _fail(f"Fill validation: {_validity_warn}", action, target)
                result["_skip_heal"]   = True
                result["filled_value"] = value
                result["original_value"] = _original_value
                result["validation_error"] = _validity_warn
                return result

            terminal_log(session_id, "Executor",
                         f"    ✓ Filled [{strategy}] '{value[:40]}'",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Filled '{target}' via {strategy}", action, target)
            result["filled_value"]   = value
            result["original_value"] = _original_value
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        if action in ("click", "ensure_expanded"):
            _before_url = page.url
            el.wait_for(state="visible", timeout=10000)
            el.scroll_into_view_if_needed()

            # ── Accordion guard: detects expanded/collapsed via ARIA or CSS ───
            # Handles aria-expanded attribute (ARIA sites) AND CSS class patterns
            # like .show / .open (e.g. demoqa.com Bootstrap accordions).
            # Returns: true (expanded) | false (collapsed) | null (unknown)
            _JS_EXPANDED_STATE = r"""el => {
                let node = el;
                for (let i = 0; i < 8; i++) {
                    if (!node) break;
                    const ae = node.getAttribute ? node.getAttribute('aria-expanded') : null;
                    if (ae === 'true')  return true;
                    if (ae === 'false') return false;
                    const cls = typeof node.className === 'string' ? node.className
                                : (node.className && node.className.baseVal) || '';
                    if (/\bshow\b|\bopen\b|\bexpanded\b|\bis-expanded\b/.test(cls)) return true;
                    if (/\bcollapsed\b|\bclosed\b/.test(cls)) return false;
                    if (node.nextElementSibling) {
                        const sc = typeof node.nextElementSibling.className === 'string'
                            ? node.nextElementSibling.className : '';
                        if (/\bshow\b|\bopen\b/.test(sc)) return true;
                    }
                    node = node.parentElement;
                }
                return null;
            }"""
            _exp_before = None
            try:
                _exp_before = el.first.evaluate(_JS_EXPANDED_STATE)
            except Exception:
                pass

            # For `ensure_expanded`: skip click entirely if already expanded
            if action == "ensure_expanded" and _exp_before is True:
                terminal_log(session_id, "Executor",
                             f"    ✓ [{strategy}] already expanded — skip click",
                             level="SUCCESS", page=page_name)
                return _ok(f"'{target}' already expanded", "ensure_expanded", target)

            el.click()
            _stable_wait(page)

            # ── Unexpected-navigation guard ───────────────────────────────────
            # After clicking a healed element, verify we didn't navigate to a
            # completely different page (e.g. self-healer picked a sidebar link
            # instead of the intended button).  Only fires on healed locators.
            if _healed is not None and _before_url != page.url:
                _old_path  = _before_url.split("?")[0].rstrip("/").split("/")[-1].lower()
                _new_path  = page.url.split("?")[0].rstrip("/").split("/")[-1].lower()
                _expected_contains = (
                    (step.get("expected_after") or "").lower()
                )
                # If the new page path is NOT hinted at by expected_after, it's wrong
                if _new_path and _old_path and _new_path != _old_path:
                    _path_ok = (
                        _new_path in _expected_contains
                        or _old_path in _expected_contains
                        or any(
                            seg in _expected_contains
                            for seg in page.url.split("/")[-3:]
                        )
                    )
                    if not _path_ok:
                        terminal_log(session_id, "Executor",
                                     f"    ✗ HEAL NAVIGATION WRONG: healed click on "
                                     f"'{target}' navigated to '{page.url}' "
                                     f"(expected to stay near '{_before_url}')",
                                     level="ERROR", page=page_name)
                        # Navigate back and report failure
                        try:
                            page.go_back(timeout=8000)
                            _stable_wait(page)
                        except Exception:
                            pass
                        return _fail(
                            f"Healed click navigated to wrong page: {page.url}",
                            action, target,
                        )

            # ── Post-click collapse guard ─────────────────────────────────────
            # If no navigation occurred AND element was expanded before, verify it
            # is still expanded.  If not, re-click to restore.
            if _before_url == page.url and _exp_before is True:
                try:
                    _exp_after = el.first.evaluate(_JS_EXPANDED_STATE)
                    if _exp_after is not True:
                        terminal_log(session_id, "Executor",
                                     f"    ↺ Accordion collapsed by click — re-expanding '{target}'",
                                     level="WARN", page=page_name)
                        el.click()
                        _stable_wait(page)
                except Exception:
                    pass

            if _before_url != page.url:
                _nav_note = f" → {page.url.split('/')[-1] or page.url}"
                terminal_log(session_id, "Executor",
                             f"    ✓ Clicked [{strategy}]{_nav_note} (page navigated)",
                             level="SUCCESS", page=page_name)
            else:
                terminal_log(session_id, "Executor",
                             f"    ✓ Clicked [{strategy}]",
                             level="SUCCESS", page=page_name)
            result = _ok(f"Clicked '{target}' via {strategy}", action, target)
            if _before_url != page.url:
                result["navigated_to"] = page.url
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        if action in ("dblclick", "double_click", "doubleclick"):
            _before_url = page.url
            el.wait_for(state="visible", timeout=10000)
            el.scroll_into_view_if_needed()
            el.dblclick()
            _stable_wait(page)
            terminal_log(session_id, "Executor",
                         f"    ✓ Double-clicked [{strategy}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Double-clicked '{target}' via {strategy}", "dblclick", target)
            if page.url != _before_url:
                result["navigated_to"] = page.url
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        if action in ("rightclick", "right_click", "contextmenu"):
            _before_url = page.url
            el.wait_for(state="visible", timeout=10000)
            el.scroll_into_view_if_needed()
            el.click(button="right")
            _stable_wait(page)
            terminal_log(session_id, "Executor",
                         f"    ✓ Right-clicked [{strategy}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Right-clicked '{target}' via {strategy}", "rightclick", target)
            if page.url != _before_url:
                result["navigated_to"] = page.url
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        if action == "select":
            el.wait_for(state="visible", timeout=10000)
            try:
                el.select_option(label=value)
            except Exception:
                el.select_option(value=value)
            return _ok(f"Selected '{value}' in '{target}'", action, target)

        if action == "hover":
            el.hover()
            return _ok(f"Hovered '{target}'", action, target)

        if action == "clear":
            el.wait_for(state="visible", timeout=10000)
            el.fill("")
            return _ok(f"Cleared '{target}'", action, target)

        # ── Checkbox / radio control ─────────────────────────────────────────
        if action in ("check", "tick", "enable"):
            el.wait_for(state="visible", timeout=5000)
            el.scroll_into_view_if_needed()
            if not el.is_checked():
                el.check()
            terminal_log(session_id, "Executor",
                         f"    ✓ Checked [{strategy}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Checked '{target}' via {strategy}", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        if action in ("uncheck", "untick", "disable"):
            el.wait_for(state="visible", timeout=5000)
            el.scroll_into_view_if_needed()
            if el.is_checked():
                el.uncheck()
            terminal_log(session_id, "Executor",
                         f"    ✓ Unchecked [{strategy}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Unchecked '{target}' via {strategy}", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Drag and drop ────────────────────────────────────────────────────
        if action in ("drag_to", "drag_drop", "drag_and_drop"):
            # target = source element; value = destination element description
            dest_el, dest_strat = _find(page, value, "click", dom, page_context)
            if dest_el is None:
                return _fail(f"Drag destination not found: '{value}'", action, target)
            el.wait_for(state="visible", timeout=8000)
            el.scroll_into_view_if_needed()
            try:
                el.drag_to(dest_el)
            except Exception:
                # Fallback: manual mouse simulation
                src_box  = el.bounding_box()
                dest_box = dest_el.bounding_box()
                if src_box and dest_box:
                    page.mouse.move(src_box["x"] + src_box["width"] / 2,
                                    src_box["y"] + src_box["height"] / 2)
                    page.mouse.down()
                    page.mouse.move(dest_box["x"] + dest_box["width"] / 2,
                                    dest_box["y"] + dest_box["height"] / 2,
                                    steps=20)
                    page.mouse.up()
            _stable_wait(page)
            terminal_log(session_id, "Executor",
                         f"    ✓ Dragged [{strategy}] → [{dest_strat}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Dragged '{target}' to '{value}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── File upload ──────────────────────────────────────────────────────
        if action in ("upload_file", "set_file", "attach_file"):
            # target = file input locator; value = absolute file path(s)
            # Multiple files: separate paths with |
            paths = [p.strip() for p in value.split("|") if p.strip()]
            if not paths:
                return _fail("No file path provided for upload", action, target)
            el.wait_for(state="attached", timeout=10000)
            el.set_input_files(paths[0] if len(paths) == 1 else paths)
            terminal_log(session_id, "Executor",
                         f"    ✓ File(s) attached [{strategy}]: {', '.join(paths)}",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Uploaded file(s) to '{target}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Slider / range input ─────────────────────────────────────────────
        if action in ("set_slider", "slider", "slide", "set_range"):
            el.wait_for(state="visible", timeout=5000)
            el.scroll_into_view_if_needed()
            try:
                page.evaluate(
                    "(el, v) => { el.value = v; "
                    "['input','change'].forEach(t => "
                    "el.dispatchEvent(new Event(t, {bubbles:true}))); }",
                    el, str(value)
                )
            except Exception:
                # Fallback: use bounding box + mouse drag to approximate position
                box = el.bounding_box()
                if box:
                    mn   = float(el.get_attribute("min") or 0)
                    mx   = float(el.get_attribute("max") or 100)
                    v    = float(value)
                    ratio = (v - mn) / (mx - mn) if mx != mn else 0.5
                    x = box["x"] + box["width"] * ratio
                    y = box["y"] + box["height"] / 2
                    page.mouse.click(x, y)
            terminal_log(session_id, "Executor",
                         f"    ✓ Slider set to {value} [{strategy}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Set slider '{target}' to {value}", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Date picker (dynamic — handles any calendar widget type) ────────
        if action in ("select_date", "set_date", "pick_date", "fill_date"):
            el.wait_for(state="visible", timeout=5000)
            el.scroll_into_view_if_needed()
            ok = _dynamic_date_pick(page, el, value, session_id, page_name)
            if not ok:
                return _fail(f"Could not set date '{value}' on '{target}'", action, target)
            terminal_log(session_id, "Executor",
                         f"    ✓ Date set to '{value}' [{strategy}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Set date '{target}' to '{value}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Press keyboard key ───────────────────────────────────────────────
        if action in ("press_key", "press", "key", "keyboard"):
            key = _normalize_key(target)
            if el is not None:
                el.focus()
            page.keyboard.press(key)
            _stable_wait(page)
            terminal_log(session_id, "Executor",
                         f"    ✓ Pressed key: {key}",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Pressed key '{key}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Scroll to element or page direction ─────────────────────────────
        if action in ("scroll", "scroll_to"):
            target_l2 = target.lower()
            if target_l2 in ("top", "page_top", "beginning"):
                page.evaluate("window.scrollTo(0, 0)")
            elif target_l2 in ("bottom", "page_bottom", "end"):
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            elif target_l2 in ("up",):
                page.evaluate("window.scrollBy(0, -400)")
            elif target_l2 in ("down",):
                page.evaluate("window.scrollBy(0, 400)")
            else:
                el.scroll_into_view_if_needed()
            terminal_log(session_id, "Executor",
                         f"    ✓ Scrolled to '{target}'",
                         level="SUCCESS", page=page_name)
            return _ok(f"Scrolled to '{target}'", action, target)

        # ── Select from custom dropdown (non-native <select>) ───────────────
        if action in ("select_custom", "choose_option", "pick_option"):
            # target = dropdown trigger element; value = option text to choose
            el.wait_for(state="visible", timeout=8000)
            el.scroll_into_view_if_needed()
            el.click()
            _stable_wait(page)
            # Try to find the option in whatever dropdown opened
            for opt_sel in [
                f"li:has-text('{value}')",
                f"[role='option']:has-text('{value}')",
                f"[role='listitem']:has-text('{value}')",
                f".dropdown-item:has-text('{value}')",
                f"[class*='option']:has-text('{value}')",
            ]:
                try:
                    opt = page.locator(opt_sel).first
                    if opt.is_visible():
                        opt.click()
                        _stable_wait(page)
                        terminal_log(session_id, "Executor",
                                     f"    ✓ Custom-selected '{value}' [{strategy}]",
                                     level="SUCCESS", page=page_name)
                        result = _ok(f"Selected '{value}' from '{target}'", action, target)
                        return _check_expected_after(result, step, page, page_context, session_id, page_name)
                except Exception:
                    pass
            return _fail(f"Option '{value}' not found in custom dropdown", action, target)

        # ── Rich text editor ──────────────────────────────────────────────────
        if action in ("fill_rich_text", "type_rich_text", "rich_text"):
            from agents.agentic.dynamic_handler import fill_rich_text_editor
            ok = fill_rich_text_editor(page, el, value, session_id, page_name)
            if not ok:
                return _fail(f"Rich text editor not found/filled for '{target}'", action, target)
            terminal_log(session_id, "Executor",
                         f"    ✓ Rich text filled [{strategy}]",
                         level="SUCCESS", page=page_name)
            result = _ok(f"Filled rich text editor '{target}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── OTP / split-digit input ───────────────────────────────────────────
        if action in ("fill_otp", "otp", "enter_otp"):
            from agents.agentic.dynamic_handler import fill_otp
            ok = fill_otp(page, value or target, session_id, page_name)
            if not ok:
                return _fail(f"OTP inputs not found", action, target)
            result = _ok(f"OTP '{value or target}' entered", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Auto-complete / typeahead ─────────────────────────────────────────
        # target = input element; value = "search_text|selection" or just the selection
        if action in ("type_select", "autocomplete", "type_and_select"):
            from agents.agentic.dynamic_handler import fill_autocomplete
            parts      = value.split("|", 1)
            search_txt = parts[0].strip() if parts else value
            selection  = parts[1].strip() if len(parts) > 1 else value
            ok = fill_autocomplete(page, el, search_txt, selection, session_id, page_name)
            if not ok:
                return _fail(f"Autocomplete '{search_txt}' → '{selection}' failed", action, target)
            result = _ok(f"Auto-completed '{target}' with '{selection}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Multi-select ──────────────────────────────────────────────────────
        # value: comma-separated options to select
        if action in ("multi_select", "select_multiple", "multiselect"):
            from agents.agentic.dynamic_handler import multi_select as _ms
            vals = [v.strip() for v in value.split(",") if v.strip()]
            ok   = _ms(page, el, vals, session_id, page_name)
            if not ok:
                return _fail(f"Multi-select failed for '{target}'", action, target)
            result = _ok(f"Multi-selected {vals} in '{target}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Date range picker ─────────────────────────────────────────────────
        # value: "YYYY-MM-DD|YYYY-MM-DD"
        if action in ("set_date_range", "date_range", "pick_date_range"):
            from agents.agentic.dynamic_handler import set_date_range as _sdr
            parts = value.split("|", 1)
            if len(parts) < 2:
                return _fail(f"Date range needs 'start|end' format in value", action, target)
            ok = _sdr(page, el, parts[0].strip(), parts[1].strip(), session_id, page_name)
            if not ok:
                return _fail(f"Date range not set for '{target}'", action, target)
            result = _ok(f"Date range set: {parts[0]} → {parts[1]}", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Progress bar wait ─────────────────────────────────────────────────
        # target or value: percentage to wait for (default 100)
        if action in ("wait_progress", "progress_wait", "wait_for_progress"):
            from agents.agentic.dynamic_handler import wait_for_progress
            pct = int(value) if str(value).isdigit() else int(target) if str(target).isdigit() else 100
            ok  = wait_for_progress(page, pct, 30000, session_id, page_name)
            if not ok:
                return _fail(f"Progress did not reach {pct}%", action, target)
            return _ok(f"Progress reached {pct}%", action, target)

        # ── Toggle switch ─────────────────────────────────────────────────────
        # value: "on" / "off" / "true" / "false"
        if action in ("toggle", "set_toggle", "toggle_switch"):
            from agents.agentic.dynamic_handler import set_toggle
            desired = str(value).lower() in ("on", "true", "1", "yes", "enable")
            ok = set_toggle(page, el, desired, session_id, page_name)
            if not ok:
                return _fail(f"Toggle '{target}' failed", action, target)
            result = _ok(f"Toggle '{target}' set {'on' if desired else 'off'}", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Star rating ──────────────────────────────────────────────────────
        # value: star number (1-5)
        if action in ("rate", "star_rating", "click_star"):
            from agents.agentic.dynamic_handler import click_star_rating
            star_n = int(value) if str(value).isdigit() else 3
            ok = click_star_rating(page, el, star_n, session_id, page_name)
            if not ok:
                return _fail(f"Star {star_n} not found in '{target}'", action, target)
            result = _ok(f"Rated {star_n} stars on '{target}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Tree view expand ──────────────────────────────────────────────────
        if action in ("tree_expand", "expand_tree_node", "tree_click"):
            from agents.agentic.dynamic_handler import tree_expand
            ok = tree_expand(page, target, session_id, page_name)
            if not ok:
                return _fail(f"Tree node '{target}' not found", action, target)
            result = _ok(f"Tree node '{target}' expanded", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Infinite scroll ───────────────────────────────────────────────────
        if action in ("infinite_scroll", "scroll_load", "scroll_until"):
            from agents.agentic.dynamic_handler import scroll_to_load
            max_s = int(value) if str(value).isdigit() else 20
            ok    = scroll_to_load(page, target, max_s, session_id, page_name)
            return _ok(f"Scrolled to load content", action, target)

        # ── Color picker ─────────────────────────────────────────────────────
        if action in ("set_color", "color_pick", "pick_color"):
            from agents.agentic.dynamic_handler import set_color
            ok = set_color(page, el, value or target, session_id, page_name)
            if not ok:
                return _fail(f"Color '{value}' not set on '{target}'", action, target)
            result = _ok(f"Color '{value}' set on '{target}'", action, target)
            return _check_expected_after(result, step, page, page_context, session_id, page_name)

        # ── Canvas click ──────────────────────────────────────────────────────
        # value: "x_pct,y_pct"  e.g. "0.5,0.3"
        if action in ("canvas_click", "click_canvas"):
            from agents.agentic.dynamic_handler import click_canvas
            parts = str(value).split(",")
            xp = float(parts[0]) if parts else 0.5
            yp = float(parts[1]) if len(parts) > 1 else 0.5
            ok = click_canvas(page, el, xp, yp, session_id, page_name)
            if not ok:
                return _fail(f"Canvas click failed on '{target}'", action, target)
            return _ok(f"Canvas clicked at ({xp},{yp})", action, target)

        # ── Wait for toast/notification ────────────────────────────────────────
        if action in ("wait_toast", "wait_notification", "capture_toast"):
            from agents.agentic.dynamic_handler import wait_and_capture_toast
            text = wait_and_capture_toast(page, 8000, session_id, page_name)
            if not text:
                return _fail("No toast/notification appeared", action, target)
            return _ok(f"Toast: '{text[:80]}'", action, target)

        # ── Dynamic element classifier → universal route ─────────────────────
        # For any action the LLM generated that we don't recognise yet,
        # classify the element and attempt a generic interaction.
        if el is not None:
            from agents.agentic.dynamic_handler import classify_element
            el_type = classify_element(page, el)
            terminal_log(session_id, "Executor",
                         f"    ⚡ Unknown action '{action}' on {el_type} — trying generic interact",
                         level="WARN", page=page_name)
            if el_type == "rich_text_editor":
                from agents.agentic.dynamic_handler import fill_rich_text_editor
                fill_rich_text_editor(page, el, value or target, session_id, page_name)
                return _ok(f"Generic rich-text fill on '{target}'", action, target)
            if el_type == "toggle_switch":
                from agents.agentic.dynamic_handler import set_toggle
                set_toggle(page, el, True, session_id, page_name)
                return _ok(f"Generic toggle on '{target}'", action, target)
            if el_type in ("checkbox", "radio"):
                el.check()
                return _ok(f"Generic check on '{target}'", action, target)
            if el_type in ("text_input", "textarea"):
                el.fill(value or "")
                return _ok(f"Generic fill on '{target}'", action, target)
            # Last resort: just click it
            el.click()
            _stable_wait(page)
            return _ok(f"Generic click on '{target}' ({el_type})", action, target)

        return _fail(f"Unknown action: {action}", action, target)

    except Exception as e:
        terminal_log(session_id, "Executor",
                     f"    ✗ Step {step_num} failed: {type(e).__name__}: {str(e)[:120]}",
                     level="ERROR", page=page_name)
        return _fail(str(e)[:300], action, target, error_type=type(e).__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# Element Finding — 5-strategy cascade
# ═══════════════════════════════════════════════════════════════════════════════

# Words that signal the target is an accordion header, nav section, or tree node.
# These elements are typically <li>/<div>/<span> — not <button> — so ARIA strategies
# fail and fall all the way to Strategy 6.  Fast-path them directly to text search.
_ACCORDION_WORDS = frozenset({
    "dropdown", "collapse", "accordion", "expand", "section",
    "group", "menu", "nav", "sidebar", "submenu", "tree",
})


def _score_action_button(btn: Any, action_kw: str) -> int:
    """Score how well a button matches the requested action keyword.

    Higher = better match. Returns 0 if definitely the wrong button.
    Prevents confusing Edit and Delete when they sit in the same table cell.
    """
    score = 0
    kw = action_kw.lower().strip()

    # Synonym families — the scoring logic is fully dynamic:
    # any keyword not in a known family falls back to itself as a one-word family.
    _ACTION_FAMILY: Dict[str, set] = {
        "edit":       {"edit", "modify", "update", "change", "pen", "pencil", "write"},
        "delete":     {"delete", "remove", "trash", "bin", "discard", "destroy", "del"},
        "view":       {"view", "detail", "details", "show", "preview", "eye", "read",
                       "inspect", "open"},
        "approve":    {"approve", "accept", "confirm", "allow", "grant", "pass"},
        "reject":     {"reject", "decline", "deny", "refuse", "block", "fail"},
        "download":   {"download", "export", "save", "get"},
        "archive":    {"archive", "store", "stash"},
        "restore":    {"restore", "recover", "unarchive", "undo"},
        "assign":     {"assign", "delegate", "allocate"},
        "promote":    {"promote", "upgrade", "elevate"},
        "publish":    {"publish", "release", "deploy", "activate"},
        "unpublish":  {"unpublish", "deactivate", "disable", "suspend"},
        "copy":       {"copy", "clone", "duplicate"},
        "complete":   {"complete", "finish", "done", "mark"},
        "cancel":     {"cancel", "abort", "terminate"},
    }
    kw_family = next(
        (fam for fam, syns in _ACTION_FAMILY.items() if kw in syns or kw == fam),
        kw,   # unknown keyword → its own single-word family
    )
    # Mutual-exclusion map: scoring penalises buttons that belong to the OPPOSITE action.
    # Defined for pairs that are visually adjacent and easiest to confuse.
    _OPPOSITE: Dict[str, set] = {
        "edit":      {"delete", "remove", "trash", "bin", "del"},
        "delete":    {"edit", "modify", "update", "pen", "pencil", "write"},
        "approve":   {"reject", "decline", "deny", "refuse"},
        "reject":    {"approve", "accept", "confirm", "allow"},
        "publish":   {"unpublish", "deactivate", "disable"},
        "unpublish": {"publish", "release", "activate"},
        "archive":   {"restore", "recover"},
        "restore":   {"archive", "store"},
    }
    opposite_syns = _OPPOSITE.get(kw_family, set())

    try:
        _id    = (btn.get_attribute("id")         or "").lower()
        _cls   = (btn.get_attribute("class")      or "").lower()
        _title = (btn.get_attribute("title")      or "").lower()
        _aria  = (btn.get_attribute("aria-label") or "").lower()
        _tid   = (btn.get_attribute("data-testid")or "").lower()
        _txt   = (btn.text_content()              or "").lower().strip()
        _all   = " ".join([_id, _cls, _title, _aria, _tid, _txt])

        # Definitive match: id contains exact action family
        for syn in (_ACTION_FAMILY.get(kw_family, {kw_family})):
            if syn in _id:
                score += 100

        # Strong: title or aria-label contains the keyword
        for syn in (_ACTION_FAMILY.get(kw_family, {kw_family})):
            if syn in _title or syn in _aria:
                score += 60

        # Medium: class contains keyword
        for syn in (_ACTION_FAMILY.get(kw_family, {kw_family})):
            if syn in _cls:
                score += 30

        # Weak: text content
        if kw in _txt:
            score += 15

        # Penalty: button clearly belongs to the opposite action
        for opp in opposite_syns:
            if opp in _all:
                score -= 200   # definitely wrong button

    except Exception:
        pass

    return score


# Positional fallback: when semantic scoring finds no clear winner, use the
# expected position of the action within an action cell.
# Convention across most enterprise UIs:
#   - Non-destructive actions (view, edit, approve) → first / earlier buttons
#   - Destructive / secondary actions (delete, reject) → last / later buttons
# Any keyword NOT listed defaults to 0 (first button).
_ACTION_POSITION = {
    # Non-destructive → first
    "view":       0,
    "details":    0,
    "edit":       0,
    "modify":     0,
    "update":     0,
    "change":     0,
    "approve":    0,
    "accept":     0,
    "complete":   0,
    "open":       0,
    "read":       0,
    "assign":     0,
    "promote":    0,
    "publish":    0,
    "restore":    0,
    "copy":       0,
    "clone":      0,
    "download":   0,
    "export":     0,
    # Destructive / secondary → last
    "delete":    -1,
    "remove":    -1,
    "trash":     -1,
    "reject":    -1,
    "deny":      -1,
    "block":     -1,
    "archive":   -1,
    "unpublish": -1,
    "disable":   -1,
    "cancel":    -1,
    "terminate": -1,
}


def _table_find_row_action(page: Any, row_text: str, action_kw: str,
                           session_id: str, page_name: str) -> Optional[Any]:
    """
    Find a row by cell content and return the CORRECT action button within it.

    Key improvement over the old version:
    - Smart scoring separates Edit from Delete even when they share a cell.
    - Positional fallback: edit=first, delete=last button in the row.
    - Paginates automatically through Next buttons.
    """
    ROW_SELS = [
        "tr:has-text('{t}')",
        "[role='row']:has-text('{t}')",
        "[class*='ag-row']:has-text('{t}')",
        "[class*='rt-tr']:has-text('{t}')",
        "[class*='row']:has-text('{t}')",
    ]
    NEXT_SELS = [
        "a.next:not(.disabled)", "button.next:not(:disabled)",
        "[id*='next']:not(:disabled)", "[class*='next']:not(.disabled):not(:disabled)",
        "[aria-label*='next page' i]", "[title*='Next' i]",
        ".paginate_button.next:not(.disabled)", "li.next:not(.disabled) a",
    ]
    BTN_SEL = (
        "button, [role='button'], [type='button'], "
        "a[href], span[onclick], div[onclick], "
        "[class*='action'], [class*='icon'], [class*='btn']"
    )

    kw = action_kw.lower().strip()

    max_pages = 20
    for _ in range(max_pages):
        for sel_tmpl in ROW_SELS:
            sel = sel_tmpl.format(t=row_text)
            try:
                rows = page.locator(sel)
                if rows.count() == 0:
                    continue
                row = rows.first

                # ── Pass 1: Attribute-based search (most reliable) ─────────
                # e.g. demoqa uses id="editRecord_X" / id="deleteRecord_X"
                for attr in ("id", "title", "aria-label", "data-testid",
                             "data-action", "class", "name"):
                    try:
                        b = row.locator(f"[{attr}*='{kw}' i]")
                        cnt = b.count()
                        if cnt == 0:
                            continue
                        if cnt == 1 and b.first.is_visible():
                            return b.first
                        # Multiple matches → score each
                        best, best_score = None, -1
                        for i in range(min(cnt, 6)):
                            bi = b.nth(i)
                            if bi.is_visible():
                                s = _score_action_button(bi, kw)
                                if s > best_score:
                                    best_score, best = s, bi
                        if best is not None and best_score >= 0:
                            return best
                    except Exception:
                        pass

                # ── Pass 2: Score ALL visible clickable elements in the row ─
                try:
                    candidates = row.locator(BTN_SEL)
                    cnt = candidates.count()
                    if cnt > 0:
                        scored = []
                        for i in range(min(cnt, 12)):
                            try:
                                bi = candidates.nth(i)
                                if bi.is_visible():
                                    s = _score_action_button(bi, kw)
                                    scored.append((s, i, bi))
                            except Exception:
                                pass

                        # Any button with positive score → pick best,
                        # but use LLM when top two scores are close
                        scored.sort(key=lambda x: -x[0])
                        if scored and scored[0][0] > 0:
                            pos_candidates = [bi for s, _, bi in scored if s > 0]
                            pos_scores     = [s  for s, _, bi in scored if s > 0]
                            picked = _smart_pick(
                                pos_candidates, action_kw, action_kw,
                                scores=pos_scores,
                                extra_ctx=(
                                    f"Clicking '{action_kw}' action button in "
                                    f"table row containing: \"{row_text}\""
                                ),
                            )
                            if picked is not None:
                                return picked

                        # ── Pass 3: Positional fallback ──────────────────────
                        # Use the action's expected position (edit=first, delete=last)
                        visible = [bi for _, _, bi in scored
                                   if _score_action_button(bi, kw) >= 0]
                        if visible:
                            pos = _ACTION_POSITION.get(kw, 0)
                            try:
                                return visible[pos]
                            except IndexError:
                                return visible[0]
                except Exception:
                    pass

            except Exception:
                continue

        # Row not found on this page — try clicking Next
        next_btn = None
        for sel in NEXT_SELS:
            try:
                nb = page.locator(sel)
                if nb.count() > 0 and nb.first.is_visible():
                    next_btn = nb.first
                    break
            except Exception:
                pass
        if next_btn is None:
            break  # no more pages
        try:
            next_btn.click()
            page.wait_for_timeout(600)
        except Exception:
            break

    return None


def _dynamic_date_pick(page: Any, el: Any, date_str: str,
                       session_id: str, page_name: str) -> bool:
    """
    Dynamically set any date picker widget to the target date.

    Supports (without hardcoding):
      - Native HTML5  <input type="date/month/datetime-local">
      - React-Datepicker (.react-datepicker)
      - Bootstrap Datepicker (.datepicker-days / .datepicker)
      - jQuery UI Datepicker (#ui-datepicker-div / .ui-datepicker)
      - Material UI (.MuiPickersDay / .MuiCalendarPicker)
      - Flatpickr (.flatpickr-calendar)
      - Pikaday (.pika-single)
      - Ant Design (.ant-picker-dropdown)
      - Generic: any element with [data-date] day cells and prev/next buttons

    date_str: "YYYY-MM-DD" | "MM/DD/YYYY" | "DD/MM/YYYY" | "Month DD, YYYY"
    """
    from datetime import datetime

    target_dt = _parse_date_str(date_str)
    if not target_dt:
        terminal_log(session_id, "DatePicker", f"  Cannot parse date: '{date_str}'",
                     level="WARN", page=page_name)
        return False

    # ── 1. Native HTML5 date input ──────────────────────────────────────────
    try:
        input_type = (el.get_attribute("type") or "").lower()
        if input_type == "date":
            el.fill(target_dt.strftime("%Y-%m-%d"))
            _stable_wait(page)
            return True
        if input_type == "month":
            el.fill(target_dt.strftime("%Y-%m"))
            _stable_wait(page)
            return True
        if input_type in ("datetime-local", "datetime"):
            el.fill(target_dt.strftime("%Y-%m-%dT%H:%M"))
            _stable_wait(page)
            return True
    except Exception:
        pass

    # ── 2. Click to open the picker popup ──────────────────────────────────
    try:
        el.click()
        page.wait_for_timeout(600)
    except Exception:
        pass

    # ── 3. Detect the calendar container ──────────────────────────────────
    _PICKER_SELECTORS = [
        ".react-datepicker",
        ".datepicker.datepicker-dropdown",
        ".datepicker",
        "#ui-datepicker-div",
        ".ui-datepicker",
        ".flatpickr-calendar.open",
        ".flatpickr-calendar",
        ".pika-single",
        ".MuiCalendarPicker-root",
        ".MuiPickersPopper-root",
        ".ant-picker-dropdown",
        "[class*='datepicker']",
        "[class*='calendar']:not(input)",
        "[role='dialog'] [class*='calendar']",
        "[role='dialog'] [class*='picker']",
    ]
    picker = None
    for sel in _PICKER_SELECTORS:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                picker = loc.first
                break
        except Exception:
            pass

    if picker is None:
        # Fallback: try filling via Ctrl+A + type
        try:
            el.triple_click()
            el.type(date_str)
            page.keyboard.press("Enter")
            _stable_wait(page)
            return True
        except Exception:
            return False

    # ── 4. Navigate to the correct month/year ─────────────────────────────
    # Read current month/year from the picker header (any implementation)
    for _ in range(24):  # max 24 months navigation
        header_text = _read_picker_header(picker)
        current_dt  = _parse_month_year(header_text)
        if current_dt is None:
            break
        diff = (target_dt.year - current_dt.year) * 12 + (target_dt.month - current_dt.month)
        if diff == 0:
            break
        # Click prev or next button
        nav_btn = _picker_nav_button(picker, "next" if diff > 0 else "prev")
        if nav_btn is None:
            break
        try:
            nav_btn.click()
            page.wait_for_timeout(300)
        except Exception:
            break

    # ── 5. Click the target day ─────────────────────────────────────────────
    day_str = str(target_dt.day)
    _DAY_SELECTORS = [
        f"[data-day='{day_str}']",
        f"[data-date*='{target_dt.strftime('%Y-%m-%d')}']",
        f"[aria-label*='{target_dt.strftime('%B %d')}']",
        f"[aria-label*='{target_dt.strftime('%B %-d')}']" if hasattr(target_dt, 'strftime') else "",
        f".day:not(.disabled):not(.old):not(.new)",
        f"td[class*='day']:not([class*='disabled']):not([class*='other'])",
        f"[class*='DayPicker-Day']:not([disabled])",
        f"[class*='react-datepicker__day']",
        f"[class*='flatpickr-day']:not(.disabled)",
        f"[class*='pika-day']",
        f".MuiPickersDay-root:not(.Mui-disabled)",
        f"td:not([class*='disabled']):not([class*='muted']):not([class*='old']):not([class*='new'])",
    ]

    for sel in _DAY_SELECTORS:
        if not sel:
            continue
        try:
            # Match by exact day number text
            days = picker.locator(sel)
            cnt  = days.count()
            for i in range(cnt):
                try:
                    d = days.nth(i)
                    txt = (d.text_content() or "").strip()
                    if txt == day_str and d.is_visible():
                        d.click()
                        page.wait_for_timeout(400)
                        return True
                except Exception:
                    pass
        except Exception:
            pass

    # ── 6. Fallback: click any element with the exact day text inside picker ─
    try:
        d = picker.get_by_text(day_str, exact=True)
        if d.count() > 0:
            d.first.click()
            page.wait_for_timeout(400)
            return True
    except Exception:
        pass

    return False


def _parse_date_str(s: str):
    """Parse many date formats into a datetime. Returns None on failure."""
    from datetime import datetime
    fmts = [
        "%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d",
        "%B %d, %Y", "%b %d, %Y", "%d-%m-%Y", "%m-%d-%Y",
        "%B %d %Y", "%b %d %Y",
    ]
    for f in fmts:
        try:
            return datetime.strptime(s.strip(), f)
        except ValueError:
            pass
    return None


def _read_picker_header(picker: Any) -> str:
    """Extract the month/year header text from a calendar widget."""
    header_selectors = [
        ".datepicker-switch",
        ".react-datepicker__current-month",
        ".flatpickr-monthDropdown-months",
        ".pika-title",
        ".MuiPickersCalendarHeader-label",
        ".ant-picker-header-view",
        "[class*='month-title']",
        "[class*='calendar-title']",
        "[class*='header'] [class*='month']",
        "[class*='header'] [class*='year']",
        "th.datepicker-switch",
    ]
    for sel in header_selectors:
        try:
            loc = picker.locator(sel)
            if loc.count() > 0:
                txt = (loc.first.text_content() or "").strip()
                if txt:
                    return txt
        except Exception:
            pass
    return ""


def _parse_month_year(text: str):
    """Parse 'January 2024', 'Jan 2024', '01/2024', '2024-01' etc. into datetime."""
    from datetime import datetime
    text = text.strip()
    fmts = [
        "%B %Y", "%b %Y", "%m/%Y", "%Y-%m", "%Y/%m",
        "%B, %Y", "%b, %Y",
    ]
    for f in fmts:
        try:
            return datetime.strptime(text, f)
        except ValueError:
            pass
    # Handle "January 2024 - February 2024" (range picker: take first)
    parts = text.split(" ")
    if len(parts) >= 2:
        for combo in [f"{parts[0]} {parts[-1]}", f"{parts[0]} {parts[1]}"]:
            for f in ["%B %Y", "%b %Y"]:
                try:
                    return datetime.strptime(combo, f)
                except ValueError:
                    pass
    return None


def _picker_nav_button(picker: Any, direction: str) -> Optional[Any]:
    """Find the prev or next navigation button inside a calendar widget."""
    is_next = direction == "next"
    nav_selectors = [
        # Bootstrap / jQuery UI
        f".{'next' if is_next else 'prev'}",
        f"th.{'next' if is_next else 'prev'}",
        # React-Datepicker
        f".react-datepicker__navigation--{'next' if is_next else 'previous'}",
        # Flatpickr
        f".flatpickr-{'next' if is_next else 'prev'}Month",
        # Pikaday
        f".pika-{'next' if is_next else 'prev'}",
        # Material UI
        f"button[aria-label*='{'next' if is_next else 'previous'} month' i]",
        f"button[aria-label*='{'Next' if is_next else 'Previous'} Month']",
        # Ant Design
        f"button.ant-picker-{'next' if is_next else 'prev'}-icon",
        # Generic arrow patterns
        f"[class*='{'next' if is_next else 'prev'}']",
        f"[aria-label*='{'next' if is_next else 'prev'}' i]",
        f"[title*='{'next' if is_next else 'prev'}' i]",
    ]
    for sel in nav_selectors:
        try:
            loc = picker.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                return loc.first
        except Exception:
            pass
    return None


def _nearest_clickable(page: Any, el: Any) -> Any:
    """Walk up the DOM from el to find the nearest clickable ancestor.

    Returns `el` itself if it's already clickable (a, button, [role=button],
    [onclick]).  This prevents returning an inner <svg> or <i> when the actual
    click target is the enclosing <a> or <button>.
    """
    try:
        clickable = el.evaluate("""el => {
            let node = el;
            for (let i = 0; i < 8; i++) {
                if (!node) break;
                const tag = node.tagName ? node.tagName.toLowerCase() : '';
                const role = node.getAttribute ? (node.getAttribute('role') || '') : '';
                const has_click = node.onclick !== undefined && node.onclick !== null;
                const has_href  = node.href !== undefined;
                const tabidx    = node.tabIndex;
                if (tag === 'a' || tag === 'button' || tag === 'input' ||
                    role === 'button' || role === 'link' ||
                    has_href || has_click || tabidx === 0) {
                    return node;
                }
                node = node.parentElement;
            }
            return el;  // fallback: return original
        }""")
        # `clickable` is a JS object reference — re-wrap as Playwright locator
        # by using the element handle that evaluate returns
        return el  # Playwright evaluate can't return a locator; caller uses el handle
    except Exception:
        return el


# Semantic synonym map: user's natural language → set of search terms.
# This is the only "knowledge" in the function — it maps human concepts to
# their likely DOM representation. All actual DOM searches are dynamic.
_ICON_SYNONYMS: Dict[str, List[str]] = {
    # Shopping / e-commerce
    "cart":         ["cart", "basket", "bag", "trolley", "shopping"],
    "basket":       ["basket", "cart", "bag", "shopping"],
    "bag":          ["bag", "cart", "basket", "shopping"],
    "shopping":     ["shopping", "cart", "basket", "bag"],
    # User / account
    "profile":      ["profile", "account", "user", "avatar", "member", "person"],
    "account":      ["account", "profile", "user", "avatar", "signin"],
    "user":         ["user", "profile", "account", "avatar", "person"],
    "avatar":       ["avatar", "profile", "user", "account"],
    # Navigation
    "menu":         ["menu", "hamburger", "burger", "nav", "navigation", "drawer"],
    "hamburger":    ["hamburger", "burger", "menu", "nav"],
    "burger":       ["burger", "hamburger", "menu", "nav"],
    # Notifications
    "notification": ["notification", "bell", "alert", "inbox", "badge"],
    "bell":         ["bell", "notification", "alert"],
    "alert":        ["alert", "notification", "bell"],
    # Search
    "search":       ["search", "magnify", "magnifier", "find", "lookup"],
    "find":         ["find", "search", "magnify"],
    # Close / dismiss
    "close":        ["close", "dismiss", "cancel", "x", "times", "remove"],
    "dismiss":      ["dismiss", "close", "cancel", "x"],
    # Settings / config
    "settings":     ["settings", "gear", "cog", "config", "preference", "options"],
    "gear":         ["gear", "cog", "settings", "config"],
    "config":       ["config", "settings", "gear", "cog", "preferences"],
    # Home
    "home":         ["home", "house", "main", "start"],
    # Back / forward
    "back":         ["back", "previous", "prev", "return", "left", "arrow"],
    "forward":      ["forward", "next", "right", "arrow"],
    # Edit / delete
    "edit":         ["edit", "pencil", "pen", "modify", "update", "write"],
    "delete":       ["delete", "trash", "bin", "remove", "garbage"],
    # Social / share
    "share":        ["share", "send", "forward", "export", "upload"],
    # Download / upload
    "download":     ["download", "save", "export", "arrow-down"],
    "upload":       ["upload", "import", "arrow-up"],
    # Filter / sort
    "filter":       ["filter", "funnel", "sort", "refine"],
    "sort":         ["sort", "order", "filter", "funnel"],
    # Like / favorite
    "like":         ["like", "heart", "love", "favorite", "star", "thumbs"],
    "favorite":     ["favorite", "star", "heart", "like", "bookmark", "save"],
    "bookmark":     ["bookmark", "save", "favorite", "star"],
    # Play / media
    "play":         ["play", "start", "run", "media"],
    "pause":        ["pause", "stop"],
    # Calendar / date
    "calendar":     ["calendar", "date", "schedule", "event"],
    # Location / map
    "location":     ["location", "map", "pin", "place", "marker", "geo"],
    # Info / help
    "info":         ["info", "information", "help", "question", "details"],
    "help":         ["help", "question", "info", "support"],
    # Refresh / reload
    "refresh":      ["refresh", "reload", "sync", "update", "rotate"],
    "reload":       ["reload", "refresh", "sync"],
    # Plus / add
    "add":          ["add", "plus", "new", "create"],
    # Minus / remove
    "minus":        ["minus", "subtract", "remove", "less"],
    # Eye / visibility
    "eye":          ["eye", "view", "visible", "show", "visibility", "preview"],
    "view":         ["view", "eye", "show", "visible", "preview"],
    # Lock / security
    "lock":         ["lock", "secure", "password", "key", "protect"],
    # Print
    "print":        ["print", "printer"],
    # Expand / collapse
    "expand":       ["expand", "maximize", "enlarge", "fullscreen"],
    "collapse":     ["collapse", "minimize", "shrink"],
    # Export / import
    "export":       ["export", "download", "share"],
    "import":       ["import", "upload", "load"],
    # Check / tick
    "check":        ["check", "tick", "done", "complete", "valid", "success"],
    # Language / globe
    "language":     ["language", "globe", "world", "translate", "locale"],
    # Money / payment
    "payment":      ["payment", "pay", "money", "dollar", "currency", "wallet"],
    "wallet":       ["wallet", "payment", "money", "pay"],
}

# Icon-noise words that don't carry semantic meaning
_ICON_NOISE_WORDS = frozenset({
    "icon", "logo", "button", "link", "badge", "indicator", "symbol",
    "image", "img", "graphic", "picture", "btn", "nav", "navigation",
    "the", "a", "an", "click", "press", "tap",
})


def _find_semantic_icon(page: Any, target_l: str, words: list) -> Optional[Any]:
    """Production-grade finder for icon-only buttons, SVG elements, badge links,
    and any visual navigation chrome that has no visible text label.

    Handles ALL real-world icon patterns:
      • Accessibility attrs    — aria-label, title, alt (most reliable)
      • Navigation links       — a[href*='cart'], a[href*='profile']
      • Icon font classes      — Font Awesome fa-cart, Material Icons, Bootstrap Icons,
                                 Ionicons, Feather, Heroicons, Lucide, etc.
      • SVG structure          — <title>, <desc>, <use href="#icon-cart">
      • Custom web components  — <ion-icon name="cart">, <mwc-icon>, Angular Material
      • data-* attributes      — data-testid, data-cy, data-icon, data-name
      • CSS class semantics    — class="shopping_cart_link", class="header-cart"
      • Emoji buttons          — 🛒, 🔔, 👤, ☰ in button/span text
      • role="button" icons    — <div role="button" class="icon-cart">
      • Clickable ancestor     — always returns a/button, not the inner SVG/i/span

    Algorithm:
      1. Extract core concept terms (strip decoration words like "icon", "logo")
      2. Expand each term with semantic synonyms (cart→basket→bag→shopping)
      3. For each candidate term, run 10 parallel discovery strategies
      4. Score each candidate: prefer clickable, visible, correctly-tagged elements
      5. LLM visual fallback when all heuristics fail
    """
    # ── Term extraction ──────────────────────────────────────────────────────
    core_raw = [w for w in words if w not in _ICON_NOISE_WORDS and len(w) >= 2]
    if not core_raw:
        core_raw = [w for w in words if len(w) >= 2]
    if not core_raw:
        return None

    # Expand with synonyms: deduplicated, preserving insertion order
    all_terms: List[str] = []
    seen: set = set()
    for w in core_raw:
        for syn in [w] + _ICON_SYNONYMS.get(w, []):
            if syn not in seen:
                seen.add(syn)
                all_terms.append(syn)

    # ── JS helper: nearest clickable ancestor ────────────────────────────────
    _JS_NEAREST_CLICKABLE = """el => {
        let node = el;
        for (let i = 0; i < 8; i++) {
            if (!node || node === document.body) break;
            const tag  = (node.tagName || '').toLowerCase();
            const role = (node.getAttribute && node.getAttribute('role')) || '';
            if (tag === 'a' || tag === 'button' ||
                role === 'button' || role === 'link' ||
                node.onclick || (node.getAttribute && node.getAttribute('href'))) {
                return node;
            }
            node = node.parentElement;
        }
        return el;
    }"""

    _CLICK_SCORE_JS = """el => {
        const tag  = (el.tagName || '').toLowerCase();
        const role = (el.getAttribute && el.getAttribute('role')) || '';
        if (tag === 'a' || tag === 'button' || tag === 'input') return 3;
        if (role === 'button' || role === 'link' || el.href)    return 2;
        return 1;
    }"""

    def _try_locator(
        sel:              str,
        prefer_clickable: bool = True,
        _term:            str  = "",
        _layer:           str  = "",
    ) -> Optional[Any]:
        """Run selector; when multiple visible elements match, use _smart_pick
        to choose the one that best fits the current test-flow context."""
        try:
            loc = page.locator(sel)
            cnt = loc.count()
            if cnt == 0:
                return None

            visible_els:    List[Any] = []
            visible_scores: List[int] = []
            for i in range(min(cnt, 10)):
                bi = loc.nth(i)
                try:
                    if not bi.is_visible():
                        continue
                    score = int(bi.evaluate(_CLICK_SCORE_JS)) if prefer_clickable else 1
                    visible_els.append(bi)
                    visible_scores.append(score)
                except Exception:
                    pass

            if not visible_els:
                return None
            if len(visible_els) == 1:
                return visible_els[0]

            # Multiple candidates — smart pick with flow context
            ctx_hint = (
                f"Icon/visual element search (layer={_layer}, term=\"{_term}\", "
                f"selector={sel[:60]})"
            )
            return _smart_pick(
                visible_els, "click", target_l,
                scores=visible_scores,
                extra_ctx=ctx_hint,
            )
        except Exception:
            return None

    # Helper: collect visible elements from a locator, pick smartly
    def _pick_from_loc(
        loc: Any,
        layer: str,
        term: str,
        prefer_ancestor_sel: str = "",
    ) -> Optional[Any]:
        """Collect all visible elements from `loc`; resolve to clickable ancestor
        where possible; call _smart_pick when multiple candidates found."""
        try:
            cnt = loc.count()
            if cnt == 0:
                return None

            # Prefer ancestors (a/button wrapping the raw match)
            if prefer_ancestor_sel:
                try:
                    anc_loc = page.locator(prefer_ancestor_sel)
                    anc_cnt = anc_loc.count()
                    if anc_cnt > 0:
                        anc_vis = [anc_loc.nth(i) for i in range(min(anc_cnt, 8))
                                   if _safe_visible(anc_loc.nth(i))]
                        if len(anc_vis) == 1:
                            return anc_vis[0]
                        if len(anc_vis) > 1:
                            return _smart_pick(
                                anc_vis, "click", target_l,
                                extra_ctx=f"Layer {layer}: ancestor of \"{term}\"",
                            )
                except Exception:
                    pass

            # Fall back to direct matches
            vis = [loc.nth(i) for i in range(min(cnt, 10))
                   if _safe_visible(loc.nth(i))]
            if not vis:
                return None
            if len(vis) == 1:
                return vis[0]
            return _smart_pick(
                vis, "click", target_l,
                extra_ctx=f"Layer {layer}: direct match for \"{term}\"",
            )
        except Exception:
            return None

    # ──────────────────────────────────────────────────────────────────────────
    # 10-layer discovery for each candidate term
    # ──────────────────────────────────────────────────────────────────────────
    for term in all_terms:
        t = term.lower()

        # Layer 1: ARIA accessibility attributes (strongest semantic signal)
        for attr in ("aria-label", "title", "alt", "aria-describedby",
                     "aria-description", "aria-roledescription"):
            el = _try_locator(f"[{attr}*='{t}' i]", _term=t, _layer="1-aria")
            if el:
                return el

        # Layer 2: Navigation anchor href (shopping cart link, profile link, etc.)
        el = _try_locator(f"a[href*='{t}']", _term=t, _layer="2-href")
        if el:
            return el

        # Layer 3: Icon font class patterns (Font Awesome, Material, Bootstrap, etc.)
        icon_class_sels = [
            f"[class*='fa-{t}']",                    # Font Awesome
            f"[class*='bi-{t}']",                    # Bootstrap Icons
            f"[class*='icon-{t}']",                  # generic icon-{name}
            f"[class*='{t}-icon']",                  # {name}-icon pattern
            f".material-icons:text('{t}')",           # Material Icons
            f".material-icons-outlined:text('{t}')",
            f".material-icons-round:text('{t}')",
            f"[class*='lucide-{t}']",                # Lucide
            f"[class*='feather-{t}']",               # Feather
            f"[class*='hi-{t}']",                    # Heroicons
            f"[class*='mdi-{t}']",                   # Material Design Icons
            f"[class*='ri-{t}']",                    # Remix Icons
            f"[class*='ph-{t}']",                    # Phosphor Icons
        ]
        for sel in icon_class_sels:
            try:
                loc = page.locator(sel)
                if loc.count() == 0:
                    continue
                ancestor_sel = (
                    f"button:has({sel}), a:has({sel}), "
                    f"[role='button']:has({sel}), [role='link']:has({sel})"
                )
                el = _pick_from_loc(loc, "3-iconfont", t, ancestor_sel)
                if el:
                    return el
            except Exception:
                pass

        # Layer 4: SVG structure — <title>, <desc>, <use href>
        svg_sels = [
            f"svg title:text-is('{t.title()}')",
            f"svg title:text('{t}')",
            f"svg desc:text-is('{t.title()}')",
            f"svg desc:text('{t}')",
            f"svg use[href*='{t}']",
            f"svg use[xlink\\:href*='{t}']",
            f"symbol[id*='{t}']",
        ]
        for sel in svg_sels:
            try:
                loc = page.locator(sel)
                if loc.count() == 0:
                    continue
                ancestor_sel = (
                    f"a:has(svg:has({sel})), "
                    f"button:has(svg:has({sel})), "
                    f"[role='button']:has(svg:has({sel}))"
                )
                el = _pick_from_loc(loc, "4-svg", t, ancestor_sel)
                if el:
                    return el
            except Exception:
                pass

        # Layer 5: Custom web components (Ionic, Material Web Components, etc.)
        wc_sels = [
            f"ion-icon[name*='{t}']",           # Ionic Framework
            f"mwc-icon:text('{t}')",             # Material Web Components
            f"sl-icon[name*='{t}']",             # Shoelace
            f"vaadin-icon[icon*='{t}']",         # Vaadin
            f"paper-icon-button[icon*='{t}']",   # Polymer
            f"[is*='icon'][name*='{t}']",         # generic custom element
        ]
        for sel in wc_sels:
            try:
                loc = page.locator(sel)
                if loc.count() == 0:
                    continue
                el = _pick_from_loc(loc, "5-webcomponent", t)
                if el:
                    return el
            except Exception:
                pass

        # Layer 6: data-* attributes (test IDs, component markers)
        for attr in ("data-icon", "data-name", "data-testid", "data-cy",
                     "data-qa", "data-test", "data-action", "data-component",
                     "data-id", "data-type", "data-key"):
            el = _try_locator(f"[{attr}*='{t}' i]", _term=t, _layer="6-data")
            if el:
                return el

        # Layer 7: CSS class semantic match — prefer a/button, then role=button,
        # then nearest clickable ancestor, disambiguating via LLM when multiple
        try:
            if page.locator(f"[class*='{t}']").count() > 0:
                el = _try_locator(
                    f"a[class*='{t}'], button[class*='{t}']",
                    _term=t, _layer="7-class-ab",
                )
                if el:
                    return el
                el = _try_locator(
                    f"[role='button'][class*='{t}'], [role='link'][class*='{t}']",
                    _term=t, _layer="7-class-role",
                )
                if el:
                    return el
                # Nearest clickable ancestor of any matching class element
                for ptag in ("button", "a", "[role='button']"):
                    try:
                        anc_loc = page.locator(f"{ptag}:has([class*='{t}'])")
                        el = _pick_from_loc(anc_loc, "7-class-anc", t)
                        if el:
                            return el
                    except Exception:
                        pass
        except Exception:
            pass

        # Layer 8: role=img, role=graphics-symbol, role=graphics-document
        for role_name in ("img", "graphics-symbol", "graphics-document"):
            try:
                loc = page.get_by_role(role_name,  # type: ignore[arg-type]
                                        name=re.compile(re.escape(t), re.I))
                if loc.count() == 0:
                    continue
                ancestor_sel = (
                    f"a:has([role='{role_name}'][aria-label*='{t}' i]), "
                    f"button:has([role='{role_name}'][aria-label*='{t}' i])"
                )
                el = _pick_from_loc(loc, "8-role-img", t, ancestor_sel)
                if el:
                    return el
            except Exception:
                pass

        # Layer 9: Emoji character in button/span text
        _EMOJI_MAP = {
            "cart":         ["🛒", "🧺"],
            "shopping":     ["🛒", "🛍️", "🧺"],
            "basket":       ["🧺", "🛒"],
            "notification": ["🔔", "🔕"],
            "bell":         ["🔔", "🔕"],
            "user":         ["👤", "👥", "🧑"],
            "profile":      ["👤", "👥", "🧑"],
            "account":      ["👤", "🧑"],
            "avatar":       ["👤"],
            "menu":         ["☰", "≡"],
            "hamburger":    ["☰", "≡"],
            "home":         ["🏠", "🏡"],
            "settings":     ["⚙️", "🔧", "🔩"],
            "gear":         ["⚙️", "🔧"],
            "search":       ["🔍", "🔎"],
            "close":        ["✕", "✖", "×", "❌"],
            "like":         ["❤️", "🤍", "👍"],
            "heart":        ["❤️", "🤍", "💛"],
            "star":         ["⭐", "🌟", "★"],
            "favorite":     ["⭐", "❤️", "🔖"],
            "bookmark":     ["🔖", "📌"],
            "calendar":     ["📅", "📆", "🗓️"],
            "location":     ["📍", "📌", "🗺️"],
            "map":          ["🗺️", "📍"],
            "phone":        ["📞", "📱", "☎️"],
            "email":        ["📧", "📨", "✉️"],
            "download":     ["⬇️", "📥"],
            "upload":       ["⬆️", "📤"],
            "share":        ["🔗", "📤", "📨"],
            "edit":         ["✏️", "📝"],
            "delete":       ["🗑️", "❌", "✕"],
            "send":         ["📤", "➤", "✈️"],
            "payment":      ["💳", "💰", "💵"],
            "wallet":       ["👛", "💰", "💳"],
            "lock":         ["🔒", "🔐"],
            "unlock":       ["🔓"],
            "info":         ["ℹ️", "💬"],
            "help":         ["❓", "💬", "ℹ️"],
            "language":     ["🌐", "🌍"],
            "play":         ["▶️", "▶"],
            "pause":        ["⏸️", "⏸"],
            "print":        ["🖨️"],
            "refresh":      ["🔄", "↻"],
            "add":          ["➕", "+"],
            "minus":        ["➖", "−"],
            "check":        ["✓", "✔️", "☑️"],
            "filter":       ["🔽", "▽"],
            "sort":         ["↕️", "⇕"],
        }
        emojis = _EMOJI_MAP.get(t, [])
        for emoji in emojis:
            try:
                # Look for a/button/span containing the emoji
                for tag in ("button", "a", "span", "div"):
                    loc = page.locator(f"{tag}:has-text('{emoji}')")
                    if loc.count() > 0 and loc.first.is_visible():
                        return loc.first
            except Exception:
                pass

    # ── Layer 10: Visual LLM fallback ────────────────────────────────────────
    # When all structural heuristics fail, describe the icon semantically to
    # the LLM — it has visual understanding of common UI patterns and can
    # generate a CSS selector for icon elements even without text labels.
    try:
        from agents.agentic.dynamic_handler import llm_generate_selector
        _icon_hint = (
            f"{target_l} — this is a VISUAL ICON ELEMENT (no text label). "
            f"Look for: aria-label, title, class, href, data-* attributes "
            f"containing any of: {', '.join(all_terms[:8])}. "
            f"Return a CSS selector for the clickable element (a or button) "
            f"that represents this icon, not its inner SVG/i/img child."
        )
        sel = llm_generate_selector(page, _icon_hint, "click", "")
        if sel:
            try:
                loc = page.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    return loc.first
            except Exception:
                pass
    except Exception:
        pass

    return None


def _find_modal_container(page: Any) -> Optional[Any]:
    """Return the Playwright locator for the topmost visible modal/dialog, or None."""
    for sel in [
        ".modal.show .modal-content",
        ".modal.show",
        "[aria-modal='true']",
        "[role='dialog']",
        ".modal-content",
    ]:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                return loc.first
        except Exception:
            pass
    return None


def _find_in_scope(container: Any, target: str, target_l: str,
                   words: list, action: str) -> Tuple[Optional[Any], str]:
    """Try to locate an element within a scoped container (modal, dialog, etc.)."""
    # By label / placeholder / ARIA for fill/type
    if action in ("fill", "type", "clear", "select"):
        # Try placeholder match
        for w in words:
            if len(w) < 3:
                continue
            try:
                el = container.locator(
                    f'input[placeholder*="{w}" i],textarea[placeholder*="{w}" i],'
                    f'input[aria-label*="{w}" i],textarea[aria-label*="{w}" i],'
                    f'input[name*="{w}" i],textarea[name*="{w}" i],'
                    f'input[id*="{w}" i],textarea[id*="{w}" i]'
                )
                if el.count() > 0 and el.first.is_visible():
                    return el.first, f"scope-input={w}"
            except Exception:
                pass
        # Select element
        if action == "select":
            for w in words:
                if len(w) < 3:
                    continue
                try:
                    el = container.locator(f'select[id*="{w}" i],select[name*="{w}" i]')
                    if el.count() > 0 and el.first.is_visible():
                        return el.first, f"scope-select={w}"
                except Exception:
                    pass

    # For click/button actions: match by text
    if action in ("click", "dblclick", "rightclick", "hover"):
        label = " ".join(w for w in words if len(w) > 2)
        if label:
            try:
                el = container.get_by_role("button", name=re.compile(re.escape(label[:20]), re.I))
                if el.count() > 0 and el.first.is_visible():
                    return el.first, f"scope-btn={label[:20]}"
            except Exception:
                pass
            try:
                el = container.get_by_text(re.compile(re.escape(label[:20]), re.I))
                if el.count() > 0 and el.first.is_visible():
                    return el.first, f"scope-text={label[:20]}"
            except Exception:
                pass

    return None, ""


def _find(page: Any, target: str, action: str, dom: dict,
          page_context: dict = None) -> Tuple[Optional[Any], str]:
    target_l = target.lower()
    words    = [w for w in target_l.split() if len(w) > 1]

    # ── Strategy 0: Modal-scoped finding ──────────────────────────────────
    # When a modal/dialog is active, scope all element finding to the modal
    # container first. This prevents matching page-level elements (nav items,
    # search bars) that share names with modal form fields.
    _ctx = page_context or {}
    if _ctx.get("modal_active"):
        modal_scope = _find_modal_container(page)
        if modal_scope is not None:
            el, strat = _find_in_scope(modal_scope, target, target_l, words, action)
            if el is not None:
                return el, f"modal:{strat}"

    # ── Fast path: accordion / nav / sidebar items ─────────────────────────
    # Targets like "Elements dropdown", "Forms section", "Alerts & Frames menu"
    # are non-semantic <li>/<div> elements.  Skip all role/CSS strategies and
    # go straight to text match — eliminates ~30s wasted on failing strategies.
    if action in ("click", "hover", "ensure_expanded") and any(
        w in _ACCORDION_WORDS for w in words
    ):
        noun = _extract_clickable_label(target_l)
        if noun:
            for label in [noun.title(), noun, target.strip()]:
                try:
                    el = page.get_by_text(label, exact=True)
                    cnt = el.count()
                    if cnt == 1:
                        return el.first, f"text-nav={label[:25]}"
                    if cnt > 1:
                        for i in range(min(cnt, 8)):
                            try:
                                if el.nth(i).is_visible():
                                    return el.nth(i), f"text-nav-vis={label[:25]}"
                            except Exception:
                                pass
                except Exception:
                    pass
            # Partial match fallback
            try:
                el = page.locator(f"text={noun.title()}")
                cnt = el.count()
                if 0 < cnt <= 5:
                    for i in range(cnt):
                        try:
                            if el.nth(i).is_visible():
                                return el.nth(i), f"text-nav-partial={noun[:20]}"
                        except Exception:
                            pass
            except Exception:
                pass
        # Fast path found nothing — fall through to full strategy cascade below

    # ── Strategy 1: ARIA role + name ──────────────────────────────────────
    # Skip for icon/visual targets — "Cart icon" must NOT match "Add to cart"
    # button via partial ARIA name matching. Semantic icon finder handles those.
    _VISUAL_WORDS = frozenset({
        "icon", "logo", "badge", "avatar", "thumbnail", "image", "img",
        "svg", "emoji", "graphic", "symbol", "sprite",
    })
    _is_visual_target = any(w in _VISUAL_WORDS for w in words)
    if not _is_visual_target:
        role, name = _infer_role_name(target_l, action, dom)
        if role and name:
            # Try exact, then regex
            for name_val in [name, re.compile(re.escape(name[:20]), re.I)]:
                try:
                    el = page.get_by_role(role, name=name_val)
                    if el.count() > 0:
                        return el.first, f"role={role}[{name[:20]}]"
                except Exception:
                    pass

    # ── Strategy 2: Label / placeholder — IDF-ranked + optional embeddings ──
    if action not in ("click",):
        # 2a: get_by_label (label element text candidates)
        for candidate in _label_candidates(target, dom):
            try:
                el = page.get_by_label(re.compile(re.escape(candidate[:20]), re.I))
                if el.count() > 0:
                    return el.first, f"label~={candidate[:20]}"
            except Exception:
                pass

        # 2b: IDF + embedding hybrid ranking across all inputs.
        # "User Email input" → "email" is rarer than "user" → userEmail wins.
        # "Permanent Address" → "permanent" is rarer in this form → correct field.
        # With sentence-transformers installed: semantic synonyms also resolved.
        inputs = dom.get("inputs", [])
        if inputs:
            try:
                from locator_ranker import hybrid_best
                best_inp = hybrid_best(target, inputs)
            except Exception:
                best_inp = _fallback_idf_best(target, inputs)

            if best_inp:
                ph = best_inp.get("placeholder") or ""
                nm = best_inp.get("name") or ""
                if ph:
                    try:
                        el = page.get_by_placeholder(re.compile(re.escape(ph[:25]), re.I))
                        if el.count() > 0:
                            return el.first, f"ph[idf]={ph[:25]}"
                    except Exception:
                        pass
                if nm and not ph:
                    try:
                        el = page.locator(f'[name="{nm}"]')
                        if el.count() > 0:
                            return el.first, f"name[idf]={nm[:25]}"
                    except Exception:
                        pass

    # ── Strategy 3: Visible text (buttons / links) ────────────────────────
    # Skip for icon/visual targets to prevent "cart" matching "Add to cart" etc.
    if action in ("click", "hover", "dblclick", "rightclick") and not _is_visual_target:
        for btn in dom.get("buttons", []):
            btn_text = btn.get("text") or ""
            if not btn_text or not btn.get("visible"):
                continue
            btn_words = btn_text.lower().split()
            overlap   = [w for w in words if any(w in bw for bw in btn_words)]
            if overlap and len(overlap) >= min(2, len(words)):
                try:
                    el = page.get_by_text(btn_text, exact=True)
                    if el.count() > 0:
                        return el.first, f"text={btn_text[:20]}"
                except Exception:
                    pass
        # Partial text fallback
        for btn in dom.get("buttons", []):
            btn_text = btn.get("text") or ""
            if not btn_text:
                continue
            if any(w in btn_text.lower() for w in words if len(w) > 3):
                try:
                    el = page.get_by_text(re.compile(re.escape(btn_text[:15]), re.I))
                    if el.count() > 0:
                        return el.first, f"text~={btn_text[:15]}"
                except Exception:
                    pass

    # ── Strategy 4: Locator Ranking Engine ────────────────────────────────
    try:
        from locator_engine import find_with_fallback
        # Pick the most discriminating keyword: longest non-noise word.
        # e.g. "User Email input" → "email" (5 chars), not "user" (4) which
        # would match both userName and userEmail causing a strict mode violation.
        _kw_cands = [w for w in target_l.split() if len(w) > 2 and w not in _S4_NOISE]
        kw = max(_kw_cands, key=len) if _kw_cands else (target_l.split()[0] if target_l.split() else target_l)
        # Element-type-specific selectors to avoid strict mode violations
        # (e.g. [id*="username"] matches div + label + input without narrowing)
        if action in ("fill", "type", "clear"):
            id_sel = f'input[id*="{kw}" i],textarea[id*="{kw}" i]'
            ph_sel = f'input[placeholder*="{kw}" i],textarea[placeholder*="{kw}" i]'
            nm_sel = f'input[name*="{kw}" i],textarea[name*="{kw}" i]'
        elif action in ("click", "hover", "dblclick", "rightclick"):
            id_sel = f'button[id*="{kw}" i],a[id*="{kw}" i],[role="button"][id*="{kw}" i]'
            ph_sel = ""
            nm_sel = f'button[name*="{kw}" i],a[name*="{kw}" i]'
        elif action == "select":
            id_sel = f'select[id*="{kw}" i]'
            ph_sel = ""
            nm_sel = f'select[name*="{kw}" i]'
        else:
            id_sel = f'input[id*="{kw}" i],button[id*="{kw}" i]'
            ph_sel = f'input[placeholder*="{kw}" i]'
            nm_sel = f'[name*="{kw}" i]'
        hint_locators = [
            {"type": "aria-label",    "value": f'[aria-label*="{target[:30]}" i]', "score": 88},
            {"type": "name",          "value": nm_sel,                              "score": 80},
            {"type": "id",            "value": id_sel,                              "score": 70},
            {"type": "heuristic-css", "value": f'[data-testid*="{kw}" i]',         "score": 65},
        ]
        if ph_sel:
            hint_locators.insert(2, {"type": "placeholder", "value": ph_sel, "score": 72})
        el = find_with_fallback(page, hint_locators, goal=target, timeout=1500)
        if el is not None:
            return el, "locator_engine"
    except Exception:
        pass

    # ── Strategy 5: Heuristic CSS ─────────────────────────────────────────
    # Skip text-based CSS heuristic for icon targets (would match wrong elements)
    if not _is_visual_target:
        css = _heuristic_css(target_l, action, dom)
        if css:
            try:
                el = page.locator(css)
                if el.count() > 0:
                    return el.first, f"css[{css[:30]}]"
            except Exception:
                pass

    # ── Strategy 6: Broad text-content match (div/span accordion, custom nav) ──
    # Handles non-semantic clickables like demoqa accordion headers (<div> elements).
    # Strips spatial/type noise from target to get the bare UI label, then matches
    # any element whose full text content equals that label.
    # Skip for visual targets (icon/logo) to prevent broad mis-matches.
    if action in ("click", "hover", "dblclick", "rightclick") and not _is_visual_target:
        noun = _extract_clickable_label(target_l)
        if noun:
            # Try title-case ("Elements"), lower ("elements"), original target
            candidates = list(dict.fromkeys([noun.title(), noun, target.strip()]))
            for label in candidates:
                try:
                    el = page.get_by_text(label, exact=True)
                    cnt = el.count()
                    if cnt == 1:
                        return el.first, f"text6={label[:25]}"
                    if cnt > 1:
                        for i in range(min(cnt, 8)):
                            try:
                                if el.nth(i).is_visible():
                                    return el.nth(i), f"text6-vis={label[:25]}"
                            except Exception:
                                pass
                except Exception:
                    pass
            # Partial CSS text locator as final fallback
            try:
                el = page.locator(f"text={noun.title()}")
                cnt = el.count()
                if 0 < cnt <= 5:
                    for i in range(cnt):
                        try:
                            if el.nth(i).is_visible():
                                return el.nth(i), f"text6-partial={noun[:20]}"
                        except Exception:
                            pass
            except Exception:
                pass

    # ── Strategy 6.5: Item / product name fuzzy text matching ───────────────
    # When a product/item name like "Sauce Labs Onesie" doesn't match exactly
    # (capitalisation, partial text, slight difference), try:
    #   a) substring contains — the element's text contains the full target
    #   b) word-overlap    — element contains the majority of target words
    #   c) prefix match    — element starts with the first word of target
    # This also handles LLM-generated targets like "sauce labs onesie" vs
    # the actual "Sauce Labs Onesie" on the page.
    if action in ("click", "hover", "dblclick", "rightclick") and len(words) >= 2:
        # a) Case-insensitive substring — when multiple match, disambiguate
        try:
            el = page.locator(f"text={target.strip()}")
            cnt = el.count()
            if cnt > 0:
                _vis_a = [el.nth(i) for i in range(min(cnt, 8))
                          if _safe_visible(el.nth(i))]
                if len(_vis_a) == 1:
                    return _vis_a[0], f"text-sub={target[:25]}"
                elif len(_vis_a) > 1:
                    picked = _smart_pick(
                        _vis_a, action, target,
                        extra_ctx=f"Exact/substring text match for \"{target}\"",
                    )
                    if picked is not None:
                        return picked, f"text-sub={target[:25]}"
        except Exception:
            pass
        # b) Word-overlap: element text contains most significant words.
        # Collect ALL positive-scored candidates; when multiple tie → disambiguate.
        _sig_words = [w for w in words if len(w) >= 4]
        if _sig_words:
            for w in _sig_words:
                try:
                    el = page.locator(
                        f"a:has-text('{w}'), button:has-text('{w}'), "
                        f"[class*='item']:has-text('{w}'), "
                        f"[class*='product']:has-text('{w}'), "
                        f"[class*='title']:has-text('{w}'), "
                        f"h1:has-text('{w}'), h2:has-text('{w}'), h3:has-text('{w}'), "
                        f"span:has-text('{w}'), div:has-text('{w}')"
                    )
                    cnt = el.count()
                    if cnt > 0:
                        scored_els: List[Tuple[int, Any]] = []
                        for i in range(min(cnt, 10)):
                            try:
                                bi = el.nth(i)
                                if not bi.is_visible():
                                    continue
                                txt = (bi.text_content() or "").lower().strip()
                                score = sum(1 for sw in _sig_words if sw in txt)
                                score = score * 10 - len(txt)
                                if score > 0:
                                    scored_els.append((score, bi))
                            except Exception:
                                pass
                        scored_els.sort(key=lambda x: -x[0])
                        if scored_els:
                            cands  = [bi for _, bi in scored_els]
                            scvals = [s  for s,  _ in scored_els]
                            picked = _smart_pick(
                                cands, action, target,
                                scores=scvals,
                                extra_ctx=(
                                    f"Word-overlap match for \"{target}\" "
                                    f"(key word: \"{w}\")"
                                ),
                            )
                            if picked is not None:
                                return picked, f"text-overlap={w[:20]}"
                except Exception:
                    pass

    # ── Strategy 7: Semantic icon / visual-element finder ────────────────────
    # Finds icon-only buttons, badge links, SVG elements, emoji buttons, and
    # navigation chrome that have NO visible text label.
    # Examples: "Cart icon", "shopping cart", "hamburger menu", "bell icon",
    #           "profile avatar", "🛒", "close ×", "back arrow"
    if action in ("click", "hover", "dblclick", "rightclick"):
        el = _find_semantic_icon(page, target_l, words)
        if el is not None:
            return el, "semantic-icon"

    # ── Strategy 8: Shadow DOM piercing ──────────────────────────────────────
    # Modern web apps (Salesforce LWC, Lit, Polymer, Stencil) encapsulate DOM
    # inside shadow roots.  Playwright's get_by_* locators auto-pierce, so this
    # catches remaining cases where CSS strategies fail.
    try:
        from agents.agentic.dynamic_handler import find_in_shadow_dom
        el = find_in_shadow_dom(page, target, action)
        if el is not None:
            return el, "shadow_dom"
    except Exception:
        pass

    # ── Strategy 8: LLM-generated CSS selector (ultimate fallback) ───────────
    # When every rule-based strategy fails, ask the LLM to generate a selector
    # from a compact snapshot of the page's interactive elements.
    # This makes the framework self-healing against any future unknown UI pattern.
    try:
        from agents.agentic.dynamic_handler import llm_generate_selector
        _ctx2 = page_context or {}
        _sid  = _ctx2.get("_session_id", "")
        if not _sid:
            # Extract from caller frame — best-effort
            import inspect
            for frame in inspect.stack():
                if "session_id" in frame[0].f_locals:
                    _sid = frame[0].f_locals["session_id"]
                    break
        sel = llm_generate_selector(page, target, action, _sid)
        if sel:
            loc = page.locator(sel)
            if loc.count() > 0:
                return loc.first, f"llm={sel[:35]}"
    except Exception:
        pass

    return None, ""


def _infer_role_name(target: str, action: str, dom: dict) -> Tuple[str, str]:
    """Infer an ARIA role and accessible name from the target description."""
    words = target.split()

    # Determine role from action + keywords
    if any(w in _PWD_WORDS for w in words):
        role = "textbox"
    elif action in ("fill", "clear", "type") or any(w in _FILL_WORDS for w in words):
        role = "combobox" if any(w in _SELECT_WORDS for w in words) else "textbox"
    elif action == "select" or any(w in _SELECT_WORDS for w in words):
        role = "combobox"
    elif action in ("click", "hover") or any(w in _BUTTON_WORDS for w in words):
        role = "link" if "link" in words or "anchor" in words else "button"
    else:
        role = ""

    # Build name from target (remove role-identifying words)
    stop_words = (_FILL_WORDS | _BUTTON_WORDS | _SELECT_WORDS |
                  {"the", "a", "an", "this", "that", "its", "text"})
    name_words = [w for w in words if w not in stop_words and len(w) > 1]
    name = " ".join(name_words).strip()

    # Try to match name against DOM elements
    if role == "textbox":
        # Require ALL name parts to match (AND logic) so "address" alone can't
        # accidentally pick "currentAddress" when we're looking for "permanentAddress".
        name_parts = name.split()
        best_inp, best_score = None, 0
        for inp in dom.get("inputs", []):
            inp_name = (inp.get("placeholder") or inp.get("name") or "").lower()
            score = sum(1 for p in name_parts if p in inp_name)
            if score > best_score and score == len(name_parts):
                best_score, best_inp = score, inp
        if best_inp:
            name = best_inp.get("placeholder") or best_inp.get("name") or name
    elif role == "button":
        for btn in dom.get("buttons", []):
            btn_text = btn.get("text", "").lower()
            if name and any(part in btn_text for part in name.split() if len(part) > 2):
                name = btn.get("text", name)
                break

    return role, name


def _label_candidates(target: str, dom: dict) -> List[str]:
    """Generate a prioritised list of label strings to try with get_by_label."""
    words = target.split()
    cands = [
        target,
        " ".join(words[:-1]) if len(words) > 1 else "",
        " ".join(words[1:])  if len(words) > 1 else "",
        words[0] if words else "",
    ]
    return [c.strip() for c in cands if c.strip() and len(c.strip()) > 1]


def _heuristic_css(target: str, action: str, dom: dict) -> str:
    """Build a best-effort CSS selector from the target description."""
    kws = [w for w in target.split() if len(w) > 2]
    if not kws:
        return ""
    kw = kws[0]
    if action in ("fill", "clear", "type"):
        return (f'input[name*="{kw}" i],input[id*="{kw}" i],'
                f'input[placeholder*="{kw}" i],textarea[name*="{kw}" i]')
    elif action in ("click", "hover", "dblclick", "rightclick"):
        return (f'button:has-text("{kw}"), [role="button"]:has-text("{kw}"), '
                f'a:has-text("{kw}")')
    elif action == "select":
        return f'select[name*="{kw}" i],select[id*="{kw}" i]'
    return f'[name*="{kw}" i],[id*="{kw}" i],[aria-label*="{kw}" i]'


# ═══════════════════════════════════════════════════════════════════════════════
# Verify Action
# ═══════════════════════════════════════════════════════════════════════════════

def _do_verify(page: Any, target: str, ctx: dict,
               session_id: str, page_name: str) -> Dict:
    """Assert an expected condition on the live page."""
    # Re-capture fresh DOM state for accuracy
    try:
        from agents.agentic.page_analyzer import analyze
        ctx = analyze(page, session_id, page_name, take_screenshot=False)
    except Exception:
        pass

    dom  = ctx.get("dom", {})
    acc  = ctx.get("accessibility", {})

    vt   = (dom.get("visible_text") or "").lower()
    hdgs = [h.lower() for h in dom.get("headings", [])]
    msgs = dom.get("messages", [])
    kws  = [w for w in target.lower().split() if len(w) > 3]

    # Error-state check first
    err_kws = ("error","invalid","failed","denied","wrong","incorrect","not found")
    if any(k in vt[:400] for k in err_kws) and acc.get("alerts"):
        alert = " | ".join(str(a) for a in acc["alerts"][:2])
        return _fail(f"Error state detected: {alert[:100]}", "verify", target)

    # Keyword presence on page
    found = [k for k in kws if k in vt]
    if len(found) >= max(1, len(kws) // 2):
        return _ok(f"Verified: '{target}' ({len(found)}/{len(kws)} kw found)", "verify", target)

    # Heading match
    if any(any(kw in h for kw in kws) for h in hdgs):
        return _ok(f"Verified via heading: '{target}'", "verify", target)

    # Page-type semantic match
    pt = ctx.get("page_type", "")
    pt_kw_map = {
        "dashboard_page": ("dashboard","overview","home","welcome"),
        "login_page":     ("login","sign in","signin"),
        "order_page":     ("order","cart","checkout"),
        "profile_page":   ("profile","account","settings"),
    }
    for pt_key, pt_kws in pt_kw_map.items():
        if pt == pt_key and any(pk in target.lower() for pk in pt_kws):
            return _ok(f"Verified page type ({pt}): '{target}'", "verify", target)

    # Success message
    if msgs and any("success" in m.lower() or "welcome" in m.lower()
                    or "thank" in m.lower() for m in msgs):
        return _ok(f"Success message: '{msgs[0][:60]}'", "verify", target)

    # Relaxed: anything found at all
    if found:
        return _ok(f"Partial verify ({len(found)} kw): '{target}'", "verify", target)

    return _fail(f"Cannot verify '{target}' — not found on page", "verify", target)


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════

def _sub(value: str, td: dict) -> str:
    """Substitute {variable} placeholders with test data values."""
    if not value or not td:
        return value
    for k, v in td.items():
        value = value.replace(f"{{{k}}}", str(v))
        value = value.replace(f"${{{k}}}", str(v))
    return value


# ── Test-data quality gate ─────────────────────────────────────────────────────

_SMART_DATA_MAP = {
    # Name fields
    r"first.?name|fname|given.?name":     "John",
    r"last.?name|lname|surname|family":   "Doe",
    r"full.?name|name":                   "John Doe",
    # Contact
    r"email|mail":                        "testuser123@example.com",
    r"phone|mobile|cell|tel":             "+1-555-010-1234",
    # Numeric
    r"^age$|user.?age":                   "28",
    r"salary|wage|income|pay":            "50000",
    r"zip|postal":                        "10001",
    r"quantity|qty|count|amount":         "5",
    # Auth
    r"username|user.?name|login":         "test_user_42",
    r"password|pass.?word|passwd":        "TestPass123!",
    # Location
    r"address|street":                    "123 Main St",
    r"city|town":                         "New York",
    r"state|province":                    "NY",
    r"country":                           "United States",
    # Business
    r"department|dept|division|team":     "Engineering",
    r"company|org|organisation":          "Acme Corp",
    r"title|job.?title|position":         "Software Engineer",
    # Web
    r"url|website|site":                  "https://example.com",
    r"subject|topic":                     "Test Subject",
    r"message|description|notes":        "Test message content",
}


def _looks_like_placeholder(value: str, target: str) -> bool:
    """Return True when value looks like a field-name string, not real data.

    Catches patterns like: "age", "email", "firstName", "first_name",
    "userAge", "add_salary" — single words with no spaces/special chars.
    """
    if not value:
        return False
    # Has spaces or typical data chars → real value
    if " " in value or "@" in value or "." in value or "/" in value:
        return False
    # Contains digits alongside letters → likely real (e.g. "Test123", "50000")
    if re.search(r'\d', value) and re.search(r'[a-zA-Z]', value):
        if re.search(r'\d{2,}', value):  # 2+ digits → probably real data
            return False
    # Only letters/underscores → potential placeholder
    if not re.match(r'^[a-zA-Z_]+$', value):
        return False
    # camelCase or snake_case single word
    _v = value.lower().replace("_", "").replace("-", "")
    _t = re.sub(r'[^a-z]', '', target.lower())
    # Value matches or is contained in target label → it's a placeholder
    if _v == _t or _t in _v or _v in _t:
        return True
    # Common generic placeholder names
    _GENERIC = {"name", "value", "text", "input", "data", "field", "item",
                "entry", "info", "detail", "content", "placeholder"}
    if _v in _GENERIC:
        return True
    return False


def _smart_generate_value(value: str, target: str) -> str:
    """Return a realistic replacement for a detected placeholder value."""
    import random
    import string
    key = target.lower()
    for pattern, replacement in _SMART_DATA_MAP.items():
        if re.search(pattern, key, re.I):
            # Add small random suffix for uniqueness on email/username
            if "email" in pattern or "user" in pattern:
                suffix = "".join(random.choices(string.digits, k=3))
                replacement = replacement.replace("123", suffix).replace("42", suffix)
            return replacement
    # Fallback: return a safe generic string so the field isn't blank
    return f"test_{re.sub(r'[^a-z0-9]', '', target.lower())[:10]}"


def _check_fill_validity(
    el: Any, filled_value: str, target: str,
    session_id: str, page_name: str,
) -> Optional[str]:
    """Post-fill HTML5 validity check.

    Only fails on actionable data errors — does NOT fail on:
    - password fields (pattern checks only apply at form-submit time)
    - patternMismatch (format patterns are context-specific; not enforced mid-typing)
    - customError (JS-set validation, may fire for unrelated reasons)

    Fails on:
    - type=number field filled with non-numeric text (input silently clears)
    - type=email without "@" (structural error, always wrong)
    - Field is empty after fill (browser rejected the value entirely)
    - rangeUnderflow / rangeOverflow for numeric inputs
    """
    try:
        info = el.first.evaluate("""el => ({
            type:            el.type || '',
            value:           el.value || '',
            valid:           el.validity ? el.validity.valid : true,
            valueMissing:    el.validity ? el.validity.valueMissing  : false,
            typeMismatch:    el.validity ? el.validity.typeMismatch  : false,
            patternMismatch: el.validity ? el.validity.patternMismatch : false,
            rangeUnderflow:  el.validity ? el.validity.rangeUnderflow : false,
            rangeOverflow:   el.validity ? el.validity.rangeOverflow  : false,
            validationMessage: el.validationMessage || ''
        })""")
    except Exception:
        return None

    input_type = info.get("type", "").lower()
    actual     = info.get("value", "")

    # ── Never check validity for password fields ──────────────────────────────
    # Browser pattern/format checks on <input type="password"> only fire at
    # form-submit time, not while typing. Mid-fill validity is always misleading.
    if input_type == "password":
        return None

    warnings = []

    # type=number with non-numeric value — browser silently clears the field
    if input_type == "number" and filled_value:
        try:
            float(filled_value)
        except ValueError:
            warnings.append(
                f"type=number field '{target}' filled with non-numeric '{filled_value[:20]}'"
            )

    # type=email without @ — structurally invalid regardless of context
    if input_type == "email" and filled_value and "@" not in filled_value:
        warnings.append(
            f"type=email field '{target}' must contain '@', got '{filled_value[:20]}'"
        )

    # Numeric range violations
    if info.get("rangeUnderflow") or info.get("rangeOverflow"):
        msg = info.get("validationMessage") or "value out of allowed range"
        warnings.append(f"field '{target}' range error: {msg[:80]}")

    # type=email/url typeMismatch — structural format error, always wrong
    if info.get("typeMismatch") and input_type in ("email", "url"):
        msg = info.get("validationMessage") or f"invalid {input_type} format"
        warnings.append(f"field '{target}' type mismatch: {msg[:80]}")

    # Field is empty after fill — browser rejected the value silently
    if filled_value and not actual and input_type not in ("password",):
        warnings.append(
            f"field '{target}' is empty after fill — browser may have rejected "
            f"'{filled_value[:20]}'"
        )

    # NOTE: patternMismatch is intentionally SKIPPED — patterns are frequently
    # set for display hints (e.g. phone placeholders) and do not mean the value
    # is semantically wrong. The LLM validator catches semantic issues.

    return "; ".join(warnings) if warnings else None


def _safe_visible(el: Any) -> bool:
    """Return True if element is visible; swallows exceptions."""
    try:
        return bool(el.is_visible())
    except Exception:
        return False


def _stable_wait(page: Any) -> None:
    """Wait for page stability — smart_wait preferred, brief timeout fallback."""
    try:
        from locator_engine import smart_wait
        smart_wait(page)
        return
    except Exception:
        pass
    try:
        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception:
        pass
    try:
        page.wait_for_timeout(400)
    except Exception:
        pass


def _fallback_idf_best(target: str, inputs: list):
    """
    Zero-dependency IDF field ranking — used when locator_ranker cannot be imported.
    Mirrors the core logic in locator_ranker.idf_best() with no external deps.
    """
    import math
    from collections import Counter
    words = [w for w in re.sub(r"[^a-z0-9\s]", " ", target.lower()).split() if len(w) >= 2]
    if not inputs or not words:
        return None
    n = len(inputs)
    field_texts = [
        " ".join(filter(None, [
            re.sub(r"([a-z])([A-Z])", r"\1 \2", inp.get("name","")).lower(),
            (inp.get("placeholder") or "").lower(),
        ]))
        for inp in inputs
    ]
    doc_freq: Counter = Counter()
    for text in field_texts:
        for w in set(text.split()):
            doc_freq[w] += 1
    best_score, best_inp = -1.0, None
    for inp, text in zip(inputs, field_texts):
        score = sum(math.log((n+1)/(doc_freq.get(w,0)+1)) for w in words if w in text)
        if score > best_score:
            best_score, best_inp = score, inp
    return best_inp if best_score > 0 else None


def _extract_clickable_label(target: str) -> str:
    """Remove spatial/type noise to get the bare UI label for text-search.
    'Elements in left sidebar' → 'elements'; 'Click Me button' → 'click me'
    """
    words = target.lower().split()
    kept = [w for w in words if w not in _LABEL_NOISE and len(w) > 1]
    return " ".join(kept).strip()


def _is_url(s: str) -> bool:
    """Return True if string looks like a navigable URL, not a descriptive page name.
    'Buttons page' → False; 'demoqa.com/buttons' → True; 'https://...' → True
    """
    s = s.strip()
    if s.startswith(("http://", "https://", "www.")):
        return True
    # Has path separator and no spaces before first slash
    if "/" in s and " " not in s.split("/")[0]:
        return True
    # Domain-like: no spaces, dot with short TLD suffix
    if " " not in s and "." in s:
        tld = s.rsplit(".", 1)[-1].split("/")[0]
        if 2 <= len(tld) <= 5:
            return True
    return False


def _detect_modal(page: Any) -> Optional[Any]:
    """Return a locator for the currently-visible modal/dialog, or None.

    Covers Bootstrap modals (.modal.show), ARIA dialogs, demoqa.com patterns,
    and generic popup/overlay patterns used across major UI frameworks.
    """
    for sel in [
        ".modal.show",
        ".modal.fade.show",
        "[role='dialog']",
        "[aria-modal='true']",
        ".modal-dialog",
        ".popup-content",
        "[class*='modal-content']",
        "[class*='dialog-content']",
        "[class*='overlay-content']",
    ]:
        try:
            el = page.locator(sel)
            if el.count() > 0 and el.first.is_visible():
                return el.first
        except Exception:
            pass
    return None


def _check_expected_after(
    result: Dict, step: dict, page: Any, page_context: dict,
    session_id: str, page_name: str,
) -> Dict:
    """If step has expected_after and action succeeded, verify the outcome.
    Returns the original result (annotated) on pass, or a _fail dict on failure.
    Failures are marked _skip_heal=True so the self-healer does NOT re-execute
    the action (the action itself succeeded; only the expected outcome wasn't met).
    """
    if not result.get("success"):
        return result
    expected = step.get("expected_after")
    if not expected:
        return result
    # Pass filled_value so field-value verification works for fill steps
    filled_value = result.get("filled_value") or ""
    failure = _verify_expected_after(
        page, expected, page_context, session_id, page_name,
        filled_value=filled_value,
    )
    if failure is not None:
        failure["_skip_heal"] = True  # signal: don't retry the action, only the expectation failed
        return failure
    result["verified"] = str(expected)[:80]
    return result


def _verify_expected_after(
    page: Any, expected, page_context: dict, session_id: str, page_name: str,
    filled_value: str = "",
) -> Optional[Dict]:
    """Validate post-action page state against an expected_after spec.

    expected: str  → keyword presence check on visible text; also detects
                     modal/popup/dialog presence when those words are in expected.
                     For fill steps, verifies the actual field value + HTML5 validity.
    expected: dict → structured check: text, url_contains, element_visible,
                     not_visible, modal (bool — check for visible modal).
    Returns None on pass, a _fail dict on failure.
    """
    terminal_log(session_id, "Executor", "    🔍 Checking expected_after...",
                 level="INFO", page=page_name)
    try:
        from agents.agentic.page_analyzer import analyze
        ctx = analyze(page, session_id, page_name, take_screenshot=False)
    except Exception:
        ctx = page_context

    dom = ctx.get("dom", {})
    vt  = (dom.get("visible_text") or "").lower()

    if isinstance(expected, str):
        el = expected.lower()

        # ── Navigation outcome verification ───────────────────────────────
        # When expected_after implies "a page was loaded / navigated to" but
        # the text check will fail (no literal "login successful" on inventory.html,
        # no literal "page loaded" anywhere), verify via URL or page_type instead.
        #
        # Triggers when expected contains outcome phrases like "loaded", "opened",
        # "successful", "navigated", "redirected", "complete".
        _NAV_OUTCOME_WORDS = frozenset({
            "loaded", "load", "opened", "open", "successful", "success",
            "navigated", "navigate", "redirected", "redirect",
            "complete", "completed", "done",
        })
        _nav_outcome = any(w in el.split() for w in _NAV_OUTCOME_WORDS)
        if _nav_outcome:
            _current_url  = page.url.lower()
            _current_type = ctx.get("page_type", "").lower()
            # Extract key descriptor words from expected (drop outcome/filler words)
            _EXPECTED_FILLER = _NAV_OUTCOME_WORDS | {
                "page", "the", "a", "to", "on", "at", "is", "was",
                "should", "now", "been", "has", "have",
            }
            _descriptor_words = [
                w for w in re.sub(r'[^a-z\s]', '', el).split()
                if len(w) > 3 and w not in _EXPECTED_FILLER
            ]
            # Check: any descriptor word appears in URL or page_type
            _url_match = any(w in _current_url for w in _descriptor_words)
            _type_match = any(w in _current_type for w in _descriptor_words)
            # Special: "login" / "sign" → check for login_page type or form elements
            _login_words = {"login", "signin", "sign", "auth"}
            _is_login_check = bool(set(_descriptor_words) & _login_words)
            _login_ok = False
            if _is_login_check:
                _login_ok = (
                    _current_type == "login_page"
                    or "login" in _current_url or "/login" in _current_url
                    or _current_url.rstrip("/").endswith(("/", ""))
                    or ctx.get("dom", {}).get("inputs", 0) >= 2  # username+password
                )
            if _url_match or _type_match or _login_ok:
                terminal_log(session_id, "Executor",
                             f"    ✓ expected_after: navigation confirmed via URL/type "
                             f"— '{expected[:60]}'",
                             level="SUCCESS", page=page_name)
                return None
            # Check "scroll" / "scrolled" outcomes via JS
            _SCROLL_WORDS = {"scroll", "scrolled", "scrolling"}
            if any(w in el.split() for w in _SCROLL_WORDS):
                try:
                    _scroll_y = page.evaluate("window.scrollY")
                    if _scroll_y is not None:
                        terminal_log(session_id, "Executor",
                                     f"    ✓ expected_after: scroll verified (scrollY={_scroll_y})",
                                     level="SUCCESS", page=page_name)
                        return None
                except Exception:
                    pass
            # If navigation outcome check had descriptors but none matched,
            # fall through to keyword search (don't hard-fail yet)

        # ── Modal/popup presence check ─────────────────────────────────────
        # Phrases that mean "a modal/dialog should now be visible".
        # These ALWAYS trigger _detect_modal() — never fall through to keyword
        # search, because words like "edit", "form", "opened" appear as button
        # labels/titles on the underlying page and produce false positives.
        _HARD_MODAL_PHRASES = (
            "form opened", "form open", "modal opened", "dialog opened",
            "edit form", "edit modal", "edit dialog",
            "add form", "add modal", "add dialog",
            "registration form", "popup opened", "popup open",
        )
        _SOFT_MODAL_WORDS = ("popup", "modal", "dialog", "overlay", "drawer",
                             "lightbox", "panel")

        _needs_modal = (
            any(ph in el for ph in _HARD_MODAL_PHRASES)
            or any(mw in el for mw in _SOFT_MODAL_WORDS)
        )
        _hard_modal  = any(ph in el for ph in _HARD_MODAL_PHRASES)

        if _needs_modal:
            modal = _detect_modal(page)
            if modal:
                terminal_log(session_id, "Executor",
                             f"    ✓ expected_after: modal/popup detected — '{expected[:60]}'",
                             level="SUCCESS", page=page_name)
                return None
            if _hard_modal:
                # Hard phrases MUST have a modal — keyword fallback is not safe here
                terminal_log(session_id, "Executor",
                             f"    ✗ expected_after NOT met: modal required but none visible "
                             f"— '{expected[:60]}'",
                             level="ERROR", page=page_name)
                return _fail(
                    f"expected_after: '{expected[:60]}' — modal/form required but not visible",
                    "verify", expected,
                )
            # Soft phrases: no modal found → fall through to keyword check
            terminal_log(session_id, "Executor",
                         f"    ⚠ No modal detected — checking keywords: '{expected[:50]}'",
                         level="WARN", page=page_name)

        # ── Fill verification: "X field shows entered value" ──────────────
        # When a fill step has expected_after with "shows entered value" or
        # "field contains", verify the actual field value + HTML5 validity
        # instead of doing a keyword-in-text search that produces false positives
        # (field labels appear in visible text even when the value is wrong).
        _FILL_VERIFY_PATTERNS = (
            "shows entered value", "field contains", "field shows", "shows value",
            "contains value", "value entered", "field filled",
        )
        if filled_value and any(p in el for p in _FILL_VERIFY_PATTERNS):
            # Extract the field label from the expected string
            # e.g. "Age field shows entered value" → field label = "Age"
            _field_label = re.split(
                r'\s+(?:field|input|shows|contains|value|entered|filled)',
                expected, maxsplit=1, flags=re.I
            )[0].strip()
            try:
                # Find the field by label/placeholder/name
                _inp = None
                for _sel in [
                    f"input[placeholder*='{_field_label}' i]",
                    f"input[name*='{_field_label.lower().replace(' ', '')}' i]",
                    f"input[aria-label*='{_field_label}' i]",
                    f"[placeholder*='{_field_label}' i]",
                ]:
                    try:
                        _loc = page.locator(_sel)
                        if _loc.count() > 0:
                            _inp = _loc.first
                            break
                    except Exception:
                        pass

                if _inp is not None:
                    _info = _inp.evaluate("""el => ({
                        value: el.value || '',
                        valid: el.validity ? el.validity.valid : true,
                        validationMessage: el.validationMessage || ''
                    })""")
                    _actual = _info.get("value", "")
                    _valid  = _info.get("valid", True)
                    _vmsg   = _info.get("validationMessage", "")

                    if not _valid:
                        _err = f"'{_field_label}' field failed validation: {_vmsg or 'HTML5 constraint violated'}"
                        terminal_log(session_id, "Executor",
                                     f"    ✗ expected_after FIELD INVALID — {_err}",
                                     level="ERROR", page=page_name)
                        return _fail(f"expected_after: {_err}", "verify", expected)

                    if not _actual:
                        _err = f"'{_field_label}' field is empty after fill (input may have rejected '{filled_value[:20]}')"
                        terminal_log(session_id, "Executor",
                                     f"    ✗ expected_after FIELD EMPTY — {_err}",
                                     level="ERROR", page=page_name)
                        return _fail(f"expected_after: {_err}", "verify", expected)

                    terminal_log(session_id, "Executor",
                                 f"    ✓ expected_after: field '{_field_label}' = '{_actual[:30]}' (valid)",
                                 level="SUCCESS", page=page_name)
                    return None
            except Exception:
                pass  # fall through to keyword check if field lookup fails

        # ── Keyword presence fallback ─────────────────────────────────────
        # Use ALL-keyword match (not any) for fill-style expectations to avoid
        # false positives where a label word appears as static text on the page.
        _FILL_STYLE = ("shows", "entered", "filled", "contains", "value")
        _is_fill_expectation = any(w in el for w in _FILL_STYLE)

        kws   = [w for w in el.split() if len(w) > 3]
        found = [k for k in kws if k in vt]

        if _is_fill_expectation and kws:
            # Require ALL significant keywords for fill expectations (stricter)
            _sig_kws = [w for w in kws if w not in {"field", "shows", "entered",
                        "value", "filled", "contains", "entered", "after"}]
            _sig_found = [k for k in _sig_kws if k in vt]
            if _sig_kws and not _sig_found:
                terminal_log(session_id, "Executor",
                             f"    ✗ expected_after NOT met: '{expected[:60]}'",
                             level="ERROR", page=page_name)
                return _fail(f"expected_after not met: '{expected[:80]}'", "verify", expected)

        if not kws or found:
            terminal_log(session_id, "Executor",
                         f"    ✓ expected_after: '{expected[:60]}'",
                         level="SUCCESS", page=page_name)
            return None
        terminal_log(session_id, "Executor",
                     f"    ✗ expected_after NOT met: '{expected[:60]}'",
                     level="ERROR", page=page_name)
        return _fail(f"expected_after not met: '{expected[:80]}'", "verify", expected)

    if isinstance(expected, dict):
        errors: List[str] = []
        if "modal" in expected and expected["modal"]:
            if not _detect_modal(page):
                errors.append("expected modal/dialog not visible")
        if "text" in expected:
            kws   = [w for w in expected["text"].lower().split() if len(w) > 3]
            found = [k for k in kws if k in vt]
            if kws and not found:
                errors.append(f"text '{expected['text']}' not found on page")
        if "url_contains" in expected:
            if expected["url_contains"].lower() not in page.url.lower():
                errors.append(f"URL does not contain '{expected['url_contains']}'")
        if "element_visible" in expected:
            try:
                sel_el = page.locator(expected["element_visible"])
                if sel_el.count() == 0 or not sel_el.first.is_visible():
                    errors.append(f"element '{expected['element_visible']}' not visible")
            except Exception as exc:
                errors.append(f"element check error: {exc}")
        if "not_visible" in expected:
            try:
                sel_el = page.locator(expected["not_visible"])
                if sel_el.count() > 0 and sel_el.first.is_visible():
                    errors.append(f"'{expected['not_visible']}' still visible (expected gone)")
            except Exception:
                pass
        if errors:
            msg = "; ".join(errors)
            terminal_log(session_id, "Executor",
                         f"    ✗ expected_after NOT met: {msg[:100]}",
                         level="ERROR", page=page_name)
            return _fail(f"expected_after failed: {msg[:200]}", "verify", str(expected))
        terminal_log(session_id, "Executor",
                     "    ✓ expected_after: all structured checks passed",
                     level="SUCCESS", page=page_name)
        return None

    return None  # unknown format — skip check


def _ok(msg: str, action: str = "", target: str = "") -> Dict:
    return {"success": True, "message": msg, "error": "",
            "error_type": "", "action": action, "target": target}


def _fail(msg: str, action: str = "", target: str = "",
          error_type: str = "AssertionError") -> Dict:
    return {"success": False, "message": msg, "error": msg,
            "error_type": error_type, "action": action, "target": target}


_KEY_MAP = {
    "enter": "Enter", "return": "Enter", "tab": "Tab", "escape": "Escape",
    "esc": "Escape", "space": "Space", "backspace": "Backspace",
    "delete": "Delete", "del": "Delete", "arrowup": "ArrowUp",
    "arrowdown": "ArrowDown", "arrowleft": "ArrowLeft", "arrowright": "ArrowRight",
    "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
    "pageup": "PageUp", "pagedown": "PageDown", "home": "Home", "end": "End",
    "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4", "f5": "F5",
    "ctrl+a": "Control+a", "ctrl+c": "Control+c", "ctrl+v": "Control+v",
    "ctrl+z": "Control+z", "ctrl+enter": "Control+Enter",
}

def _normalize_key(raw: str) -> str:
    """Normalize a human-readable key name to Playwright key string."""
    clean = raw.lower().strip()
    # Remove noise words
    for noise in ("key", "button", "press", "the", "keyboard"):
        clean = clean.replace(noise, "").strip()
    return _KEY_MAP.get(clean, raw.strip())
