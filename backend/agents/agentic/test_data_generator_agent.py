"""
agents/agentic/test_data_generator_agent.py — LLM-Powered Test Data Generation Agent

Generates specific, scenario-appropriate test data for every ScenarioSpec in
one batched LLM call. This is the "data brain" of the test pipeline.

Enterprise principle applied — "one variable at a time":
    Each negative/boundary/security scenario keeps ALL other fields valid
    and only changes the field(s) under test. This isolates the failure
    signal so defect reports are actionable.

    e.g. for "empty_email" scenario:
        full_name        = "John Smith"        ← valid (unchanged)
        email            = ""                  ← empty  (under test)
        current_address  = "123 Main St"       ← valid (unchanged)
        permanent_address = "456 Oak Ave"      ← valid (unchanged)

Fallback behaviour:
    If LLM is unavailable, the ScenarioEngine's deterministic templates are used
    for common scenario types (sql_injection, xss_payload, boundary_values, etc.)
    and base_credentials are used for positive scenarios.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Dict, List, Optional

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log

# ── Static payloads for fallback (ScenarioEngine-compatible) ──────────────────

_SQL_PAYLOAD = "' OR '1'='1'; DROP TABLE users; --"
_XSS_PAYLOAD = "<script>alert('XSS')</script>"
_LONG_TEXT   = "A" * 300
_UNICODE_STR = "王芳 🎉 محمد العربي ñoño"
_WHITESPACE  = "   "

_STATIC_DATA: Dict[str, callable] = {
    "sql_injection":    lambda fields: {v: _SQL_PAYLOAD for v in fields},
    "xss_payload":      lambda fields: {v: _XSS_PAYLOAD for v in fields},
    "max_length":       lambda fields: {v: _LONG_TEXT   for v in fields},
    "unicode":          lambda fields: {v: _UNICODE_STR for v in fields},
    "whitespace":       lambda fields: {v: _WHITESPACE  for v in fields},
}

# ── LLM prompt ────────────────────────────────────────────────────────────────

_SYSTEM = (
    "You are a senior QA engineer generating test data for UI automation. "
    "Output ONLY valid JSON. No markdown, no explanation."
)

_PROMPT = """\
Generate test data for EVERY scenario listed below in ONE response.

FORM FIELDS (variable_name | html_type | label):
{fields_table}

BASE VALID DATA (use for unchanged fields in negative/boundary/security scenarios):
{base_data}

SCENARIOS TO COVER:
{scenarios_list}

─────────────────────────────────────────────────────────────
RULES:
1. "positive" scenarios → use base valid data above (realistic values).
2. "negative / empty field" → set ONLY the targeted field to ""; all others use base data.
3. "negative / invalid format" → set targeted field to clearly wrong value (e.g. email without @).
4. "boundary / max_length" → fill targeted text/textarea fields with 300-character string.
5. "boundary / min_length" → fill with 1 valid character (e.g. "A", "a@b.c").
6. "boundary / whitespace" → fill targeted fields with "   " (spaces only).
7. "boundary / unicode" → fill with: "王芳 محمد العربي 🎉 ñoño".
8. "security / sql_injection" → fill ALL fields with: ' OR '1'='1'; DROP TABLE users; --
9. "security / xss" → fill ALL fields with: <script>alert('xss')</script>
10. "business_logic" → design data to trigger the specific rule described.

OUTPUT FORMAT — single JSON object, keys = scenario names from the list above:
{{
  "scenario_name_1": {{ "variable1": "value", "variable2": "value" }},
  "scenario_name_2": {{ "variable1": "value", "variable2": "value" }},
  ...
}}

Cover EVERY scenario. Return ONLY the JSON object."""


# ── Public API ────────────────────────────────────────────────────────────────

def generate_all_test_data(
    session_id: str,
    page_name: str,
    scenarios: List[Dict],
    page_context: dict,
    base_credentials: dict,
) -> Dict[str, Dict]:
    """
    Generate test data for all scenarios in a single batched LLM call.

    Returns: { scenario_name: { field_variable: value, ... }, ... }

    Falls back to static payloads per scenario type if LLM is unavailable.
    """
    if not scenarios:
        return {}

    dom = page_context.get("dom", {})
    inputs = dom.get("inputs", [])
    fields = _extract_field_list(inputs, base_credentials)

    if not fields:
        return {s["name"]: dict(base_credentials) for s in scenarios}

    fields_table = "\n".join(
        f"  {f['var']:<25} | {f['type']:<10} | {f['label']}"
        for f in fields
    )

    scenarios_list = "\n".join(
        f"  {i+1:2}. {s['name']:<40} [{s['type']}] "
        f"target={s.get('fields_to_target',[])} — {s['description'][:80]}"
        for i, s in enumerate(scenarios)
    )

    prompt = _PROMPT.format(
        fields_table=fields_table,
        base_data=json.dumps(base_credentials, indent=2) if base_credentials else "(none)",
        scenarios_list=scenarios_list,
    )

    terminal_log(session_id, "TestDataGeneratorAgent",
                 f"  Generating test data for {len(scenarios)} scenario(s)…",
                 level="INFO", page=page_name)

    llm_data = _call_llm(session_id, page_name, prompt)

    if llm_data:
        # Merge with static fallbacks for any missing scenarios
        result = _merge_with_fallback(llm_data, scenarios, fields, base_credentials)
        terminal_log(session_id, "TestDataGeneratorAgent",
                     f"  ✓ Test data ready for {len(result)} scenario(s)",
                     level="SUCCESS", page=page_name)
        return result
    else:
        terminal_log(session_id, "TestDataGeneratorAgent",
                     "  LLM unavailable — using static payloads",
                     level="WARN", page=page_name)
        return _static_generate(scenarios, fields, base_credentials)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _extract_field_list(inputs: list, base_credentials: dict) -> List[Dict]:
    skip = {"button", "submit", "reset", "hidden", "image"}
    seen, fields = set(), []
    for inp in inputs:
        t = (inp.get("type") or "text").lower()
        if t in skip:
            continue
        label = (inp.get("placeholder") or inp.get("name") or "").strip()
        if not label or label in seen:
            continue
        seen.add(label)
        var = _to_var(label, base_credentials)
        fields.append({"var": var, "type": t, "label": label})
    return fields


def _to_var(label: str, base_credentials: dict) -> str:
    label_lower = label.lower().strip()
    for k in base_credentials:
        if k.lower().replace("_", " ") == label_lower:
            return k
        if k.lower() in label_lower or label_lower in k.lower():
            return k
    return re.sub(r"[^a-z0-9]+", "_", label_lower).strip("_")


def _call_llm(session_id: str, page_name: str, prompt: str) -> Optional[Dict]:
    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            return None
        raw = call_llm(prompt, system=_SYSTEM,
                       session_id=session_id, agent="TestDataGeneratorAgent",
                       page=page_name, max_tokens=3000)
        return _parse_json_object(raw or "")
    except Exception as e:
        terminal_log(session_id, "TestDataGeneratorAgent",
                     f"  LLM error: {type(e).__name__}: {e}", level="DEBUG", page=page_name)
        return None


def _parse_json_object(text: str) -> Optional[Dict]:
    text = re.sub(r"```json?\s*", "", text).replace("```", "").strip()
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        parsed = json.loads(m.group())
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return None


def _merge_with_fallback(
    llm_data: Dict,
    scenarios: List[Dict],
    fields: List[Dict],
    base_credentials: dict,
) -> Dict[str, Dict]:
    """
    Merge LLM output with static fallback for any scenarios the LLM missed.
    Also ensure all field variables are present in each scenario's data.
    """
    static = _static_generate(scenarios, fields, base_credentials)
    result = {}
    all_vars = [f["var"] for f in fields]

    for s in scenarios:
        name = s["name"]
        if name in llm_data and isinstance(llm_data[name], dict):
            # Use LLM data, fill in any missing fields from base_credentials
            row = {v: str(base_credentials.get(v, "")) for v in all_vars}
            row.update({
                k: str(v) for k, v in llm_data[name].items()
                if k in all_vars
            })
            result[name] = row
        else:
            # Fall back to static for this scenario
            result[name] = static.get(name, dict(base_credentials))

    return result


def _static_generate(
    scenarios: List[Dict],
    fields: List[Dict],
    base_credentials: dict,
) -> Dict[str, Dict]:
    """Produce test data without LLM using type-based static payloads."""
    all_vars = [f["var"] for f in fields]
    email_vars = [f["var"] for f in fields if f["type"] == "email"]
    result = {}

    for s in scenarios:
        name = s["name"]
        stype = s.get("type", "negative")
        targets = s.get("fields_to_target", all_vars)

        # Start from a copy of base valid data
        row: Dict = {v: str(base_credentials.get(v, "")) for v in all_vars}

        if stype == "positive":
            pass  # row is already base data

        elif stype == "negative":
            n = name.lower()
            if "empty" in n or "blank" in n:
                for v in targets:
                    row[v] = ""
            elif "invalid" in n or "format" in n:
                for v in targets:
                    if v in email_vars:
                        row[v] = "notavalidemail"
                    else:
                        row[v] = "!!INVALID!!"
            else:
                for v in targets:
                    row[v] = ""

        elif stype == "boundary":
            n = name.lower()
            for v in targets:
                if "max" in n or "long" in n:
                    row[v] = _LONG_TEXT
                elif "white" in n or "space" in n:
                    row[v] = _WHITESPACE
                elif "unicode" in n or "emoji" in n:
                    row[v] = _UNICODE_STR
                elif "min" in n or "short" in n:
                    row[v] = "A" if v not in email_vars else "a@b.c"
                else:
                    row[v] = _LONG_TEXT

        elif stype == "security":
            n = name.lower()
            payload = _XSS_PAYLOAD if "xss" in n else _SQL_PAYLOAD
            for v in targets:
                row[v] = payload

        elif stype == "business_logic":
            # Duplicate: use same base data (re-submit)
            pass

        result[name] = row

    return result
