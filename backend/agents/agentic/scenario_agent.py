"""
agents/agentic/scenario_agent.py — Enterprise Scenario Expansion Engine  [Phase 0]

Converts a single user goal into a complete test suite covering every important
test dimension without any manual scenario authoring:

  POSITIVE  — happy_path (user data), role-specific runs per configured role
  NEGATIVE  — empty_required (validation), invalid_format (format errors)
  BOUNDARY  — boundary_values (min/max lengths)
  SECURITY  — sql_injection, xss_payload

Activated when config["auto_scenarios"] = true.  Default: happy_path only.

Config options:
  auto_scenarios   : bool            — enable full expansion (default False)
  scenario_types   : list[str]       — which scenarios to run (see SCENARIO_ORDER)
  roles            : list[{name, credentials}] — run happy_path for each role
  skip_security    : bool            — omit sqli/xss (default False)

Output:  list of row-dicts consumed by the orchestrator per-row loop:
  [
    {
      "scenario":        "happy_path",
      "scenario_type":   "positive" | "negative" | "security" | "boundary",
      "description":     "human-readable name",
      "test_data":       { field: value, ... },
      "expected_outcome":"what should happen after all steps",
      "role":            "default" | role_name,
      "priority":        int,          — lower = run first
    },
    ...
  ]
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log, emit

# ── Scenario catalogue ────────────────────────────────────────────────────────

# Maps agentic scenario names → ScenarioEngine keys
_ENGINE_KEY: Dict[str, str] = {
    "happy_path":      "happy_path",
    "empty_required":  "empty_submit",
    "invalid_format":  "invalid_format",
    "boundary_values": "boundary_values",
    "special_chars":   "special_characters",
    "unicode_data":    "unicode_data",
    "sql_injection":   "sql_injection",
    "xss_payload":     "xss_payload",
}

# Scenario metadata
_META: Dict[str, dict] = {
    "happy_path":     {"type": "positive",  "priority": 1,
                       "desc": "Valid data — goal should succeed",
                       "outcome": "All steps pass; page shows success state"},
    "empty_required": {"type": "negative",  "priority": 2,
                       "desc": "All required fields empty — validation errors expected",
                       "outcome": "Form shows required-field validation errors"},
    "invalid_format": {"type": "negative",  "priority": 3,
                       "desc": "Wrong format per field (bad email, etc.)",
                       "outcome": "Form shows format-validation error messages"},
    "boundary_values":{"type": "boundary",  "priority": 4,
                       "desc": "Minimum-length boundary values",
                       "outcome": "Form accepts or rejects gracefully at boundaries"},
    "special_chars":  {"type": "boundary",  "priority": 5,
                       "desc": "Apostrophes, accents, ampersands",
                       "outcome": "Form handles special characters without corruption"},
    "unicode_data":   {"type": "boundary",  "priority": 6,
                       "desc": "Multi-byte characters (CJK, Cyrillic, Arabic)",
                       "outcome": "Form handles unicode without encoding errors"},
    "sql_injection":  {"type": "security",  "priority": 7,
                       "desc": "SQL injection payloads in all fields",
                       "outcome": "Application rejects or escapes SQL metacharacters"},
    "xss_payload":    {"type": "security",  "priority": 8,
                       "desc": "Cross-site scripting payloads in all fields",
                       "outcome": "Application escapes XSS without executing scripts"},
}

# Sensible default suite — broad coverage without security noise
_DEFAULT_SUITE = ["happy_path", "empty_required", "invalid_format", "boundary_values"]

# Order in which scenarios are executed
SCENARIO_ORDER = [
    "happy_path", "empty_required", "invalid_format",
    "boundary_values", "special_chars", "unicode_data",
    "sql_injection", "xss_payload",
]


# ── DOM-input → locator-format bridge ────────────────────────────────────────

def _dom_inputs_to_locators(inputs: list) -> list:
    """
    Convert page_analyzer DOM inputs to the format expected by ScenarioEngine.
    ScenarioEngine needs: [{label, type, element_type}, ...]
    """
    result = []
    skip = {"button", "submit", "reset", "image", "hidden", "iframe"}
    for inp in inputs:
        t = (inp.get("type") or "text").lower()
        if t in skip:
            continue
        label = (inp.get("placeholder") or inp.get("name") or inp.get("id") or "").strip()
        if not label:
            continue
        result.append({
            "label":        label,
            "type":         t,
            "element_type": t,
            "locator":      f'[name="{inp.get("name","")}"]' if inp.get("name") else "",
        })
    return result


# ── LLM scenario enhancement ──────────────────────────────────────────────────

_LLM_SYSTEM = (
    "You are an expert QA engineer. Generate page-specific test data for UI automation. "
    "Output only valid JSON — no markdown, no explanation."
)

_LLM_PROMPT = """\
Generate test data for a Playwright UI test on this page.

PAGE TYPE : {page_type}
GOAL      : {goal}
INPUTS    : {inputs}
USER DATA : {user_data}

Return ONLY a JSON object. Top-level keys must be scenario names from this list:
{scenario_list}

Each value is a flat object mapping field-name (snake_case) to string value.
For happy_path: use the USER DATA above if provided; make other values realistic.
For empty_required: all values must be "".
For invalid_format: use deliberately wrong formats (e.g. "not-an-email" for email fields).
For sql_injection: use SQL injection payloads.
For xss_payload: use XSS payloads.

Output only the JSON object."""


def _llm_enhance(
    session_id: str, page_name: str, goal: str,
    page_type: str, inputs: list, requested: list,
    base_data: dict,
) -> Optional[Dict]:
    """Call LLM to generate page-specific test data. Returns dict or None."""
    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            return None

        inputs_text = "; ".join(
            f"{i.get('placeholder') or i.get('name','')} ({i.get('type','text')})"
            for i in inputs[:12] if not i.get("type","").lower() in ("button","submit","hidden")
        ) or "(none)"

        prompt = _LLM_PROMPT.format(
            page_type=page_type,
            goal=goal[:200],
            inputs=inputs_text,
            user_data=json.dumps(base_data) if base_data else "(none)",
            scenario_list=", ".join(
                _ENGINE_KEY.get(s, s) for s in requested
            ),
        )

        raw = call_llm(prompt, system=_LLM_SYSTEM,
                       session_id=session_id, agent="ScenarioAgent",
                       page=page_name, max_tokens=1400)

        clean = re.sub(r"```json?\s*", "", raw or "").replace("```", "").strip()
        m = re.search(r"\{[\s\S]*\}", clean)
        if not m:
            return None
        parsed = json.loads(m.group())
        if not isinstance(parsed, dict):
            return None
        return parsed

    except Exception as e:
        terminal_log(session_id, "ScenarioAgent",
                     f"  LLM enhancement skipped: {type(e).__name__}: {e}",
                     level="DEBUG", page=page_name)
        return None


# ── User scenario normalisation ───────────────────────────────────────────────

_USER_SCEN_PROMPT = """\
Convert these user-provided test scenario descriptions into proper QA scenario specifications.

PAGE  : {page_name}
GOAL  : {goal}

USER SCENARIOS (one per line):
{scenarios_text}

Return a JSON array where each element is:
{{
  "name": "snake_case_unique_id",
  "type": "positive|negative|boundary|security|business_logic",
  "title": "Short readable title (max 60 chars)",
  "description": "What this test covers in 1 sentence",
  "expected_outcome": "What the app should do when this scenario runs",
  "fields_to_target": [],
  "priority": 1
}}

Rules:
- positive  → happy-path / intended usage
- negative  → empty or invalid input validation
- boundary  → edge values (min/max)
- security  → injection/XSS
- business_logic → business rules, state checks
- Set priority = 1 for all user-defined scenarios (they run first)

Return ONLY the JSON array."""


def _normalize_user_scenarios(
    raw: List,
    user_test_data: dict,
    base_credentials: dict,
    session_id: str = "",
    page_name: str = "",
    goal: str = "",
) -> List[Dict]:
    """
    Convert user-supplied scenario input into normalised ScenarioSpec dicts.

    Accepts:
      - list of strings  → one scenario description per string
      - list of dicts    → already in ScenarioSpec-like format
      - mixed list       → handled gracefully

    User scenarios always get priority=1 so they run BEFORE AI-generated ones.
    """
    if not raw:
        return []

    spec_items: List[Dict] = []
    text_items: List[str]  = []

    for item in raw:
        if isinstance(item, dict):
            spec_items.append(item)
        elif isinstance(item, str) and item.strip():
            text_items.append(item.strip())

    # Normalise already-structured dicts
    normalized: List[Dict] = []
    for i, s in enumerate(spec_items):
        name = re.sub(r"[^a-z0-9_]", "_", (s.get("name") or f"user_scenario_{i+1}").lower()).strip("_")
        normalized.append({
            "name":             name,
            "type":             s.get("type") or "positive",
            "title":            (s.get("title") or name.replace("_", " ").title())[:80],
            "description":      s.get("description") or "",
            "expected_outcome": s.get("expected_outcome") or "",
            "fields_to_target": s.get("fields_to_target") or [],
            "priority":         1,   # user-defined always first
        })

    # Convert plain-text descriptions via LLM (or fallback)
    if text_items:
        llm_specs = _llm_convert_text_scenarios(text_items, page_name, goal, session_id)
        if llm_specs:
            normalized.extend(llm_specs)
        else:
            # Minimal fallback: one spec per description line
            for i, desc in enumerate(text_items):
                safe_name = re.sub(r"[^a-z0-9_]", "_", desc.lower()[:40]).strip("_") or f"user_scenario_{i+1}"
                normalized.append({
                    "name":             safe_name,
                    "type":             "positive",
                    "title":            desc[:60],
                    "description":      desc,
                    "expected_outcome": "User-defined scenario completes without errors.",
                    "fields_to_target": [],
                    "priority":         1,
                })

    return normalized


def _llm_convert_text_scenarios(
    texts: List[str],
    page_name: str,
    goal: str,
    session_id: str,
) -> List[Dict]:
    """Use LLM to convert plain-text scenario descriptions into ScenarioSpec dicts."""
    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            return []

        prompt = _USER_SCEN_PROMPT.format(
            page_name=page_name or "unknown",
            goal=(goal or "")[:200],
            scenarios_text="\n".join(f"{i+1}. {t}" for i, t in enumerate(texts)),
        )
        raw = call_llm(prompt, system=_LLM_SYSTEM,
                       session_id=session_id, agent="ScenarioAgent",
                       page=page_name, max_tokens=1000)
        clean = re.sub(r"```json?\s*", "", raw or "").replace("```", "").strip()
        m = re.search(r"\[[\s\S]*\]", clean)
        if not m:
            return []
        parsed = json.loads(m.group())
        if not isinstance(parsed, list):
            return []

        result = []
        for i, s in enumerate(parsed):
            if not isinstance(s, dict):
                continue
            name = re.sub(r"[^a-z0-9_]", "_", (s.get("name") or f"user_scenario_{i+1}").lower()).strip("_")
            result.append({
                "name":             name,
                "type":             s.get("type") or "positive",
                "title":            (s.get("title") or name.replace("_", " ").title())[:80],
                "description":      s.get("description") or "",
                "expected_outcome": s.get("expected_outcome") or "",
                "fields_to_target": s.get("fields_to_target") or [],
                "priority":         1,
            })
        return result
    except Exception:
        return []


# ── Public API ────────────────────────────────────────────────────────────────

def expand_goal(
    session_id: str,
    page_name: str,
    goal: str,
    page_context: dict,
    config: dict,
    base_credentials: dict,
    user_scenarios: Optional[List] = None,
    user_test_data: Optional[Dict] = None,
) -> List[Dict]:
    """
    Enterprise scenario expansion pipeline:

    Pass 1 — ScenarioGeneratorAgent (LLM) analyses the real page DOM and
             produces a page-specific list of 10-20 scenario specs covering
             positive, negative, boundary, security, and business-logic dimensions.

    Pass 2 — TestDataGeneratorAgent (LLM) generates precise test data for EVERY
             scenario in a single batched call, applying the "one variable at a
             time" principle so each negative scenario isolates exactly one failure.

    Pass 3 — Role multiplication: if config["roles"] is defined, each role gets
             its own copy of the happy_path scenario with role-specific credentials.

    When config["auto_scenarios"] is False, returns a single happy_path row
    (legacy behaviour, zero extra LLM calls).
    """
    auto  = config.get("auto_scenarios", True)
    roles: List[Dict] = config.get("roles", [])

    # ── Normalise user-defined scenarios (per-page, highest priority) ─────────
    user_scenario_specs = _normalize_user_scenarios(
        user_scenarios or [],
        user_test_data or {},
        base_credentials,
        session_id=session_id,
        page_name=page_name,
        goal=goal,
    )
    _u_names = {s["name"] for s in user_scenario_specs}

    if user_scenario_specs:
        terminal_log(session_id, "ScenarioAgent",
                     f"  {len(user_scenario_specs)} user-defined scenario(s) loaded for '{page_name}'",
                     level="INFO", page=page_name)

    if not auto:
        if user_scenario_specs:
            # User gave scenarios → use those, still cap at 7
            auto_row = _make_row("valid_submission", base_credentials,
                                 role="default", priority=1,
                                 title="Valid Form Submission",
                                 desc="Submit with user-provided credentials.",
                                 outcome="Goal succeeds.",
                                 stype="positive")
            _utd = {**base_credentials, **(user_test_data or {})}
            rows = [_make_row(s["name"], _utd,
                              role="default", priority=1,
                              title=s["title"], desc=s["description"],
                              outcome=s["expected_outcome"],
                              stype=s.get("type", "positive"),
                              fields_to_target=s.get("fields_to_target", []))
                    for s in user_scenario_specs][:7]
            return rows if rows else [auto_row]
        return [_make_row("valid_submission", base_credentials,
                          role="default", priority=1,
                          title="Valid Form Submission",
                          desc="Submit with user-provided credentials.",
                          outcome="Goal succeeds.",
                          stype="positive")]

    # How many AI slots remain after reserving space for user scenarios
    _ai_budget = max(1, 7 - len(user_scenario_specs))

    # ── Pass 1: LLM generates the scenario matrix ─────────────────────────────
    try:
        from agents.agentic.scenario_generator_agent import generate_scenarios
        ai_specs = generate_scenarios(
            session_id, page_name, goal, page_context, base_credentials,
        )
    except Exception as e:
        terminal_log(session_id, "ScenarioAgent",
                     f"  ScenarioGeneratorAgent failed ({e}), using static fallback",
                     level="WARN", page=page_name)
        ai_specs = _static_specs(page_context, base_credentials)

    if not ai_specs:
        ai_specs = _static_specs(page_context, base_credentials)

    # Apply skip_security filter
    if config.get("skip_security", False):
        ai_specs = [s for s in ai_specs if s.get("type") != "security"]

    # Remove AI scenarios that duplicate user-defined names, then cap to budget
    ai_specs = [s for s in ai_specs if s["name"] not in _u_names][:_ai_budget]

    # Final merged list: user-defined FIRST, then AI
    scenario_specs = user_scenario_specs + ai_specs

    # ── Pass 2: LLM generates test data for every scenario ────────────────────
    try:
        from agents.agentic.test_data_generator_agent import generate_all_test_data
        test_data_map = generate_all_test_data(
            session_id, page_name, scenario_specs, page_context, base_credentials,
        )
    except Exception as e:
        terminal_log(session_id, "ScenarioAgent",
                     f"  TestDataGeneratorAgent failed ({e}), using base data",
                     level="WARN", page=page_name)
        test_data_map = {s["name"]: dict(base_credentials) for s in scenario_specs}

    # User-defined scenarios use the page-level custom_test_data as their base
    _utd_merged = {**base_credentials, **(user_test_data or {})}
    for s in user_scenario_specs:
        test_data_map[s["name"]] = {**_utd_merged, **test_data_map.get(s["name"], {})}

    # ── Pass 3: Build orchestrator row list ───────────────────────────────────
    rows: List[Dict] = []

    for spec in scenario_specs:
        name = spec["name"]
        stype = spec.get("type", "negative")
        td = test_data_map.get(name, base_credentials)

        # happy_path / positive scenarios always honour user-supplied creds
        if stype == "positive":
            td = {**td, **{k: str(v) for k, v in base_credentials.items()
                           if isinstance(v, (str, int, float))}}

        rows.append(_make_row(
            name, td,
            role="default",
            priority=spec.get("priority", 3),
            title=spec.get("title", name),
            desc=spec.get("description", ""),
            outcome=spec.get("expected_outcome", ""),
            stype=stype,
            fields_to_target=spec.get("fields_to_target", []),
        ))

    # Role multiplication — run positive scenarios for each defined role
    role_rows: List[Dict] = []
    positive_rows = [r for r in rows if r["scenario_type"] == "positive"]
    for role in roles:
        role_name  = role.get("name", "role")
        role_creds = role.get("credentials", {})
        for pr in positive_rows:
            role_rows.append(_make_row(
                f"{pr['scenario']}_{role_name}",
                {**pr["test_data"], **role_creds},
                role=role_name,
                priority=pr["priority"],
                title=f"{pr['title']} — {role_name}",
                desc=f"Run as role: {role_name}",
                outcome=f"Goal succeeds with {role_name} permissions",
                stype="positive",
            ))

    # Insert role rows right after their source positive row
    if role_rows:
        rows = role_rows + [r for r in rows if r["scenario_type"] != "positive"] + \
               [r for r in rows if r["scenario_type"] == "positive"]

    rows.sort(key=lambda r: r["priority"])

    # ── Hard bounds: 1 ≤ scenarios ≤ 7 ──────────────────────────────────────
    if len(rows) > 7:
        terminal_log(session_id, "ScenarioAgent",
                     f"  Capping {len(rows)} → 7 top-priority scenarios",
                     level="INFO", page=page_name)
        rows = rows[:7]

    if not rows:
        terminal_log(session_id, "ScenarioAgent",
                     "  No scenarios built — inserting happy_path fallback",
                     level="WARN", page=page_name)
        rows = [_make_row("valid_submission", base_credentials,
                          role="default", priority=1,
                          title="Valid Form Submission",
                          desc="Submit with user-provided credentials.",
                          outcome="Goal succeeds.",
                          stype="positive")]

    total = len(rows)
    by_type = {}
    for r in rows:
        by_type[r["scenario_type"]] = by_type.get(r["scenario_type"], 0) + 1

    terminal_log(session_id, "ScenarioAgent",
                 f"  ✓ {total} scenario rows ready: "
                 + " | ".join(f"{v} {k}" for k, v in sorted(by_type.items())),
                 level="SUCCESS", page=page_name)

    emit(session_id, "scenarios_ready", {
        "agent":  "ScenarioAgent",
        "page":   page_name,
        "count":  total,
        "by_type": by_type,
        "scenarios": [{"name": r["scenario"], "type": r["scenario_type"],
                        "title": r.get("title", r["scenario"])} for r in rows],
        "msg": f"  🧪 {total} scenarios ready for '{page_name}'",
    })

    return rows


# ── Row factory ───────────────────────────────────────────────────────────────

def _make_row(
    scenario: str,
    test_data: dict,
    *,
    role: str = "default",
    priority: int = 1,
    title: str = "",
    desc: str = "",
    outcome: str = "",
    stype: str = "",
    fields_to_target: list = None,
) -> Dict:
    meta = _META.get(scenario, _META.get("happy_path", {}))
    resolved_type = stype or meta.get("type", "positive")
    return {
        "scenario":         scenario,
        "scenario_type":    resolved_type,
        "title":            title or meta.get("title", scenario.replace("_", " ").title()),
        "description":      desc or meta.get("desc", scenario),
        "test_data":        dict(test_data),
        "expected_outcome": outcome or meta.get("outcome", ""),
        "role":             role,
        "priority":         priority,
        "fields_to_target": fields_to_target or [],
    }


# ── Static spec fallback (no LLM) ────────────────────────────────────────────

def _static_specs(page_context: dict, base_credentials: dict) -> List[Dict]:
    """Minimal deterministic scenario list when both LLM agents are unavailable."""
    dom = page_context.get("dom", {})
    inputs = [i for i in dom.get("inputs", [])
              if (i.get("type") or "text").lower()
              not in ("button", "submit", "reset", "hidden", "image")]
    import re as _re
    all_vars = []
    for inp in inputs:
        label = (inp.get("placeholder") or inp.get("name") or "").strip()
        if label:
            var = _re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
            all_vars.append(var)

    # Click-only page — no inputs → return interaction scenarios, not form-security tests
    if not all_vars:
        from agents.agentic.scenario_generator_agent import _static_click_fallback
        clickables = [
            (b.get("text") or b.get("aria_label") or "").strip()
            for b in dom.get("buttons", []) if (b.get("text") or b.get("aria_label") or "").strip()
        ]
        return _static_click_fallback(clickables, "")

    specs = [
        {"name": "valid_submission",    "type": "positive",  "title": "Valid Form Submission",
         "description": "All fields valid.", "expected_outcome": "Form submits successfully.",
         "fields_to_target": all_vars, "priority": 1},
        {"name": "all_fields_empty",    "type": "negative",  "title": "All Fields Empty",
         "description": "Submit with all fields empty.", "expected_outcome": "Validation errors shown.",
         "fields_to_target": all_vars, "priority": 1},
        {"name": "sql_injection",       "type": "security",  "title": "SQL Injection",
         "description": "SQL payloads in all fields.", "expected_outcome": "Payloads escaped/rejected.",
         "fields_to_target": all_vars, "priority": 2},
        {"name": "xss_payload",         "type": "security",  "title": "XSS Payload",
         "description": "Script tags in all fields.", "expected_outcome": "HTML encoded; no JS executes.",
         "fields_to_target": all_vars, "priority": 2},
        {"name": "max_length_inputs",   "type": "boundary",  "title": "Maximum Length Values",
         "description": "300-char strings in all text fields.", "expected_outcome": "Handled gracefully.",
         "fields_to_target": all_vars, "priority": 3},
        {"name": "unicode_characters",  "type": "boundary",  "title": "Unicode / International Input",
         "description": "CJK, Arabic, emoji characters.", "expected_outcome": "No encoding errors.",
         "fields_to_target": all_vars, "priority": 3},
    ]
    return specs


# ── Helper used by orchestrator to extract row fields ─────────────────────────

def extract_row(row) -> tuple:
    """
    Extract (test_data, scenario_name, scenario_type, description) from a row.
    Handles both scenario dicts (new) and plain test-data dicts (legacy).
    """
    if isinstance(row, dict) and "scenario" in row:
        return (
            row.get("test_data", {}),
            row.get("scenario", "test"),
            row.get("scenario_type", "positive"),
            row.get("description", row.get("scenario", "test")),
        )
    # Legacy flat dict
    return row, "scenario_1", "positive", "User test data"
