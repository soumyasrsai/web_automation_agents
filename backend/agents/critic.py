"""
agents/critic.py — CriticAgent

Full-context failure analysis. Receives:
  - Current POM + test code
  - Full pytest output (including captured debug prints from DebugAgent)
  - ALL previous healing attempts (what was tried, what errors remained)
  - The verified DOM locator registry (ground truth)
  - Specific failed locators extracted from the traceback

LLM sees the complete picture → precise root cause → actionable fix plan.

Error classification taxonomy (10 types):
  TimeoutError | ImportError | AttributeError | AssertionError | SyntaxError
  ElementNotFound | ScopeError | StaleElement | ClickIntercepted | DialogUnhandled
"""
from __future__ import annotations
import re, sys, os

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db
from rule_book import get_rules_for_failure, format_rules_for_llm


def _extract_failed_locators(test_output: str, locators: list) -> list:
    """
    Parse pytest traceback to find which specific locator strings caused failures.
    Returns list of (locator_str, error_type) tuples.
    """
    failed = []
    loc_strings = {l["locator"]: l["label"] for l in locators}

    # Find TimeoutError lines that mention a selector
    timeout_lines = re.findall(r"TimeoutError.*?(?:locator|selector|=)\s*['\"](.+?)['\"]",
                                test_output, re.IGNORECASE)
    for s in timeout_lines:
        failed.append((s, "TimeoutError", "locator timed out — element may not be visible"))

    # Find AttributeError on self.<method>
    attr_lines = re.findall(r"AttributeError: '(.+?)' object has no attribute '(.+?)'",
                             test_output)
    for obj, attr in attr_lines:
        failed.append((f"{obj}.{attr}", "AttributeError", f"method {attr!r} missing from POM class"))

    # Find ImportError
    if "ImportError" in test_output or "ModuleNotFoundError" in test_output:
        im = re.search(r"(?:Import|ModuleNotFound)Error.*?'(.+?)'", test_output)
        if im:
            failed.append((im.group(1), "ImportError", "wrong module path"))

    # Find 'click() on <input type="file">' error
    if "click() on" in test_output.lower() and "file" in test_output.lower():
        failed.append(("file_input.click()", "FileInputClick",
                       "must use set_input_files() not click() on file inputs"))

    return failed


def _format_previous_attempts(heal_log: list, results: list) -> str:
    """Format healing history for LLM context."""
    if not heal_log and not results:
        return "  (No previous healing attempts)"
    lines = []
    for i, r in enumerate(results[-6:], 1):
        lines.append(f"  Run #{r.get('attempt','?')}: "
                     f"{r.get('passed',0)} passed / {r.get('failed',0)} failed / "
                     f"{r.get('skipped',0)} skipped")
    for h in heal_log[-4:]:
        errs = str(h.get("errors_found", "[]"))[:200]
        fixes = str(h.get("fixes_applied", "[]"))[:200]
        lines.append(f"  Heal #{h.get('attempt','?')}: errors={errs} | fixes_tried={fixes}")
    return "\n".join(lines)


def run(session_id: str, page_name: str, pom_code: str,
        test_code: str, test_output: str, locators: list) -> str:
    """
    CriticAgent: full-context failure analysis.
    Returns a precise, actionable analysis string for PatchAgent.
    """
    emit(session_id, "agent_start", {
        "agent": "CriticAgent", "page": page_name,
        "msg": "► CriticAgent: full-context failure analysis starting…",
    })

    from llm import call_llm

    # ── Pull full context from DB ──────────────────────────────────────────────
    heal_log  = db.get_healing_log(session_id, page_name)
    results   = db.get_test_results(session_id, page_name)
    all_locs  = db.get_locators(session_id, page_name) or locators

    # ── Extract specific failures from traceback ───────────────────────────────
    failed_locs = _extract_failed_locators(test_output, all_locs)
    prev_summary = _format_previous_attempts(heal_log, results)

    # ── Log error lines to terminal ────────────────────────────────────────────
    error_lines = [l for l in test_output.split("\n") if any(
        k in l for k in ["FAILED", "ERROR", "Error:", "assert", "Traceback",
                          "playwright._impl", "TimeoutError", "AttributeError"]
    )]
    terminal_log(session_id, "CriticAgent",
                 f"  Analyzing {len(error_lines)} error lines, "
                 f"{len(failed_locs)} extracted failures, "
                 f"{len(heal_log)} previous healing attempts",
                 level="HEAL", page=page_name)
    for line in error_lines[:10]:
        terminal_log(session_id, "CriticAgent",
                     f"  ╎ {line.strip()}", level="ERROR", page=page_name)

    # ── Build locator registry for context ────────────────────────────────────
    class_name = re.sub(r"[^a-zA-Z0-9]", "", page_name)
    if not class_name.endswith("Page"):
        class_name += "Page"

    loc_block = "\n".join(
        f"  {'✓' if l.get('verified') else '?'} [{l['score']:3d}] "
        f"{l['label'][:28]:28s} → {l['locator']}"
        for l in all_locs[:20]
    )

    failed_block = "\n".join(
        f"  [{err_type}] {loc_str!r} — {note}"
        for loc_str, err_type, note in failed_locs
    ) if failed_locs else "  (no specific failed locators extracted)"

    # Rule book: find rules relevant to this specific failure, inject as context
    relevant_rules = get_rules_for_failure(test_output)
    rules_block    = format_rules_for_llm(relevant_rules, max_chars=2000)

    prompt = f"""Analyze ALL pytest failures for page: {page_name}
POM class: {class_name}

{rules_block}

══════════════════════════════════════════════════════
FULL PYTEST OUTPUT (with debug prints):
{test_output[:4000]}

══════════════════════════════════════════════════════
EXTRACTED FAILED LOCATORS (parsed from traceback):
{failed_block}

══════════════════════════════════════════════════════
VERIFIED DOM LOCATOR REGISTRY (ground truth — use ONLY these):
{loc_block}

══════════════════════════════════════════════════════
HEALING HISTORY (what has been tried before):
{prev_summary}

══════════════════════════════════════════════════════
CURRENT POM CODE:
{pom_code[:2000]}

══════════════════════════════════════════════════════
CURRENT TEST CODE:
{test_code[:1500]}

══════════════════════════════════════════════════════
YOUR TASK:
For EACH distinct failure, identify:
1. FAILURE_ID: (numbered)
2. ERROR_TYPE: TimeoutError | ImportError | AttributeError | AssertionError | SyntaxError
              | ElementNotFound | ScopeError | StaleElement | ClickIntercepted | DialogUnhandled
3. ROOT_CAUSE: exact explanation of WHY this fails
4. BROKEN_CODE: the exact line(s) that need changing
5. FIX_STRATEGY: the exact replacement code or approach

CLASSIFICATION GUIDE:
- TimeoutError → wrong locator OR element not visible. Fix: use EXACT locator from registry above + add wait_for(state='visible')
- ImportError → "from pom import {class_name}" is wrong. Fix: confirm file is pom.py in same directory
- AttributeError → method missing in POM. Fix: add the method with correct locator from registry
- ScopeError → base_url fixture scope. Fix: add scope='session' to @pytest.fixture
- AssertionError → wrong expected value. Fix: update assertion to match actual page behavior
- SyntaxError → invalid Python. Fix: rewrite the broken block completely from scratch
- "click() on file input" → Fix: MUST use .set_input_files('path/to/file.txt')
- ElementNotFound → element behind auth/load. Fix: add prerequisite navigation + wait
- StaleElement → page re-rendered. Fix: re-locate element inside the action, not in __init__
- ClickIntercepted → modal/overlay blocking. Fix: close overlay first OR scroll element into view
- DialogUnhandled → browser dialog appeared. Fix: register page.on('dialog', lambda d: d.accept()) BEFORE the action
- CSSParseError (Rule D1) → #id with dots/parens/colons. Fix: replace locator('#id') with locator('[id="id"]')
- ContractError (Rule P1/H2) → missing verify_loaded() or other POM method. Fix: restore the missing method

IMPORTANT: The ENTERPRISE RULES block above shows known anti-patterns. If the failure matches a rule,
apply that rule's fix strategy exactly.

If previous healing attempts already tried a fix that didn't work — DO NOT suggest the same fix again.
The healing history shows what has already been tried. Suggest a DIFFERENT approach.

Be precise. Actionable. Every fix must reference actual code from the files above."""

    analysis = call_llm(
        prompt,
        system="You are a senior Playwright debugging expert. Analyze ALL failures. Be precise and specific. Reference actual code lines.",
        session_id=session_id, agent="CriticAgent", page=page_name,
        max_tokens=2000
    )

    # ── Log analysis to terminal ───────────────────────────────────────────────
    terminal_log(session_id, "CriticAgent",
                 "  ── Critic Analysis ──────────────────────────────", level="HEAL", page=page_name)
    for line in analysis.split("\n")[:25]:
        if line.strip():
            terminal_log(session_id, "CriticAgent", f"  {line}", level="HEAL", page=page_name)

    emit(session_id, "critic_done", {
        "agent": "CriticAgent", "page": page_name,
        "msg": (f"✓ CriticAgent: {len(failed_locs)} failures extracted | "
                f"{len(heal_log)} prior attempts considered"),
        "critic_analysis": analysis[:800],
        "failed_locators": [f[0] for f in failed_locs[:3]],
    })
    return analysis
