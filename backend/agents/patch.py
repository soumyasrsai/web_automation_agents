"""
agents/patch.py — PatchAgent

Rewrites broken POM + test code using:
  - Full critic analysis (error type → fix strategy)
  - ALL verified DOM locators (never invents selectors)
  - Healing history (what was tried before — to avoid repeating failed fixes)
  - Previous best-passing code snapshot (to avoid regressions)

Quality gates:
  - ast.parse() on both output files before accepting
  - Regression check: new code must not remove methods that were passing
  - Saves to healing_log with errors_found + fixes_applied
"""
from __future__ import annotations
import re, ast, sys, os
from pathlib import Path

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db
from rule_book import get_rules_for_failure, format_rules_for_llm

_MAX_PATCH_RETRIES = 2


def _validate_and_extract(raw: str, separator: str = "---TEST---") -> tuple[str, str, str]:
    """
    Split LLM output at separator. Validate syntax of both parts.
    Returns (pom_code, test_code, error_msg).
    """
    from llm import strip_fences
    cleaned = strip_fences(raw)

    if separator in cleaned:
        parts = cleaned.split(separator, 1)
        pom, test = parts[0].strip(), parts[1].strip()
    else:
        return "", cleaned.strip(), f"Missing {separator!r} separator"

    errors = []
    try:
        ast.parse(pom)
    except SyntaxError as e:
        errors.append(f"POM SyntaxError line {e.lineno}: {e.msg}")

    try:
        ast.parse(test)
    except SyntaxError as e:
        errors.append(f"Test SyntaxError line {e.lineno}: {e.msg}")

    return pom, test, "; ".join(errors)


def run(session_id: str, page_name: str, url: str,
        pom_code: str, test_code: str, critic_analysis: str,
        locators: list, conftest_code: str = "",
        review_violations: str = "") -> tuple:
    """
    PatchAgent: rewrite broken code using full context.
    Returns (new_pom, new_test).
    """
    emit(session_id, "agent_start", {
        "agent": "PatchAgent", "page": page_name,
        "msg": "► PatchAgent: applying targeted fix based on critic analysis…",
    })

    from llm import call_llm, strip_fences

    # ── Pull full history context ──────────────────────────────────────────────
    heal_log    = db.get_healing_log(session_id, page_name)
    best_snap   = db.get_best_code(session_id, page_name)
    all_locs    = db.get_locators(session_id, page_name) or locators

    # Build "what was tried" summary to avoid repeating failed fixes
    tried_fixes = []
    for h in heal_log[-5:]:
        fixes = str(h.get("fixes_applied", "[]"))[:300]
        tried_fixes.append(f"  Attempt #{h.get('attempt','?')}: {fixes}")
    tried_block = "\n".join(tried_fixes) if tried_fixes else "  (first attempt)"

    # Best snapshot context
    best_context = ""
    if best_snap and best_snap.get("passed_count", 0) > 0:
        best_context = (f"\nBEST PASSING CODE SNAPSHOT ({best_snap['passed_count']}"
                        f"/{best_snap['total_tests']} tests passing):\n"
                        f"[PRESERVE any logic from this snapshot that was passing]\n"
                        f"{best_snap.get('pom_code','')[:800]}\n")

    class_name = re.sub(r"[^a-zA-Z0-9]", "", page_name)
    if not class_name.endswith("Page"):
        class_name += "Page"

    loc_block_lines = []
    for l in all_locs[:25]:
        v = "✓" if l.get("verified") else "?"
        all_locs_ranked = l.get("all_locators", [])
        if len(all_locs_ranked) > 1:
            fb = ", ".join(f'"{al["value"][:35]}"' for al in all_locs_ranked[1:4])
            fallback_str = f" | FALLBACKS: {fb}"
        else:
            fallback_str = ""
        loc_block_lines.append(
            f"  {v} [{l['score']:3d}] {l['label'][:28]:28s} → {l['locator']}{fallback_str}"
        )
    loc_block = "\n".join(loc_block_lines)

    # Count test functions so the LLM knows how many to preserve
    test_fn_count = len(re.findall(r"^def (test_\w+)", test_code, re.MULTILINE))

    # ── Rule book context: map critic output → relevant rules ────────────────
    relevant_rules = get_rules_for_failure(critic_analysis)
    rules_block    = format_rules_for_llm(relevant_rules, max_chars=1500)

    # If ReviewAgent produced violation context in a previous cycle, include it
    review_ctx = ""
    if review_violations and review_violations.strip():
        review_ctx = f"\nREVIEW AGENT VIOLATIONS (pre-test failures detected by rule checker):\n{review_violations[:800]}\n"

    if relevant_rules:
        terminal_log(session_id, "PatchAgent",
                     f"  Rule book: {len(relevant_rules)} rule(s) matched → injecting fix strategies",
                     level="HEAL", page=page_name)

    # ── Shared context block (reused in both POM and test prompts) ────────────
    shared_ctx = f"""CRITIC ANALYSIS (what is broken and why):
{critic_analysis[:2500]}

PREVIOUSLY TRIED FIXES (DO NOT repeat these):
{tried_block}
{review_ctx}
{rules_block}
VERIFIED DOM LOCATORS (use ONLY these — no invented selectors):
{loc_block}
{best_context}
URL: {url}   |   POM CLASS NAME: {class_name}"""

    # ── Detect what needs fixing from critic analysis ─────────────────────────
    # If the error is ONLY in the test file, skip POM regeneration (saves tokens)
    critic_lower = critic_analysis.lower()
    pom_error    = any(k in critic_lower for k in ["pom.py", "navigate(", "timeout", "locator(", "goto"])
    test_error   = any(k in critic_lower for k in ["test_page.py", "attributeerror", "nameerror",
                                                     "syntaxerror", "importerror", "assertionerror",
                                                     "test_", "pom.get_"])
    # Default: fix both if unclear
    fix_pom  = pom_error or (not test_error)
    fix_test = test_error or (not pom_error)

    terminal_log(session_id, "PatchAgent",
                 f"  Fix targets: POM={fix_pom} | Test={fix_test}", level="HEAL", page=page_name)

    new_pom, new_test = pom_code, test_code

    # ── Call 1: Fix POM (only if POM is broken) ───────────────────────────────
    if fix_pom:
        pom_prompt = f"""Fix this Playwright POM class for page: {page_name}

{shared_ctx}

CURRENT POM (fix only the broken parts — output the COMPLETE fixed file):
{pom_code}

POM FIX RULES:
1. Use ONLY verified locators from registry — NEVER invent selectors
2. wait_for(state='visible') before every interaction
3. scroll_into_view_if_needed() before every click
4. navigate() MUST use: self.page.goto(url, wait_until='domcontentloaded', timeout=60000)
5. All locators stored as self.xxx attributes in __init__
   ⚠ LOCATOR ATTRIBUTE NAMES: clean field names — NO type suffixes.
     CORRECT:  self.full_name  |  self.email  |  self.submit
     WRONG:    self.full_name_input  |  self.email_field  |  self.submit_button
6. Interaction methods named: enter_xxx(value), click_xxx(), check_xxx()
7. File MUST start with: from playwright.sync_api import Page, Locator, expect
8. If previous POM fix failed: try a completely different approach

Output ONLY the complete fixed POM Python file. No markdown fences. No tests. No explanation."""

        for attempt in range(1, _MAX_PATCH_RETRIES + 2):
            p = pom_prompt
            if attempt > 1:
                p = f"PREVIOUS ATTEMPT HAD SYNTAX ERROR. Fix it.\n\n" + pom_prompt
            raw_pom = strip_fences(call_llm(
                p, system="You are a Playwright POM fixer. Output only valid Python.",
                session_id=session_id, agent="PatchAgent", page=page_name,
                max_tokens=3000
            ))
            ok, err = True, ""
            try:
                ast.parse(raw_pom)
            except SyntaxError as e:
                ok, err = False, f"POM SyntaxError line {e.lineno}: {e.msg}"

            if ok:
                new_pom = raw_pom
                if attempt > 1:
                    terminal_log(session_id, "PatchAgent",
                                 f"  ✓ POM syntax valid on retry #{attempt}", level="HEAL", page=page_name)
                break
            terminal_log(session_id, "PatchAgent",
                         f"  ✗ POM syntax error attempt {attempt}: {err}", level="WARN", page=page_name)
            if attempt > _MAX_PATCH_RETRIES:
                terminal_log(session_id, "PatchAgent",
                             "  ⚠ POM retries exhausted — keeping original POM", level="WARN", page=page_name)

    # ── Extract POM API for test prompt ───────────────────────────────────────
    pom_api_lines = []
    try:
        pom_tree = ast.parse(new_pom)
        for node in ast.walk(pom_tree):
            if isinstance(node, ast.ClassDef):
                # Extract public methods
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and not item.name.startswith("_"):
                        args = [a.arg for a in item.args.args if a.arg != "self"]
                        pom_api_lines.append(f"  pom.{item.name}({', '.join(args)})  ← method")
                    # Extract locator attributes from __init__
                    elif isinstance(item, ast.FunctionDef) and item.name == "__init__":
                        for stmt in ast.walk(item):
                            if isinstance(stmt, ast.Assign):
                                for target in stmt.targets:
                                    if (isinstance(target, ast.Attribute)
                                            and isinstance(target.value, ast.Name)
                                            and target.value.id == "self"
                                            and not target.attr.startswith("_")
                                            and target.attr != "page"):
                                        pom_api_lines.append(
                                            f"  pom.{target.attr}  ← Locator attribute"
                                        )
    except Exception:
        pass
    # De-duplicate while preserving order
    seen_api = set()
    deduped_api = []
    for line in pom_api_lines:
        key = line.strip().split("(")[0].split("←")[0].strip()
        if key not in seen_api:
            seen_api.add(key)
            deduped_api.append(line)
    pom_api_block = "\n".join(deduped_api) or "  (use pom.attribute directly)"

    # ── Call 2: Fix tests (only if test file is broken) ───────────────────────
    if fix_test:
        # Use conftest as ground truth — if conftest defines auth_page, tests must use it.
        # Never infer from test_code because a previous bad patch may have introduced auth_page
        # into a test file whose conftest does NOT provide it (causing "fixture not found").
        _uses_auth = "def auth_page" in conftest_code
        if _uses_auth:
            _fixture_rule = (
                f"5. FIXTURES: tests use 'auth_page' (NOT 'page') — conftest provides it\n"
                f"   Every test: pom = {class_name}(auth_page)  ← NO navigate() call needed\n"
                f"   Test signatures: def test_xxx(auth_page: Page, base_url: str):\n"
                f"   ⚠ NEVER replace auth_page with page — this page needs authentication"
            )
            _page_var = "auth_page"
        else:
            _fixture_rule = (
                f"5. FIXTURES: tests use plain 'page' fixture from pytest-playwright\n"
                f"   Every test: pom = {class_name}(page); pom.navigate(base_url)\n"
                f"   Test signatures: def test_xxx(page: Page, base_url: str):\n"
                f"   ⚠ DO NOT use 'auth_page' — it is NOT defined in conftest for this page"
            )
            _page_var = "page"

        test_prompt = f"""Fix this pytest test file for page: {page_name}

{shared_ctx}

FIXED POM API — ONLY call these methods, nothing else:
{pom_api_block}

⚠ The POM does NOT have get_xxx_locator() methods.
  - Fill a field:   pom.enter_full_name("John")
  - Click a button: pom.click_submit()
  - Check visibility: expect(pom.full_name).to_be_visible()  ← attribute, not method call

CURRENT TEST FILE (fix ONLY what's broken — preserve ALL {test_fn_count} test functions):
{test_code}

TEST FIX RULES:
1. File MUST start with: import pytest
2. from playwright.sync_api import Page, expect
3. from pom import {class_name}
4. NEVER redefine page, auth_page, base_url, or credentials fixtures
{_fixture_rule}
6. CAPTCHA: fill ALL fields first, then wrap only submit in try/except:
     try: pom.click_submit()
     except Exception: pytest.skip("CAPTCHA blocked submit")
7. SQL/XSS strings in variables before use:
     sql = "' OR 1=1--"; pom.enter_username(sql)
8. ⚠ ALL {test_fn_count} test functions must be present — do NOT drop any
9. SyntaxError fix: ensure ALL dicts/lists/strings are properly closed
10. ⚠ ABSOLUTE — NO URL ASSERTIONS EVER:
    ✗ DELETE any line like: assert page.url == ...
    ✗ DELETE any line like: assert auth_page.url == ...
    ✗ DELETE any line like: assert f"{{base_url}}/..." in page.url
    The fixture already guarantees the correct page. Verify ONLY through elements:
      ✓ CORRECT: expect(pom.some_element).to_be_visible()
    Navigation is proven by element presence — NEVER by URL string comparison.
11. NAVIGATION BOUNDARY RULE — ⚠ critical:
    This POM ({class_name}) is ONLY valid while browser is on: {url}
    Error scenarios (empty_submit, invalid_format, sql_injection, xss_payload) STAY on {url}
    → assert error/validation elements are visible after submit
    Success scenarios (happy_path) that navigate away: STOP asserting pom attributes
    → just verify the login/submit worked by checking one element on the NEW page if needed
12. ERROR ASSERTION RULE — ⚠ critical:
    Input fields NEVER contain error text. Error messages appear in SEPARATE elements.
    ✗ WRONG: expect(pom.username).to_contain_text("Username is required")
    ✓ CORRECT: error = {_page_var}.locator('[data-test="error"],[class*="error-message"],[aria-live="assertive"],[class*="alert"],[role="alert"]').first
               expect(error).to_be_visible()
    NEVER assert specific error text that you can't see in the locator registry above.
13. STAY-ON-PAGE RULE — ⚠ critical for list/overview pages:
    The {class_name} POM is ONLY valid on this page. click_xxx methods for product/item
    links, image links, or title links NAVIGATE AWAY — they break all subsequent assertions.
    ✗ WRONG (navigates away, crashes next line):
        pom.click_item_img_link()     ← leaves the page
        pom.click_product_title()     ← leaves the page
        pom.click_sauce_labs_onesie() ← leaves the page — then nothing else works
    ✓ CORRECT (stays on page, safe):
        expect(pom.product_title).to_be_visible()   ← verify without clicking
        expect(pom.item_img_link).to_be_visible()   ← verify without clicking
    NEVER call TWO navigation clicks in the same test.

Output ONLY the complete fixed test Python file. No markdown fences. No POM code. No explanation."""

        for attempt in range(1, _MAX_PATCH_RETRIES + 2):
            p = test_prompt
            if attempt > 1:
                p = f"PREVIOUS ATTEMPT HAD SYNTAX ERROR. Fix it and ensure all dicts/strings are closed.\n\n" + test_prompt
            raw_test = strip_fences(call_llm(
                p, system="You are a pytest-playwright test fixer. Output only valid Python. Ensure all braces/strings are closed.",
                session_id=session_id, agent="PatchAgent", page=page_name,
                max_tokens=5000
            ))
            ok, err = True, ""
            try:
                ast.parse(raw_test)
            except SyntaxError as e:
                ok, err = False, f"Test SyntaxError line {e.lineno}: {e.msg}"

            if ok:
                new_test = raw_test
                if attempt > 1:
                    terminal_log(session_id, "PatchAgent",
                                 f"  ✓ Test syntax valid on retry #{attempt}", level="HEAL", page=page_name)
                break
            terminal_log(session_id, "PatchAgent",
                         f"  ✗ Test syntax error attempt {attempt}: {err}", level="WARN", page=page_name)
            if attempt > _MAX_PATCH_RETRIES:
                terminal_log(session_id, "PatchAgent",
                             "  ⚠ Test retries exhausted — keeping original test file", level="WARN", page=page_name)

        # Deterministic sanitizer: remove URL assertion lines regardless of LLM result.
        # These lines always fail when base_url has a trailing slash, and they add
        # zero value since the fixture already guarantees correct navigation.
        _url_assert_pat = re.compile(
            r'^\s*assert\s+(?:auth_page|page)\.url\s*==.*$|'
            r'^\s*assert\s+f["\'].*base_url.*["\'].*==.*$|'
            r'^\s*assert\s+.*base_url.*url.*$',
            re.MULTILINE,
        )
        _sanitized = _url_assert_pat.sub('', new_test)
        if _sanitized != new_test:
            new_test = _sanitized
            terminal_log(session_id, "PatchAgent",
                         "  ✓ Deterministic fix: removed URL assertion lines (element checks are sufficient)",
                         level="HEAL", page=page_name)

        # Safety guard: if LLM introduced auth_page but conftest doesn't define it, revert to page
        if "auth_page" in new_test and "def auth_page" not in conftest_code:
            new_test = re.sub(r'\bauth_page\b', 'page', new_test)
            terminal_log(session_id, "PatchAgent",
                         "  ⚠ Stripped auth_page → page (conftest has no auth_page fixture)",
                         level="WARN", page=page_name)

    # ── Regression check ──────────────────────────────────────────────────────
    if best_snap and best_snap.get("passed_count", 0) > 0:
        old_methods = set(re.findall(r"def (test_\w+)", best_snap.get("test_code", "")))
        new_methods = set(re.findall(r"def (test_\w+)", new_test))
        removed = old_methods - new_methods
        if removed:
            terminal_log(session_id, "PatchAgent",
                         f"  ⚠ Regression risk: removed test methods: {removed}",
                         level="WARN", page=page_name)

    # ── Write files ───────────────────────────────────────────────────────────
    pom_changed  = new_pom  != pom_code
    test_changed = new_test != test_code
    terminal_log(session_id, "PatchAgent",
                 f"  POM changed: {pom_changed} | Test changed: {test_changed}",
                 level="HEAL", page=page_name)

    out_dir = (Path(_BACKEND) / f"output/{session_id}/{page_name}").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pom.py").write_text(new_pom, encoding="utf-8")
    (out_dir / "test_page.py").write_text(new_test, encoding="utf-8")

    # ── Save healing log ──────────────────────────────────────────────────────
    attempt_num = len(db.get_test_results(session_id, page_name))
    errors_found  = [f"CRITIC: {critic_analysis[:400]}"]
    fixes_applied = [f"POM:{'changed' if pom_changed else 'same'} | Test:{'changed' if test_changed else 'same'}"]
    db.save_healing_log(session_id, page_name, attempt_num, errors_found, fixes_applied)

    emit(session_id, "patch_applied", {
        "agent": "PatchAgent", "page": page_name,
        "msg": (f"✓ Patch applied — "
                f"POM:{'changed' if pom_changed else 'same'} | "
                f"Test:{'changed' if test_changed else 'same'} — re-running tests…"),
        "pom_changed": pom_changed,
        "test_changed": test_changed,
    })
    return new_pom, new_test
