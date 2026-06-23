"""
agents/task_classifier.py — TaskClassifier + SubTaskPlanner

Architecture (from Enterprise doc, Section 4.1):
  TaskClassifier L2  — reads user steps + DOM locators, classifies each step:
                         ATOMIC   (one action on one element → pass through)
                         COMPLEX  (vague multi-field or multi-action → decompose)
  SubTaskPlanner L2b — for each COMPLEX step, uses LLM + verified locators to
                         produce a list of atomic locator-specific sub-steps

WHY this matters:
  Before: CodeAgent receives "fill out the registration form" → LLM guesses fields
  After:  CodeAgent receives ["fill #firstName 'John'", "fill #email 'user@test.com'",
           "check #terms", "click 'Register' button"] — deterministic, locator-specific

ATOMIC step signatures (no LLM needed):
  - "click [button text]"           → atomic
  - "enter [field] [value]"         → atomic if value + field name clear
  - "verify [text/element]"         → atomic assertion
  - "navigate to [url]"             → atomic navigation

COMPLEX step signatures (need SubTaskPlanner):
  - "fill out the form"             → complex
  - "complete registration"         → complex
  - "set up the profile"            → complex
  - "configure settings"            → complex
  - Any step with no clear target element
"""
from __future__ import annotations
import re, json, sys, os
from typing import List, Tuple

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db

# ── Atomic step patterns (regex-based, no LLM needed) ─────────────────────────

_ATOMIC_PATTERNS = [
    r"^(click|press|tap|toggle)\s+.+",
    r"^(enter|type|fill|input)\s+\w.+\s+(in|into|for|field)\s+",
    r"^(enter|type|fill|input)\s+\w.+",
    r"^(verify|check|assert|confirm|ensure)\s+.+",
    r"^(navigate|go to|open|visit)\s+https?://",
    r"^(select|choose)\s+[\"'].+[\"']\s+from\s+",
    r"^(upload|attach)\s+file",
    r"^(submit|send)\s+form",
    r"^(wait for|wait until)\s+.+",
    r"^(scroll to|scroll down|scroll up)",
    r"^(login|log in|sign in)\s+",
    r"^(logout|log out|sign out)",
]

_COMPLEX_INDICATORS = [
    "fill out", "complete", "set up", "configure",
    "fill in all", "entire form", "registration form",
    "profile", "settings page", "preferences", "onboarding",
    "the form", "all fields", "remaining fields",
    "workflow", "wizard", "multi-step",
]


def _is_atomic(step: str) -> bool:
    """Classify a step as atomic (True) or complex (False)."""
    s = step.lower().strip()

    # Force-complex if it uses vague vocabulary
    if any(ind in s for ind in _COMPLEX_INDICATORS):
        return False

    # Force-atomic if it matches a simple pattern
    for pat in _ATOMIC_PATTERNS:
        if re.match(pat, s, re.IGNORECASE):
            return True

    # Heuristic: short steps with a clear verb + noun → atomic
    words = s.split()
    if len(words) <= 6 and words[0] in (
        "click", "enter", "type", "fill", "select", "check", "uncheck",
        "verify", "assert", "navigate", "go", "submit", "upload", "scroll",
        "login", "logout", "open", "close", "press", "tap",
    ):
        return True

    return False


def _decompose_with_llm(session_id: str, page_name: str,
                         complex_step: str, locators: list) -> List[str]:
    """
    SubTaskPlanner: use LLM to decompose a complex step into atomic sub-steps.
    Each sub-step references a specific verified locator.
    """
    from llm import call_llm, strip_fences

    loc_block = "\n".join(
        f"  [{l.get('score', 0):3d}] {l.get('label', '?')[:30]:30s} | type={l.get('type', l.get('element_type', 'unknown')):12s} | {l.get('locator', '?')}"
        for l in locators[:20]
    )

    prompt = f"""Decompose this vague automation step into specific atomic sub-steps.

COMPLEX STEP: "{complex_step}"
PAGE: {page_name}

AVAILABLE VERIFIED ELEMENTS:
{loc_block}

Rules for decomposition:
1. Each sub-step must reference a SPECIFIC element from the list above
2. Format each sub-step as: [ACTION] [ELEMENT_LABEL] [VALUE_IF_NEEDED]
   Examples:
   - "fill Username field with valid username"
   - "fill Password field with valid password"
   - "check Terms and Conditions checkbox"
   - "click Submit button"
   - "select 'Option A' from Dropdown field"
3. Include ONLY elements that are relevant to the complex step
4. Order steps logically (fill fields top-to-bottom, then click submit)
5. Include verification step at the end if appropriate
6. If step involves login: decompose into fill username, fill password, click submit
7. If step involves a form: include every required field visible in the elements list

Return ONLY a JSON array of strings. No explanation. No markdown.
Example: ["fill Email field with valid email", "fill Password field", "click Login button"]"""

    raw = call_llm(
        prompt,
        system="You are a test automation architect. Output only a JSON array of atomic step strings.",
        session_id=session_id, agent="TaskClassifier", page=page_name,
        max_tokens=512
    )
    raw = strip_fences(raw).strip()

    # Try to parse as JSON
    try:
        # Extract JSON array from response
        match = re.search(r'\[.*\]', raw, re.DOTALL)
        if match:
            steps = json.loads(match.group())
            if isinstance(steps, list) and all(isinstance(s, str) for s in steps):
                return [s for s in steps if s.strip()]
    except (json.JSONDecodeError, ValueError):
        pass

    # Fallback: parse line by line
    lines = [l.strip().strip('"-,') for l in raw.split('\n')
             if l.strip() and not l.strip().startswith(('[', ']', '{', '}'))]
    return lines if lines else [complex_step]


# ── Main Entry Point ──────────────────────────────────────────────────────────

def run(session_id: str, page_name: str, steps: list, locators: list) -> List[str]:
    """
    TaskClassifier + SubTaskPlanner: enrich user steps with atomic decomposition.

    Input:  ["enter username", "fill out the form", "click Login"]
    Output: ["enter username", "fill Email field", "fill Password field",
             "check Remember Me checkbox", "click Login button"]

    Returns enriched step list. Steps list is also saved to DB.
    """
    emit(session_id, "agent_start", {
        "agent": "TaskClassifier", "page": page_name,
        "msg": f"► TaskClassifier: classifying {len(steps)} steps…",
    })

    enriched: List[str] = []
    complex_count = 0
    decomposed_count = 0

    for step in steps:
        atomic = _is_atomic(step)

        if atomic:
            terminal_log(session_id, "TaskClassifier",
                         f"  ATOMIC: {step!r}", level="DEBUG", page=page_name)
            enriched.append(step)
        else:
            terminal_log(session_id, "TaskClassifier",
                         f"  COMPLEX → decomposing: {step!r}", level="DEBUG", page=page_name)
            complex_count += 1
            sub_steps = _decompose_with_llm(session_id, page_name, step, locators)
            decomposed_count += len(sub_steps)
            terminal_log(session_id, "TaskClassifier",
                         f"  → {len(sub_steps)} sub-steps:", level="DEBUG", page=page_name)
            for ss in sub_steps:
                terminal_log(session_id, "TaskClassifier",
                             f"    ├ {ss}", level="DEBUG", page=page_name)
            enriched.extend(sub_steps)

    emit(session_id, "task_classified", {
        "agent": "TaskClassifier", "page": page_name,
        "msg": (f"✓ TaskClassifier: {len(steps)} steps → {len(enriched)} atomic steps "
                f"({complex_count} complex decomposed into {decomposed_count} sub-steps)"),
        "original_count": len(steps),
        "enriched_count": len(enriched),
        "complex_count": complex_count,
    })

    # Persist enriched steps back to page_flow
    db.update_page_steps(session_id, page_name, enriched)
    return enriched
