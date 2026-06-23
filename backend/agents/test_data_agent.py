"""
agents/test_data_agent.py — TestDataAgent (Production Grade)

Generation order:
  1. LLM   — primary path. Generates all 8 scenarios with full page context
             (URL, steps, live DOM fields). Values are specific to THIS page.
  2. Engine — fallback path. ScenarioEngine builds deterministic baseline from
             field semantics when LLM is unavailable or returns bad JSON.
  3. Fill   — any scenario/field missing from LLM output is back-filled from
             the engine baseline so we always persist exactly 8 complete scenarios.

This means:
  • DemoQA register page → LLM generates "johndoe_test_2024" style username,
    registration-appropriate names, site-specific edge cases.
  • Checkout page → LLM generates card numbers, expiry, billing address values.
  • Static engine ONLY runs when LLM fails.
"""
from __future__ import annotations
import re, json, sys, os

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db
from agents.scenario_engine import (
    build_scenarios, normalize_llm_response, merge_llm_into_baseline, SCENARIOS
)


_LLM_SYSTEM = (
    "You are a senior QA automation engineer. "
    "Analyze web pages and generate prioritized test scenarios with realistic test data. "
    "Output ONLY valid JSON — no markdown, no explanation."
)

_LLM_PROMPT_TMPL = """\
Analyze this web page and choose the MOST IMPORTANT test scenarios to run, then generate test data for each.

PAGE:  {page_name}
URL:   {url}
TYPE:  {page_purpose}

WHAT THE USER DOES ON THIS PAGE:
{steps_block}

FORM FIELDS DETECTED (live DOM scan):
{locator_block}

USER-PROVIDED TEST DATA (MUST use exactly as-is in happy_path):
{user_data_block}

USER-DEFINED CUSTOM SCENARIOS (include ALL of these, generate appropriate test data):
{custom_scenarios_block}

━━━ YOUR TASK ━━━

Step 1 — Understand what this page actually does.
Step 2 — Select TOP PRIORITY scenarios (minimum 1, maximum 7 standard scenarios):
  ALWAYS include "happy_path" with the user's data above.
  Add these ONLY IF THEY APPLY to this page's real fields and purpose:
    "empty_submit"       — required fields that break when empty
    "boundary_values"    — fields with min/max length (names, zip, amounts)
    "invalid_format"     — fields with format rules (email, phone, date, card number)
    "special_characters" — free-text fields accepting user content
    "unicode_data"       — text fields that might receive international characters
    "sql_injection"      — text inputs that reach a backend database
    "xss_payload"        — text inputs rendered back as HTML

Step 3 — For pages with NO form input (product listing, order confirmation, nav):
  Return ONLY "happy_path" with an empty object {{}}.

Step 4 — Add ALL user-defined custom scenarios.
Step 5 — Generate specific, realistic string values for each scenario's fields.

Return ONLY valid JSON — no markdown fences, no comments:
{{
  "selected_scenarios": ["happy_path", "empty_submit"],
  "happy_path": {{"field_key": "realistic_value"}},
  "empty_submit": {{"field_key": ""}},
  "custom_scenario_name": {{"field_key": "value"}}
}}

Rules for data values:
- All values MUST be strings (no null, arrays, or nested objects)
- empty_submit: all fields must be "" empty string
- sql_injection: use real payloads — "' OR 1=1--", "'; DROP TABLE users;--"
- xss_payload: use real payloads — "<script>alert(1)</script>", "<img src=x onerror=alert(1)>"
- happy_path: if user-provided data is given above, use it exactly"""


def _build_locator_block(locators: list) -> str:
    """Format input-field locators for the LLM prompt."""
    _SKIP = {"button", "submit", "reset", "link", "iframe", "frame", "hidden", "image"}
    lines = []
    for l in locators[:25]:
        t = (l.get("type") or l.get("element_type") or "").lower()
        if t in _SKIP:
            continue
        label = l.get("label", "?")
        locator = l.get("locator", "?")
        lines.append(f"  {label} ({t or 'input'}): {locator}")
    return "\n".join(lines) or "  (no input fields found)"


def _infer_page_purpose(page_name: str, url: str, steps: list) -> str:
    """Derive a short plain-language description of the page's purpose."""
    combined = (page_name + " " + url + " " + " ".join(steps[:3])).lower()
    # Check confirmation BEFORE generic checkout to avoid false match
    if any(k in combined for k in ("complete", "confirm", "success", "thank", "order-complete", "checkout-complete")):
        return "Order confirmation page — purchase complete, no form input needed"
    if any(k in combined for k in ("login", "signin", "sign in", "log in", "authenticate")):
        return "Login page — user enters username/password to authenticate"
    if any(k in combined for k in ("register", "signup", "sign up", "create account")):
        return "Registration page — new user creates an account"
    if any(k in combined for k in ("step-one", "your information", "checkout-step-one")):
        return "Checkout info form — user enters first name, last name, and zip code"
    if any(k in combined for k in ("step-two", "overview", "checkout-step-two", "checkout-overview")):
        return "Checkout review page — user verifies order summary before finishing"
    if any(k in combined for k in ("checkout", "billing", "shipping")):
        return "Checkout form — user enters shipping/payment details"
    if any(k in combined for k in ("profile", "account settings", "edit user")):
        return "Profile settings page — user edits personal information"
    if any(k in combined for k in ("cart", "bag", "basket", "your cart")):
        return "Shopping cart — user reviews items before checkout, click Checkout button"
    if any(k in combined for k in ("inventory", "products", "catalog", "listing")):
        return "Product listing page — user browses products, no form input"
    if any(k in combined for k in ("product", "detail", "item", "onesie", "backpack", "fleece")):
        return "Product detail page — user views product info and clicks Add to cart"
    if any(k in combined for k in ("search", "filter", "sort", "find")):
        return "Search/filter page — user searches or filters content"
    return "General application page"


def _format_custom_scenarios_block(custom_scenarios: list) -> str:
    """Format user-defined custom scenarios for the LLM prompt."""
    if not custom_scenarios:
        return "(none — LLM decides which standard scenarios to include based on the page)"
    lines = []
    for sc in custom_scenarios[:10]:
        if isinstance(sc, str):
            parts = re.split(r'\s+[—\-–]\s+', sc, maxsplit=1)
            name = re.sub(r'[^a-z0-9_]', '_', parts[0].strip().lower())[:50].strip('_')
            desc = parts[1].strip() if len(parts) > 1 else parts[0].strip()
            lines.append(f'  - "{name}": {desc}')
        elif isinstance(sc, dict):
            name = re.sub(r'[^a-z0-9_]', '_', str(sc.get('name', '')).lower())[:50].strip('_')
            desc = sc.get('description', name)
            lines.append(f'  - "{name}": {desc}')
    return "\n".join(lines) if lines else "(none)"


def _sanitize_custom_names(custom_scenarios: list) -> list:
    """Return sanitized function-name-safe keys for custom scenarios."""
    names = []
    for sc in (custom_scenarios or [])[:10]:
        raw = sc if isinstance(sc, str) else sc.get('name', '')
        parts = re.split(r'\s+[—\-–]\s+', str(raw), maxsplit=1)
        name = re.sub(r'[^a-z0-9_]', '_', parts[0].strip().lower())[:50].strip('_')
        if name:
            names.append(name)
    return names


def _resolve_active_scenarios(
    e2e_only: bool,
    selected_scenarios,
    custom_scenarios: list,
) -> tuple[list, list]:
    """
    Return (standard_keys, custom_names) when caller provides explicit overrides.
    LLM-dynamic selection is handled inside run() — this only covers:
      1. e2e_only=True  → only happy_path
      2. explicit selected_scenarios override (from API/template/re-run)
    """
    custom_names = _sanitize_custom_names(custom_scenarios or [])

    if e2e_only:
        return ["happy_path"], []

    if selected_scenarios:
        standard = [s for s in selected_scenarios if s in SCENARIOS]
        if "happy_path" not in standard:
            standard = ["happy_path"] + standard
        return standard, custom_names

    # Return None → caller (run()) should use LLM-selected list
    return None, custom_names


def run(
    session_id: str,
    page_name: str,
    steps: list,
    locators: list,
    user_test_data: dict = None,
    e2e_only: bool = False,
    selected_scenarios=None,
    custom_scenarios: list = None,
) -> dict:
    """
    Generate + persist test scenarios for page_name.

    The LLM receives the full page context plus user-provided test data and
    custom scenarios, then freely decides which scenarios are most relevant
    (min 1, max 7 standard) and generates data for each in a single call.
    No static scenario mapping rules exist in this code — the LLM reasons freely.

    Args:
        session_id:         active pipeline session
        page_name:          page being processed
        steps:              enriched (or raw) automation steps
        locators:           list from db.get_locators()
        user_test_data:     {field: value} from config test_data — seeds happy_path
        e2e_only:           when True, generate only happy_path (golden-path smoke run)
        selected_scenarios: explicit list of standard scenario names (API/template override)
        custom_scenarios:   list of str/dict describing extra scenarios to add

    Returns:
        {scenario_name: {field: value}, ...}
    """
    user_test_data = user_test_data or {}

    # Resolve page URL and pre-compute custom names
    page_records = db.get_pages(session_id)
    page_url = next(
        (r.get("url_pattern") or "" for r in page_records if r["page_name"] == page_name),
        ""
    )
    active_custom = _sanitize_custom_names(custom_scenarios or [])

    # Explicit overrides (e2e_only / re-run with specific scenarios)
    forced_standard, _ = _resolve_active_scenarios(e2e_only, selected_scenarios, custom_scenarios)

    emit(session_id, "agent_start", {
        "agent": "TestDataAgent", "page": page_name,
        "msg": (
            f"► TestDataAgent: LLM selecting top-priority scenarios for {page_name} "
            f"({len(steps)} steps, {len(active_custom)} custom)…"
            + (" [e2e_only: happy_path]" if e2e_only else "")
            + (f" [override: {forced_standard}]" if forced_standard else "")
        ),
    })

    # ── Phase 1: LLM — unified scenario selection + data generation ──────────
    scenarios: dict = {}
    llm_succeeded = False
    llm_selected_standard: list = []

    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            raise RuntimeError("LLM not configured")

        steps_block = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(steps[:15]))
        locator_block = _build_locator_block(locators)
        user_data_block = (
            json.dumps(user_test_data, indent=2) if user_test_data else "  (none provided)"
        )
        custom_block = _format_custom_scenarios_block(custom_scenarios)
        page_purpose = _infer_page_purpose(page_name, page_url, steps)

        prompt = _LLM_PROMPT_TMPL.format(
            page_name=page_name,
            url=page_url or "(unknown)",
            page_purpose=page_purpose,
            steps_block=steps_block or "  (no steps recorded)",
            locator_block=locator_block,
            user_data_block=user_data_block,
            custom_scenarios_block=custom_block,
        )

        # Override instructions when the caller forces a specific scenario set
        if e2e_only:
            prompt += "\n\nOVERRIDE: Return ONLY happy_path. No other scenarios."
        elif forced_standard:
            prompt += f"\n\nOVERRIDE: Include ONLY these scenarios: {forced_standard}"

        terminal_log(session_id, "TestDataAgent",
                     f"  🧠 LLM selecting + generating scenarios for {page_name}…",
                     level="INFO", page=page_name)

        raw = call_llm(
            prompt,
            system=_LLM_SYSTEM,
            session_id=session_id, agent="TestDataAgent", page=page_name,
            max_tokens=2000,
        )

        clean = re.sub(r"```json?\s*", "", raw).replace("```", "").strip()
        m = re.search(r"\{[\s\S]*\}", clean)
        if not m:
            raise ValueError("No JSON object found in LLM response")

        parsed = json.loads(m.group())

        # Extract LLM's scenario selection list BEFORE normalizing
        llm_selected_list = parsed.pop("selected_scenarios", None)
        if isinstance(llm_selected_list, list):
            llm_selected_standard = [s for s in llm_selected_list if s in SCENARIOS]
            if "happy_path" not in llm_selected_standard:
                llm_selected_standard = ["happy_path"] + llm_selected_standard
        else:
            llm_selected_standard = []

        # Normalize the scenario data dicts
        llm_scenarios = normalize_llm_response(parsed)

        # Determine final standard scenario set
        if e2e_only:
            final_standard = ["happy_path"]
        elif forced_standard:
            final_standard = forced_standard
        elif llm_selected_standard:
            final_standard = llm_selected_standard
        else:
            # LLM didn't return selected_scenarios — infer from what keys it gave
            final_standard = [k for k in llm_scenarios if k in SCENARIOS]
            if "happy_path" not in final_standard:
                final_standard = ["happy_path"] + final_standard

        # Build scenarios dict: standard keys from LLM
        scenarios = {}
        for k in final_standard:
            if k in llm_scenarios and isinstance(llm_scenarios[k], dict):
                scenarios[k] = llm_scenarios[k]
            else:
                scenarios[k] = {}

        # Add custom scenarios from LLM response
        for k in active_custom:
            if k in llm_scenarios and isinstance(llm_scenarios[k], dict):
                scenarios[k] = llm_scenarios[k]
            else:
                scenarios.setdefault(k, {})

        if not scenarios:
            raise ValueError(f"LLM returned no usable scenario data; keys: {list(llm_scenarios)[:8]}")

        llm_succeeded = True
        active_standard_final = final_standard

        field_count = max((len(v) for v in scenarios.values()), default=0)
        emit(session_id, "data_parsed", {
            "agent": "TestDataAgent", "page": page_name,
            "msg": (
                f"  ✓ LLM selected {len(final_standard)} scenarios for {page_name}: "
                f"{final_standard}"
            ),
            "scenario_count": len(scenarios),
            "selected_scenarios": final_standard,
        })
        terminal_log(session_id, "TestDataAgent",
                     f"  ✓ LLM: {list(scenarios.keys())} × {field_count} fields",
                     level="INFO", page=page_name)

    except Exception as exc:
        terminal_log(session_id, "TestDataAgent",
                     f"  ⚠ LLM generation failed ({type(exc).__name__}: {exc}) "
                     f"— falling back to ScenarioEngine",
                     level="WARN", page=page_name)
        emit(session_id, "warn", {
            "agent": "TestDataAgent", "page": page_name,
            "msg": "  ⚠ LLM unavailable — using deterministic ScenarioEngine fallback",
            "error_type": type(exc).__name__,
            "error_detail": str(exc)[:300],
        })
        active_standard_final = forced_standard or list(SCENARIOS)

    # ── Phase 2: ScenarioEngine fallback / gap-fill ───────────────────────────
    engine_baseline = build_scenarios(locators, user_test_data,
                                      active_scenarios=active_standard_final)

    if not llm_succeeded:
        scenarios = {**engine_baseline, **{c: {} for c in active_custom}}
        terminal_log(session_id, "TestDataAgent",
                     f"  ◈ ScenarioEngine: {len(engine_baseline)} scenarios × "
                     f"{max((len(v) for v in engine_baseline.values()), default=0)} fields",
                     level="INFO", page=page_name)
    else:
        # Engine fills any gaps (missing fields) in LLM output for standard scenarios
        for scenario in active_standard_final:
            if scenario not in scenarios:
                scenarios[scenario] = engine_baseline.get(scenario, {})
            else:
                engine_fields = engine_baseline.get(scenario, {})
                for field, val in engine_fields.items():
                    if field not in scenarios[scenario]:
                        scenarios[scenario][field] = val
        for c in active_custom:
            scenarios.setdefault(c, {})

    # ── Phase 3: Guarantee all scenario keys exist ────────────────────────────
    for s in active_standard_final:
        scenarios.setdefault(s, {})
    for c in active_custom:
        scenarios.setdefault(c, {})

    # ── Phase 4: User-provided data always wins in happy_path ─────────────────
    if user_test_data:
        for field, val in user_test_data.items():
            if isinstance(val, (str, int, float)):
                scenarios["happy_path"][field] = str(val)

    # ── Phase 5: Persist to DB ────────────────────────────────────────────────
    for name, data in scenarios.items():
        db.save_test_data(session_id, page_name, name, data)

    db.update_page_status(session_id, page_name, "DATA_READY")

    total_values = sum(len(v) for v in scenarios.values())
    source = "LLM" if llm_succeeded else "ScenarioEngine"
    emit(session_id, "data_ready", {
        "agent": "TestDataAgent", "page": page_name,
        "msg": (
            f"✓ TestDataAgent [{source}]: {len(scenarios)} scenarios "
            f"({total_values} field values) saved to DB"
            + (f" [e2e_only]" if e2e_only else "")
        ),
        "scenario_count": len(scenarios),
        "source": source,
        "e2e_only": e2e_only,
        "scenarios": {k: len(v) for k, v in scenarios.items()},
    })
    terminal_log(session_id, "TestDataAgent",
                 f"  Scenarios [{source}]: {list(scenarios.keys())}",
                 level="DEBUG", page=page_name)
    return scenarios
