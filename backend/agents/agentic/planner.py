"""
agents/agentic/planner.py — LLM-based Test Plan Generator

Input:  goal (str) + page_context (dict from page_analyzer) + test_data (dict)
Output: structured plan [{step, action, target, value, expected_after}]

Actions supported:
  fill      — type text into an input field
  click     — click a button, link, or element
  select    — choose an option from a dropdown/select
  navigate  — go to a URL
  verify    — assert something is visible/true
  wait      — pause for stability (value = milliseconds)
  clear     — clear an input field
  hover     — hover over an element

Values support {variable} placeholders that are substituted with test_data.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Dict, List

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log
from llm import call_llm, strip_fences, HAS_LLM

_PLAN_SYSTEM = """You are a UI test-planning agent for an autonomous browser automation system.

Your job: convert a natural-language GOAL into a precise sequence of browser actions.

You have access to the CURRENT PAGE CONTEXT (DOM elements, accessibility tree, visible text).

CRITICAL CONSTRAINT — SCOPE:
  Only generate steps for elements EXPLICITLY mentioned in the GOAL text.
  Do NOT add steps for CAPTCHA fields, cookie banners, newsletter popups, hidden fields,
  or any element that is NOT referenced in the goal.
  If the goal says "fill email and click Register", plan ONLY those two steps.

OUTPUT FORMAT — ONLY a JSON array. No markdown, no explanation.
Each element must have:
  "step"           : integer (1, 2, 3 …)
  "action"         : one of: fill | click | select | navigate | verify | wait | clear | hover
  "target"         : semantic description of the element (e.g. "Username text input", "Login button")
  "value"          : string — for fill/select: the value to use (use {var} for test-data references); else ""
  "expected_after" : what should be true after this step

Rules:
- Use {variable_name} placeholders for test data (e.g. {username}, {password}, {email})
- Be specific about element targets using their visible label/text/type
- For verify steps, describe what should be visible
- If the goal has multiple sub-tasks, create steps for each
- NEVER add a step for g-recaptcha-response, captcha, or any element not in the goal

NAVIGATION RULES (critical):
- Only use action "navigate" when the goal provides an explicit URL (e.g., https://demoqa.com/buttons).
- If the goal says "navigate to Buttons page" or "go to X page" WITHOUT a URL, do NOT generate
  a navigate step. The click on the sidebar/menu item already changes the URL automatically.
- Accordion/sidebar navigation requires exactly TWO click steps:
    Step A: click the parent category to expand it (e.g., "Elements" accordion header)
    Step B: click the sub-item inside the expanded menu (e.g., "Buttons" menu item)
  Never merge these into one step or add a navigate step after them.

Example for "Login then verify dashboard":
[
  {"step":1,"action":"fill","target":"Username text input","value":"{username}","expected_after":"username field has value"},
  {"step":2,"action":"fill","target":"Password input","value":"{password}","expected_after":"password field has value"},
  {"step":3,"action":"click","target":"Login button","value":"","expected_after":"logged in, dashboard appears"},
  {"step":4,"action":"verify","target":"Dashboard page or home page","value":"","expected_after":"dashboard is visible"}
]"""


def plan(
    session_id: str,
    page_name: str,
    goal: str,
    page_context: dict,
    test_data: dict,
) -> List[Dict]:
    """
    Generate a test plan from the goal + current page understanding.
    Returns list of step dicts with keys: step, action, target, value, expected_after.
    """
    terminal_log(session_id, "Planner",
                 f"  Planning: '{goal[:80]}'", level="INFO", page=page_name)

    ctx_text = _build_context_text(page_context)
    td_text  = json.dumps(test_data, indent=2) if test_data else "(none)"

    prompt = f"""Current page context:
{ctx_text}

Available test data (use {{variable}} placeholders):
{td_text}

GOAL:
{goal}

Create a precise step-by-step browser action plan. Output ONLY the JSON array."""

    if HAS_LLM:
        try:
            raw   = call_llm(prompt, system=_PLAN_SYSTEM,
                             session_id=session_id, agent="Planner",
                             page=page_name, max_tokens=1800)
            raw   = strip_fences(raw)
            steps = json.loads(raw)
            if isinstance(steps, list) and steps:
                result = _normalize_steps(steps)
                terminal_log(session_id, "Planner",
                             f"  ✓ LLM plan: {len(result)} steps",
                             level="SUCCESS", page=page_name)
                return result
        except Exception as e:
            terminal_log(session_id, "Planner",
                         f"  ⚠ LLM plan failed ({e}), using heuristic",
                         level="WARN", page=page_name)

    # Heuristic fallback
    steps = _heuristic_plan(goal, page_context, test_data)
    terminal_log(session_id, "Planner",
                 f"  ✓ Heuristic plan: {len(steps)} steps",
                 level="INFO", page=page_name)
    return steps


def _normalize_steps(raw: list) -> List[Dict]:
    """Validate and normalise raw LLM step list."""
    valid_actions = {"fill", "click", "select", "navigate", "verify",
                     "wait", "clear", "hover"}
    result = []
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            continue
        action = s.get("action", "click").lower()
        if action not in valid_actions:
            action = "click"
        result.append({
            "step":           i + 1,
            "action":         action,
            "target":         str(s.get("target", "")).strip(),
            "value":          str(s.get("value", "")).strip(),
            "expected_after": str(s.get("expected_after", "")).strip(),
        })
    return result


def _build_context_text(ctx: dict) -> str:
    """Summarise page context into a compact LLM prompt fragment."""
    dom  = ctx.get("dom", {})
    acc  = ctx.get("accessibility", {})
    lines: List[str] = []

    lines.append(f"Title: {dom.get('title','?')}  URL: {dom.get('url','?')}")
    lines.append(f"Page type: {ctx.get('page_type','unknown')}  Elements: {dom.get('element_count',0)}")

    inputs = dom.get("inputs", [])
    if inputs:
        lines.append("Inputs: " + " | ".join(
            f"{i.get('name') or i.get('placeholder','?')}[{i.get('type','text')}]"
            for i in inputs[:10]
        ))

    buttons = [b for b in dom.get("buttons", []) if b.get("visible") and b.get("text")]
    if buttons:
        lines.append("Buttons: " + " | ".join(b["text"] for b in buttons[:10]))

    headings = dom.get("headings", [])
    if headings:
        lines.append("Headings: " + " | ".join(headings[:5]))

    alerts = acc.get("alerts", [])
    if alerts:
        lines.append("Alerts: " + " | ".join(str(a) for a in alerts[:3]))

    messages = dom.get("messages", [])
    if messages:
        lines.append("Messages: " + " | ".join(messages[:3]))

    return "\n".join(lines)


# ── Heuristic planner ──────────────────────────────────────────────────────────

_CAPTCHA_NAMES = frozenset({
    "g-recaptcha-response", "h-captcha-response", "recaptcha", "captcha",
    "cf-turnstile-response", "__cf_bm",
})


def _is_captcha(inp: dict) -> bool:
    nm = (inp.get("name") or inp.get("id") or inp.get("placeholder") or "").lower()
    return any(c in nm for c in ("captcha", "recaptcha", "turnstile")) or nm in _CAPTCHA_NAMES


def _goal_mentions(goal_lower: str, inp: dict) -> bool:
    """True if any of this input's identifiers appear in the goal text."""
    tokens = {
        (inp.get("name") or "").lower(),
        (inp.get("placeholder") or "").lower(),
        (inp.get("id") or "").lower(),
        (inp.get("aria_label") or "").lower(),
    } - {"", None}
    for tok in tokens:
        # Match as whole word or prefix
        clean = re.sub(r"[^a-z0-9]", " ", tok)
        for word in clean.split():
            if len(word) >= 3 and word in goal_lower:
                return True
    return False


def _heuristic_plan(goal: str, ctx: dict, td: dict) -> List[Dict]:
    """
    Rule-based fallback planner.
    Covers: login, register/signup, verify, navigate, form-fill.
    Only plans steps for elements referenced in the goal text.
    """
    lower   = goal.lower()
    dom     = ctx.get("dom", {})
    # Filter out captcha inputs and hidden fields upfront
    inputs  = [i for i in dom.get("inputs", [])
               if not _is_captcha(i) and i.get("type", "text") not in ("hidden",)]
    buttons = dom.get("buttons", [])
    steps: List[Dict] = []
    n = 1

    def step(action, target, value="", expected="") -> Dict:
        nonlocal n
        s = {"step": n, "action": action, "target": target,
             "value": value, "expected_after": expected}
        n += 1
        return s

    # ── Navigate if URL mentioned ──────────────────────────────────────────
    url_m = re.search(r'https?://\S+', goal)
    if url_m:
        steps.append(step("navigate", url_m.group(), url_m.group(),
                          "page loaded"))

    # ── Login ──────────────────────────────────────────────────────────────
    if any(k in lower for k in ("login", "sign in", "log in")):
        txt_inputs = [i for i in inputs
                      if i.get("type") in ("text", "email") and i.get("visible")]
        pwd_inputs = [i for i in inputs if i.get("type") == "password"]

        if txt_inputs:
            nm = txt_inputs[0].get("name") or txt_inputs[0].get("placeholder") or "username"
            steps.append(step("fill", f"{nm} input",
                              td.get("username", td.get("email", "{username}")),
                              "username filled"))
        if pwd_inputs:
            steps.append(step("fill", "password input",
                              td.get("password", "{password}"),
                              "password filled"))

        login_btn = _find_button(buttons, ("login","sign in","submit","log in"))
        if login_btn:
            steps.append(step("click", login_btn, expected="logged in"))
        steps.append(step("verify", "dashboard or home page",
                          expected="user is logged in"))

    # ── Register / Sign up ─────────────────────────────────────────────────
    elif any(k in lower for k in ("register", "sign up", "signup", "create account")):
        for inp in inputs[:8]:
            if not inp.get("visible"):
                continue
            # Only include inputs referenced in the goal (or all text/password if goal is generic)
            if not _goal_mentions(lower, inp) and len(lower) > 30:
                continue
            nm  = inp.get("name") or inp.get("placeholder") or ""
            key = nm.lower().replace(" ", "_")
            val = td.get(key, td.get(nm, f"{{{key}}}"))
            if inp.get("type") == "password":
                val = td.get("password", "{password}")
            if nm:
                steps.append(step("fill", f"{nm} input", val, f"{nm} filled"))

        reg_btn = _find_button(buttons, ("register","sign up","create","submit"))
        if reg_btn:
            steps.append(step("click", reg_btn, expected="registration submitted"))
        steps.append(step("verify", "registration success or confirmation",
                          expected="registration complete"))

    # ── Verify/Assert only ─────────────────────────────────────────────────
    elif any(k in lower for k in ("verify", "check", "assert", "validate", "confirm")):
        subject = re.sub(r"\b(verify|check|assert|validate|confirm|that|the)\b",
                         "", lower, flags=re.I).strip()
        steps.append(step("verify", subject or "page content",
                          expected=subject or "page is correct"))

    # ── Generic form fill ──────────────────────────────────────────────────
    elif inputs:
        for inp in inputs[:8]:
            if not inp.get("visible"):
                continue
            if not _goal_mentions(lower, inp) and len(lower) > 20:
                continue
            nm  = inp.get("name") or inp.get("placeholder") or ""
            key = nm.lower().replace(" ", "_")
            val = td.get(key, td.get(nm, f"{{{key}}}")) if nm else ""
            if nm and val:
                steps.append(step("fill", f"{nm} input", val, f"{nm} filled"))

        submit_btn = _find_button(buttons, ("submit","save","continue","next","send","apply"))
        if submit_btn:
            steps.append(step("click", submit_btn, expected="form submitted"))

    # ── Default fallback ───────────────────────────────────────────────────
    if not steps:
        steps.append(step("verify", "page loads correctly",
                          expected="page is visible and interactive"))

    return steps


def _find_button(buttons: list, keywords: tuple) -> str:
    """Return text of first visible button matching any keyword."""
    for btn in buttons:
        text = btn.get("text", "").lower()
        if btn.get("visible") and any(k in text for k in keywords):
            return btn.get("text", "")
    return ""
