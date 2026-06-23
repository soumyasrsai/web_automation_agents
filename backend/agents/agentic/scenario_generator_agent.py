"""
agents/agentic/scenario_generator_agent.py — LLM-Powered Scenario Generation Agent

Analyzes the real page DOM context and generates a complete, page-specific
test scenario matrix — not static templates, but scenarios derived from
the ACTUAL fields, labels, and validations present on THIS page.

Coverage dimensions (production-grade):
  POSITIVE       — valid data, alternative valid formats
  NEGATIVE       — each required field empty (isolated), all empty, wrong formats
  BOUNDARY       — max length, min length, whitespace-only, unicode/emoji
  SECURITY       — SQL injection, XSS, HTML injection
  BUSINESS_LOGIC — duplicate submit, numeric in name, cross-field rules

Enterprise principle: "one variable at a time"
  Each negative/boundary/security scenario keeps ALL OTHER FIELDS valid
  and only changes the field under test. This isolates failures and
  produces actionable defect reports.

Output: List[ScenarioSpec] where ScenarioSpec = {
    name, type, title, description, expected_outcome,
    fields_to_target, priority
}
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Dict, List, Optional

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log, emit

# ── LLM prompt ────────────────────────────────────────────────────────────────

_SYSTEM = (
    "You are a senior QA architect at an enterprise software company. "
    "Your job is to generate comprehensive, realistic test scenarios for UI automation. "
    "Output ONLY valid JSON. No markdown, no explanation, no extra text."
)

_PROMPT = """\
You are a senior QA architect. Analyze this page and decide EXACTLY how many test scenarios
it genuinely needs before going to production — no padding, no over-engineering.

PAGE CONTEXT
  Type    : {page_type}
  Title   : {page_title}
  URL     : {url}
  Goal    : {goal}

FIELDS ON THIS PAGE (only test these — do NOT add others):
{fields_table}

BASE VALID DATA:
{base_data}

─────────────────────────────────────────────────────────────
DECISION GUIDE — choose the right count for THIS page's complexity:

  1-2 scenarios  → display-only page, 1 read-only field, or trivial interaction
  2-3 scenarios  → 1 optional field, simple search/filter, low-risk single-action form
  3-5 scenarios  → 1-3 required fields, standard form, moderate risk
  5-7 scenarios  → 4+ required fields, high-risk data entry (payments, auth, PII)

AVAILABLE SCENARIO TYPES (only include what genuinely applies to this page):
  POSITIVE       — always include exactly 1: all fields valid, goal succeeds.
  NEGATIVE       — include ONLY for required fields (one per required field + all-empty).
                   SKIP if there are no required fields.
  BOUNDARY       — include 1 ONLY if text fields have meaningful length constraints.
                   SKIP for numeric-only or display pages.
  SECURITY       — include SQL injection + XSS ONLY if user input is stored/processed
                   by the backend. SKIP for pure search/filter pages.
  BUSINESS_LOGIC — include ONLY if there is a real cross-field rule or state constraint.

DO NOT pad to reach 7. If 2 scenarios cover the page, return 2.
HARD CAP: never exceed 7.

OUTPUT FORMAT — return a JSON array, each element:
{{
  "name": "snake_case_unique_id",
  "type": "positive|negative|boundary|security|business_logic",
  "title": "Human Readable Title (max 60 chars)",
  "description": "What this test covers and why it matters in production (1-2 sentences)",
  "expected_outcome": "What the application SHOULD do (pass/fail/show-error)",
  "fields_to_target": ["variable_name1"],
  "priority": 1
}}

Priority: 1=Critical, 2=High, 3=Medium, 4=Low
Return ONLY the JSON array — no markdown, no explanation."""

_INTERACT_SYSTEM = (
    "You are a senior QA automation engineer. Analyze an interaction page (no form inputs) "
    "and generate focused, meaningful test scenarios. Output ONLY valid JSON. No markdown."
)

_INTERACT_PROMPT = """\
You are a senior QA engineer. Decide how many test scenarios this interaction page
ACTUALLY needs — do NOT generate extras just to fill a quota.

PAGE: {page_name}
URL:  {url}
GOAL: {goal}
CLICKABLE ELEMENTS: {elements}

DECISION GUIDE:
  1 scenario  → single button with one obvious outcome (e.g. "back" or "close")
  2 scenarios → 2-3 buttons, low complexity
  3-4 scenarios → several interactive elements, moderate complexity
  5 scenarios → complex widget, many states, ONLY if each scenario tests something distinct

ALLOWED scenario types:
  positive     — golden path: all intended interactions in the correct sequence
  interaction  — each clickable element tested individually
  state        — element state changes (enabled/disabled/active/highlighted)
  rapid        — debounce / double-click prevention (only if page has submit-like actions)
  accessibility — keyboard navigation (only if meaningful)

NEVER generate: SQL injection, XSS, empty-field validation — these are for form inputs.

If only 1-2 scenarios are meaningful, return 1-2. Do NOT pad.

Return a JSON array (max 5 items) where each element is:
{{
  "name": "snake_case_id",
  "type": "positive|interaction|state|rapid|accessibility",
  "title": "Human Readable Title (max 60 chars)",
  "description": "What this test covers (1 sentence)",
  "expected_outcome": "What should happen",
  "fields_to_target": [],
  "priority": 1
}}

Return ONLY the JSON array."""


def _interaction_scenarios(page_name: str, goal: str, page_context: dict) -> List[Dict]:
    """
    Generate scenarios for pages with no input fields — buttons, links, widgets.
    Uses the LLM if available; falls back to deterministic defaults.
    """
    dom = page_context.get("dom", {})
    url = page_context.get("url", "")

    # Collect clickable element labels from DOM
    clickables = []
    for btn in dom.get("buttons", []):
        label = (btn.get("text") or btn.get("aria_label") or btn.get("id") or "").strip()
        if label:
            clickables.append(label)
    for lnk in dom.get("links", []):
        label = (lnk.get("text") or lnk.get("href") or "").strip()
        if label and len(label) < 60:
            clickables.append(label)
    elements_str = ", ".join(clickables[:15]) if clickables else "(detected from page)"

    # Try LLM first
    prompt = _INTERACT_PROMPT.format(
        page_name=page_name,
        url=url,
        goal=(goal or "")[:200],
        elements=elements_str,
    )
    llm_result = _call_llm("", page_name, prompt)  # session_id not needed for static call
    if llm_result:
        validated = _validate_interaction(llm_result)
        if validated:
            return validated[:_MAX_SCENARIOS]

    # Static fallback for click-only pages
    return _static_click_fallback(clickables, goal)


def _validate_interaction(scenarios: List[Dict]) -> List[Dict]:
    """Light validation for interaction scenarios (no field_vars check)."""
    valid_types = {"positive", "interaction", "accessibility", "rapid", "state",
                   "negative", "boundary", "security", "business_logic"}
    result = []
    for s in scenarios:
        if not isinstance(s, dict):
            continue
        name  = re.sub(r"[^a-z0-9_]", "_", (s.get("name") or "scenario").lower())
        stype = s.get("type", "interaction")
        if stype not in valid_types:
            stype = "interaction"
        result.append({
            "name":             name,
            "type":             stype,
            "title":            (s.get("title") or name.replace("_", " ").title())[:80],
            "description":      s.get("description") or "",
            "expected_outcome": s.get("expected_outcome") or "",
            "fields_to_target": [],
            "priority":         max(1, min(4, int(s.get("priority") or 2))),
        })
    return result


def _static_click_fallback(clickables: List[str], goal: str) -> List[Dict]:
    """Deterministic scenarios for click-only pages when LLM is unavailable."""
    label_list = ", ".join(clickables[:6]) if clickables else "buttons on the page"
    return [
        {
            "name": "all_interactions_golden_path",
            "type": "positive",
            "title": "All Interactions — Golden Path",
            "description": f"Perform every intended interaction in sequence: {label_list}.",
            "expected_outcome": "Each interaction produces the expected visual/state change.",
            "fields_to_target": [],
            "priority": 1,
        },
        {
            "name": "each_element_individual",
            "type": "interaction",
            "title": "Individual Element Verification",
            "description": "Click each interactive element once and verify its response message or state change.",
            "expected_outcome": "Each element responds correctly with feedback (message, highlight, or state change).",
            "fields_to_target": [],
            "priority": 2,
        },
        {
            "name": "rapid_repeated_clicks",
            "type": "rapid",
            "title": "Rapid / Double-Click Prevention",
            "description": "Trigger interactions in rapid succession to verify debouncing and no duplicate actions.",
            "expected_outcome": "Application handles rapid input gracefully; no errors or duplicate side-effects.",
            "fields_to_target": [],
            "priority": 3,
        },
        {
            "name": "element_state_after_interaction",
            "type": "state",
            "title": "Element State After Interaction",
            "description": "Verify that elements show correct state (enabled, highlighted, success message) after being triggered.",
            "expected_outcome": "Correct state shown after interaction; page does not crash or show error.",
            "fields_to_target": [],
            "priority": 2,
        },
    ]


# ── Static fallback coverage (used when LLM unavailable) ─────────────────────

def _static_fallback(fields: List[Dict], base_credentials: dict) -> List[Dict]:
    """
    Returns a deterministic baseline scenario list derived purely from field types.
    Used when LLM call fails or is unavailable.
    """
    scenarios = [
        {
            "name": "valid_submission",
            "type": "positive",
            "title": "Valid Form Submission",
            "description": "Submit form with all required fields filled with valid data.",
            "expected_outcome": "Form submits successfully; no errors shown.",
            "fields_to_target": [f.get("variable") for f in fields],
            "priority": 1,
        },
        {
            "name": "all_fields_empty",
            "type": "negative",
            "title": "All Fields Empty",
            "description": "Submit with every field empty to verify required-field validation.",
            "expected_outcome": "Form shows validation errors for all required fields.",
            "fields_to_target": [f.get("variable") for f in fields],
            "priority": 1,
        },
    ]
    # One scenario per field: empty that field, keep others valid
    for f in fields:
        var = f.get("variable", "")
        label = f.get("label") or var
        scenarios.append({
            "name": f"empty_{var}",
            "type": "negative",
            "title": f"Empty {label.title()} Field",
            "description": f"Submit with '{label}' empty, all other fields valid.",
            "expected_outcome": f"Validation error shown for '{label}' field.",
            "fields_to_target": [var],
            "priority": 2,
        })
        # Invalid format for email fields
        if f.get("type") == "email":
            scenarios.append({
                "name": f"invalid_format_{var}",
                "type": "negative",
                "title": f"Invalid Email Format in {label.title()}",
                "description": f"Submit with malformed email in '{label}' (missing @).",
                "expected_outcome": "Form shows email format validation error.",
                "fields_to_target": [var],
                "priority": 2,
            })
    # Boundary
    scenarios.extend([
        {
            "name": "max_length_all_fields",
            "type": "boundary",
            "title": "Maximum Length Values",
            "description": "Fill all text fields with 300-character strings to test max-length handling.",
            "expected_outcome": "Form accepts or gracefully rejects overly long input.",
            "fields_to_target": [f.get("variable") for f in fields if f.get("type") not in ("email",)],
            "priority": 3,
        },
        {
            "name": "unicode_input",
            "type": "boundary",
            "title": "Unicode / International Characters",
            "description": "Fill fields with CJK, Arabic, and emoji characters.",
            "expected_outcome": "Form handles multi-byte characters without encoding errors.",
            "fields_to_target": [f.get("variable") for f in fields],
            "priority": 3,
        },
    ])
    # Security
    scenarios.extend([
        {
            "name": "sql_injection_all_fields",
            "type": "security",
            "title": "SQL Injection Payloads",
            "description": "Enter SQL injection payloads in all fields to test sanitization.",
            "expected_outcome": "Application escapes or rejects SQL metacharacters; no DB error exposed.",
            "fields_to_target": [f.get("variable") for f in fields],
            "priority": 2,
        },
        {
            "name": "xss_payload_all_fields",
            "type": "security",
            "title": "XSS Script Injection",
            "description": "Enter <script> payloads in all fields to test output encoding.",
            "expected_outcome": "Application escapes HTML; no JavaScript executes in browser.",
            "fields_to_target": [f.get("variable") for f in fields],
            "priority": 2,
        },
    ])
    return scenarios


# ── Public API ────────────────────────────────────────────────────────────────

def generate_scenarios(
    session_id: str,
    page_name: str,
    goal: str,
    page_context: dict,
    base_credentials: dict,
) -> List[Dict]:
    """
    Generate a comprehensive, page-specific test scenario matrix.

    Returns a list of ScenarioSpec dicts sorted by priority.
    Falls back to _static_fallback() if LLM is unavailable.
    """
    dom = page_context.get("dom", {})
    page_type = page_context.get("page_type", "form_page")
    page_title = dom.get("title") or page_context.get("title", "")
    url = page_context.get("url", "")

    # Build field table for prompt — ONLY fields the user mentioned in their goal
    inputs = dom.get("inputs", [])
    inputs = _filter_inputs_by_goal(inputs, goal or "")
    fields = _extract_fields(inputs, base_credentials)

    if not fields:
        fields = _extract_fields(dom.get("inputs", []), base_credentials)

    if not fields:
        # No fillable inputs — this is a pure-interaction page (buttons, links, widgets).
        # Return interaction-specific scenarios; form-level security/empty tests are irrelevant.
        terminal_log(session_id, "ScenarioGeneratorAgent",
                     "  No input fields found — generating interaction scenarios for click-only page",
                     level="INFO", page=page_name)
        return _interaction_scenarios(page_name, goal, page_context)

    fields_table = "\n".join(
        f"  {f['variable']:<25} | {f['type']:<10} | {f['label']:<30} | "
        f"{'required' if f.get('required') else 'optional'}"
        for f in fields
    )

    prompt = _PROMPT.format(
        page_type=page_type,
        page_title=page_title or page_name,
        url=url,
        goal=(goal or "")[:300],
        fields_table=fields_table,
        base_data=json.dumps(base_credentials, indent=2) if base_credentials else "(none)",
    )

    terminal_log(session_id, "ScenarioGeneratorAgent",
                 f"  Generating scenarios for {len(fields)} field(s) on '{page_name}'",
                 level="INFO", page=page_name)

    # LLM call
    scenarios = _call_llm(session_id, page_name, prompt)
    if not scenarios:
        terminal_log(session_id, "ScenarioGeneratorAgent",
                     "  LLM unavailable — using static fallback scenarios",
                     level="WARN", page=page_name)
        scenarios = _static_fallback(fields, base_credentials)

    # Validate and normalise
    scenarios = _validate(scenarios, fields)
    scenarios.sort(key=lambda s: (s.get("priority", 9), s.get("type", "z")))

    # Safety cap — only fires if LLM over-generates; not a target count
    if len(scenarios) > _MAX_SCENARIOS:
        terminal_log(session_id, "ScenarioGeneratorAgent",
                     f"  Capping {len(scenarios)} → {_MAX_SCENARIOS} (LLM over-generated)",
                     level="INFO", page=page_name)
        scenarios = scenarios[:_MAX_SCENARIOS]

    counts = {}
    for s in scenarios:
        counts[s["type"]] = counts.get(s["type"], 0) + 1
    breakdown = " | ".join(f"{v} {k}" for k, v in sorted(counts.items()))
    terminal_log(session_id, "ScenarioGeneratorAgent",
                 f"  ✓ {len(scenarios)} scenario(s) for '{page_name}': {breakdown}",
                 level="SUCCESS", page=page_name)

    emit(session_id, "scenarios_generated", {
        "agent":  "ScenarioGeneratorAgent",
        "page":   page_name,
        "count":  len(scenarios),
        "scenarios": [{"name": s["name"], "type": s["type"], "title": s["title"]}
                      for s in scenarios],
        "msg": f"  🧪 {len(scenarios)} test scenarios generated for '{page_name}'",
    })

    return scenarios


# ── Helpers ───────────────────────────────────────────────────────────────────

_MAX_SCENARIOS = 7


def _filter_inputs_by_goal(inputs: list, goal: str) -> list:
    """
    Return only inputs whose label/name/placeholder is referenced in the user's goal.
    This ensures scenarios are scoped to what the user explicitly asked to test.
    g-recaptcha-response and other injected hidden fields are excluded automatically.
    Falls back to returning all inputs if goal mentions no specific fields.
    """
    if not goal:
        return inputs

    # Tokenise goal into meaningful words (≥3 chars, alpha-only)
    goal_tokens = set(re.sub(r'[^a-z0-9]', ' ', goal.lower()).split())
    goal_tokens = {t for t in goal_tokens if len(t) >= 3}

    matched = []
    for inp in inputs:
        label = (inp.get("placeholder") or inp.get("name") or
                 inp.get("aria_label") or inp.get("id") or "").lower()
        if not label:
            continue
        label_tokens = set(re.sub(r'[^a-z0-9]', ' ', label).split())
        if label_tokens & goal_tokens:
            matched.append(inp)

    return matched if matched else inputs


def _extract_fields(inputs: list, base_credentials: dict) -> List[Dict]:
    """Convert DOM inputs to a normalised field list with variable names."""
    skip_types = {"button", "submit", "reset", "hidden", "image"}
    fields = []
    seen = set()
    for inp in inputs:
        t = (inp.get("type") or "text").lower()
        if t in skip_types:
            continue
        label = (inp.get("placeholder") or inp.get("name") or inp.get("id") or "").strip()
        if not label or label in seen:
            continue
        seen.add(label)
        # Derive variable name: match to base_credentials key or convert label
        var = _to_var(label, base_credentials)
        required = t in ("email",) or _looks_required(inp)
        fields.append({
            "variable": var,
            "type":     t,
            "label":    label,
            "required": required,
        })
    return fields


def _to_var(label: str, base_credentials: dict) -> str:
    """Map a field label to the snake_case variable name used in test_data."""
    label_lower = label.lower().strip()
    # Try to find an exact or fuzzy match in base_credentials keys
    for k in base_credentials:
        if k.lower().replace("_", " ") == label_lower:
            return k
        if k.lower() in label_lower or label_lower in k.lower():
            return k
    # Default: snake_case the label
    return re.sub(r"[^a-z0-9]+", "_", label_lower).strip("_")


def _looks_required(inp: dict) -> bool:
    """Heuristic: is this field likely required?"""
    attrs = str(inp).lower()
    return "required" in attrs or inp.get("type") in ("email", "password", "tel")


def _call_llm(session_id: str, page_name: str, prompt: str) -> Optional[List[Dict]]:
    """Call LLM and parse the JSON scenario array."""
    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            return None
        raw = call_llm(prompt, system=_SYSTEM,
                       session_id=session_id, agent="ScenarioGeneratorAgent",
                       page=page_name, max_tokens=2500)
        return _parse_json_array(raw or "")
    except Exception as e:
        terminal_log(session_id, "ScenarioGeneratorAgent",
                     f"  LLM error: {type(e).__name__}: {e}", level="DEBUG", page=page_name)
        return None


def _parse_json_array(text: str) -> Optional[List[Dict]]:
    """Robustly extract a JSON array from LLM output."""
    text = re.sub(r"```json?\s*", "", text).replace("```", "").strip()
    m = re.search(r"\[[\s\S]*\]", text)
    if not m:
        return None
    try:
        parsed = json.loads(m.group())
        if isinstance(parsed, list):
            return [s for s in parsed if isinstance(s, dict)]
    except Exception:
        pass
    return None


def _validate(scenarios: List[Dict], fields: List[Dict]) -> List[Dict]:
    """Ensure every scenario has required keys with sensible defaults."""
    valid_types = {"positive", "negative", "boundary", "security", "business_logic"}
    field_vars = {f["variable"] for f in fields}
    result = []
    for s in scenarios:
        if not isinstance(s, dict):
            continue
        name = re.sub(r"[^a-z0-9_]", "_", (s.get("name") or "scenario").lower())
        stype = s.get("type", "negative")
        if stype not in valid_types:
            stype = "negative"
        targets = [v for v in (s.get("fields_to_target") or []) if v in field_vars]
        result.append({
            "name":             name,
            "type":             stype,
            "title":            (s.get("title") or name.replace("_", " ").title())[:80],
            "description":      s.get("description") or "",
            "expected_outcome": s.get("expected_outcome") or "",
            "fields_to_target": targets or [f["variable"] for f in fields],
            "priority":         max(1, min(4, int(s.get("priority") or 3))),
        })
    return result
