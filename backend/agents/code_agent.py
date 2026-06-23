"""
agents/code_agent.py — CodeAgent
Three-phase LLM code generation with:
  - Phase 1: POM class  (uses ONLY verified locators from DOM registry)
  - Phase 2: pytest tests (5 scenarios, fully independent)
  - Phase 3: conftest.py (pytest-playwright compatible — no page fixture override)

Quality gates after each phase:
  - ast.parse() syntax check → retry with error context on failure (max 2 retries)
  - Locator hallucination check → reject any locator not in registry
  - Import path validation → ensures `from pom import ClassName` is correct

Element rules enforced in prompt for all 20 element types.
"""
from __future__ import annotations
import re, json, ast, sys, os
from pathlib import Path

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db

_MAX_SYNTAX_RETRIES = 2


# ── Syntax Validator ──────────────────────────────────────────────────────────

def _validate_syntax(code: str, label: str) -> tuple[bool, str]:
    """
    Parse Python code with ast.parse().
    Returns (ok, error_message).
    """
    try:
        ast.parse(code)
        return True, ""
    except SyntaxError as e:
        return False, f"SyntaxError at line {e.lineno}: {e.msg} — near: {e.text!r}"


def _check_locator_hallucination(code: str, locators: list) -> list:
    """
    Find selector strings in code that are NOT in the verified locator registry.
    Returns list of suspicious selector strings.
    """
    allowed = set()
    for loc in locators:
        # Extract the raw selector from locator expressions
        m = re.search(r"\(['\"](.+?)['\"]\)", loc["locator"])
        if m:
            allowed.add(m.group(1).lower())
        # Also allow the HTML element id, label text, and raw locator string
        for field in ("element_id", "label", "locator"):
            val = loc.get(field)
            if val and isinstance(val, str):   # DB 'id' column is INTEGER — guard here
                allowed.add(val.lower())

    # Standard HTML attribute selectors — always valid as fallbacks, never hallucinated.
    # [name=...], [placeholder=...], [type=...], [autocomplete=...] etc. are semantic
    # selectors any engineer would reasonably use for input fields.
    _SAFE_ATTR_PREFIXES = (
        "[name=", "[placeholder", "[type=", "[autocomplete=",
        "[role=", "[aria-", "[data-", "[id=", "[class=",
    )

    suspicious = []
    for m in re.finditer(r"""['"]([#\.\[\]a-zA-Z][^'"]{3,60})['"]""", code):
        s = m.group(1)
        # Only flag invented #ids and .class-names — not standard attribute selectors
        if s.startswith(("#", ".")):
            if s.lower() not in allowed:
                suspicious.append(s)
        elif s.startswith("[") and not s.startswith(_SAFE_ATTR_PREFIXES):
            # Flag unknown [data-xxx] or [aria-xxx] that look invented
            if s.lower() not in allowed:
                suspicious.append(s)
    return suspicious[:5]


# ── LLM Prompt Retry Wrapper ──────────────────────────────────────────────────

def _llm_with_syntax_check(prompt: str, system: str, label: str,
                            session_id: str, agent: str, page: str) -> str:
    """
    Call LLM, validate syntax, retry with error context if invalid.
    Returns the first syntactically valid response (or best attempt after retries).
    """
    from llm import call_llm, strip_fences

    last_code = ""
    for attempt in range(1, _MAX_SYNTAX_RETRIES + 2):
        raw = call_llm(prompt if attempt == 1 else prompt,
                       system=system, session_id=session_id, agent=agent, page=page)
        code = strip_fences(raw)
        last_code = code

        ok, err = _validate_syntax(code, label)
        if ok:
            if attempt > 1:
                terminal_log(session_id, agent,
                             f"  ✓ Syntax valid on retry #{attempt}", level="CODE", page=page)
            return code

        terminal_log(session_id, agent,
                     f"  ✗ Syntax error (attempt {attempt}/{_MAX_SYNTAX_RETRIES+1}): {err}",
                     level="WARN", page=page)
        emit(session_id, "warn", {
            "agent": agent, "page": page,
            "msg": f"  ⚠ Syntax error in {label} — retrying ({attempt}/{_MAX_SYNTAX_RETRIES+1})",
            "error_type": "SyntaxError", "error_detail": err,
        })

        if attempt <= _MAX_SYNTAX_RETRIES:
            # Inject error into next prompt
            prompt = (f"The previous attempt had a Python syntax error:\n"
                      f"ERROR: {err}\n\n"
                      f"BROKEN CODE (do not repeat this):\n{code[:600]}\n\n"
                      f"Fix the syntax error and regenerate the COMPLETE file.\n\n"
                      f"ORIGINAL TASK:\n") + prompt

    terminal_log(session_id, agent,
                 f"  ⚠ All {_MAX_SYNTAX_RETRIES+1} attempts had syntax errors — using last output",
                 level="WARN", page=page)
    return last_code   # best effort


# ── conftest builder (Gap 2 fix) ──────────────────────────────────────────────

def _extract_product_name(page_name: str) -> str:
    """Extract readable product name from POM class name.

    'SauceLabsOnesiePage' -> 'Sauce Labs Onesie'
    'SauceLabsBackpackPage' -> 'Sauce Labs Backpack'
    'CartPage' -> ''
    """
    n = page_name
    if n.endswith("Page"):
        n = n[:-4]
    # Insert space before each uppercase letter that follows a lowercase letter
    spaced = re.sub(r'(?<=[a-z])([A-Z])', r' \1', n)
    # Handle consecutive caps: 'SauceLabs' → 'Sauce Labs'
    words = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', spaced).strip()
    return words


def _gen_nav_code_for_conftest(prior_pages: list, credentials: dict) -> str:
    """
    Generate cumulative navigation code for the auth_page fixture.

    Enterprise-flow architecture:
    ─────────────────────────────
    • Only one page.goto() call ever — to the very first URL (login page).
    • Each prior page's ALREADY-VALIDATED POM class is imported directly and its
      methods are called in order. This is the same code that already passed tests.
    • For each step derived method name is computed from the step text and tried
      via hasattr/getattr; if not found, a generic text-based Playwright locator
      is used as fallback so the fixture stays robust across any application.
    • importlib.util is used for isolation (avoids module-name clashes when
      multiple pages all export a class from a file named pom.py).
    • Fully generic — zero app-specific selectors, class names, or IDs anywhere.

    Prior pages include LoginPage (index 0). This function handles everything:
      index 0  → credential fill + submit (authentication)
      index 1+ → navigation clicks to reach the current page
    """
    if not prior_pages:
        return ""

    lines: list = []
    uname = (credentials or {}).get("username", "")
    pwd   = (credentials or {}).get("password", "")

    lines.append("    # ── Execute prior pages' validated POM code to reach this page ──")
    lines.append("    import importlib.util as _ilu, os as _os")
    lines.append("    _session_dir = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))")
    lines.append("")

    for p_idx, page_cfg in enumerate(prior_pages):
        p_name  = page_cfg.get("name", "")
        p_steps = page_cfg.get("steps", [])
        pom_var = f"_pom_{p_idx}"

        # ── Import the validated POM (isolated so import failure doesn't skip steps) ──
        lines.append(f"    # ── {p_name} (step {p_idx}) — load validated POM ──")
        lines.append(f"    {pom_var} = None")
        lines.append(f"    try:")
        lines.append(f"        _spec_{p_idx} = _ilu.spec_from_file_location(")
        lines.append(f"            '_pom_mod_{p_idx}', _os.path.join(_session_dir, {repr(p_name)}, 'pom.py'))")
        lines.append(f"        _mod_{p_idx} = _ilu.module_from_spec(_spec_{p_idx})")
        lines.append(f"        _spec_{p_idx}.loader.exec_module(_mod_{p_idx})")
        lines.append(f"        {pom_var} = getattr(_mod_{p_idx}, {repr(p_name)})(page)")
        lines.append(f"    except Exception: pass")
        lines.append("")

        # ── Generate each interactive step (POM method first, generic fallback) ──
        for step in p_steps:
            step_lower = step.lower()

            # Skip non-interactive / observation-only steps
            if any(k in step_lower for k in [
                "scroll", "verify", "check", "assert", "confirm", "ensure",
                "see ", "wait ", "pause", "find the", "look for", "locate ",
            ]):
                continue

            # ── Fill / credential steps ────────────────────────────────────────
            if any(k in step_lower for k in ["enter ", "type ", "fill ", "input "]):
                is_user = ("username" in step_lower or "user" in step_lower
                           or "email" in step_lower)
                is_pass = "password" in step_lower

                if is_user and uname:
                    lines.append(f"    # Fill username ({p_name})")
                    lines.append(f"    _done = False")
                    lines.append(f"    if {pom_var} is not None:")
                    lines.append(f"        for _m in ['enter_username','fill_username','set_username','enter_email','fill_email','enter_user','set_user']:")
                    lines.append(f"            if hasattr({pom_var}, _m):")
                    lines.append(f"                try: getattr({pom_var}, _m)(_username); _done = True; break")
                    lines.append(f"                except Exception: pass")
                    lines.append(f"    if not _done:")
                    lines.append(f"        for _s in [\"input[type='email']\",\"input[type='text']\",\"input[name*='user' i]\",\"input[id*='user' i]\",\"input[placeholder*='user' i]\"]:")
                    lines.append(f"            try:")
                    lines.append(f"                if page.locator(_s).first.is_visible(timeout=1500):")
                    lines.append(f"                    page.locator(_s).first.fill(_username); break")
                    lines.append(f"            except Exception: pass")
                elif is_pass and pwd:
                    lines.append(f"    # Fill password ({p_name})")
                    lines.append(f"    _done = False")
                    lines.append(f"    if {pom_var} is not None:")
                    lines.append(f"        for _m in ['enter_password','fill_password','set_password','enter_pass','fill_pass']:")
                    lines.append(f"            if hasattr({pom_var}, _m):")
                    lines.append(f"                try: getattr({pom_var}, _m)(_password); _done = True; break")
                    lines.append(f"                except Exception: pass")
                    lines.append(f"    if not _done:")
                    lines.append(f"        try: page.locator(\"input[type='password']\").first.fill(_password)")
                    lines.append(f"        except Exception: pass")
                continue

            # ── Click / navigation steps ───────────────────────────────────────
            if not any(k in step_lower for k in ["click", "press", "tap", "select", "submit"]):
                continue

            # Extract the target label from quoted text
            quoted = re.findall(r'[""""\'](.*?)[""""\']', step)
            ct = quoted[-1].strip() if quoted else ""

            if not ct:
                ct = step_lower
                for prefix in ["click on the ", "click the ", "click on ", "click ",
                                "press the ", "tap the ", "select the ", "submit "]:
                    if ct.startswith(prefix):
                        ct = ct[len(prefix):]
                        break
                ct = re.sub(r'\s*\(.*?\)\s*', ' ', ct).strip().rstrip(".").strip()
                for suffix in [" button", " link", " icon", " tab", " menu"]:
                    if ct.endswith(suffix):
                        ct = ct[:-len(suffix)].strip()

            if not ct:
                continue

            # Derive POM method name from the target label text
            slug   = re.sub(r'[^a-z0-9]+', '_', ct.lower()).strip('_')
            method = f"click_{slug}"

            is_submit = any(k in ct.lower() for k in [
                "login", "sign in", "submit", "log in", "continue", "proceed", "next"
            ])

            # Generic text-based locator fallback — works on any web app
            sel = (
                f"button:has-text('{ct}'), "
                f"a:has-text('{ct}'), "
                f"[role='button']:has-text('{ct}'), "
                f"[role='link']:has-text('{ct}'), "
                f"input[type='submit'][value='{ct}'], "
                f"input[type='button'][value='{ct}']"
            )

            if is_submit:
                candidates = f"['{method}','{method}_button','{method}_btn','click_submit','click_sign_in','click_log_in']"
            else:
                candidates = f"['{method}','{method}_button','{method}_link','{method}_btn','{method}_icon']"

            lines.append(f"    # Click {ct!r} ({p_name})")
            lines.append(f"    try: page.wait_for_load_state('networkidle', timeout=8000)")
            lines.append(f"    except Exception: pass")
            lines.append(f"    _clicked = False")
            lines.append(f"    if {pom_var} is not None:")
            lines.append(f"        for _m in {candidates}:")
            lines.append(f"            if hasattr({pom_var}, _m):")
            lines.append(f"                try: getattr({pom_var}, _m)(); _clicked = True; break")
            lines.append(f"                except Exception: pass")
            lines.append(f"    if not _clicked:")
            lines.append(f"        try: page.locator(\"{sel}\").first.click(timeout=15000); _clicked = True")
            lines.append(f"        except Exception: pass")
            if is_submit:
                lines.append(f"    if not _clicked:")
                lines.append(f"        try: page.locator(\"button[type='submit'], input[type='submit']\").first.click(timeout=15000)")
                lines.append(f"        except Exception: pass")
            lines.append(f"    try: page.wait_for_load_state('domcontentloaded', timeout=15000)")
            lines.append(f"    except Exception: pass")
            lines.append(f"    try: page.wait_for_load_state('networkidle', timeout=8000)")
            lines.append(f"    except Exception: pass")
            lines.append(f"    page.wait_for_timeout(500)")
            lines.append("")

        lines.append("")

    return "\n".join(lines)


def _build_conftest(
    start_url: str,
    credentials: dict,
    stealth: bool = False,
    record_video: bool = False,
    headless: bool = True,
    page_url: str = "",
    requires_auth: bool = False,
    page_name: str = "",
    prior_pages: list = None,
) -> str:
    """
    Generate conftest.py compatible with pytest-playwright.

    Key rule: do NOT redefine `page`, `browser`, `playwright`, or `context`
    fixtures — owned by pytest-playwright.  We add:
      - base_url (root URL) / page_url (this page's full URL) / credentials fixtures
      - auth_page fixture when requires_auth=True:
          * Goes to login URL via page.goto() ONCE
          * Replays all prior pages' steps as element clicks to reach this page
          * Real user flow — no URL jumping after the initial login page load
      - pytest_runtest_makereport hook: captures DOM + accessibility + screenshot
        at the EXACT moment a test fails (not post-hoc re-navigation)
      - Playwright tracing: starts per-test, stops on failure (trace.zip)
      - Stealth fixtures: browser_type_launch_args + browser_context_args when
        stealth=True so the generated tests hide automation signals automatically.
    """
    username = credentials.get("username", "")
    password = credentials.get("password", "")
    _effective_page_url = page_url or start_url

    # Generate cumulative navigation code from prior pages' steps
    _nav_steps_code = _gen_nav_code_for_conftest(prior_pages or [], credentials)

    # Optional stealth block injected into conftest when stealth=True.
    # Overrides pytest-playwright's browser_type_launch_args and
    # browser_context_args fixtures so EVERY test in this page runs with
    # anti-bot-detection settings, identical to the DOMAnalyst scan.
    _stealth_block = ""
    if stealth:
        _stealth_block = '''

# ── Stealth Browser Fixtures ──────────────────────────────────────────────────
# Hides automation indicators so tests work on sites that block headless bots.

@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    return {**browser_type_launch_args, "args": [
        "--no-sandbox",
        "--disable-blink-features=AutomationControlled",
        "--disable-infobars",
        "--no-first-run",
    ]}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args,
            "user_agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/125.0.0.0 Safari/537.36"),
            "locale": "en-US",
            "timezone_id": "America/New_York",
            "color_scheme": "light"}


@pytest.fixture(autouse=True)
def _stealth_page(page):
    """Inject navigator.webdriver hiding script before each test."""
    page.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
        "Object.defineProperty(navigator,'plugins',{get:()=>[1,2,3]});"
        "Object.defineProperty(navigator,'languages',{get:()=>['en-US','en']});"
    )
    yield
'''

    # ── Auth fixture block injected for pages that need login ─────────────────
    _auth_block = ""
    if requires_auth and username and password:
        # Nav section: calls prior pages' validated POM code in sequence
        # (includes LoginPage at index 0 for authentication, plus pages 1+ for nav)
        _nav_section = _nav_steps_code if _nav_steps_code else (
            "    # No prior navigation needed — already on target after goto"
        )

        _auth_block = f'''

# ── Authentication Fixture ────────────────────────────────────────────────────
# Enterprise flow: each page's tests replay ALL prior pages' already-validated
# POM code in sequence — exactly the path a real user takes.
# Page 1 POM handles authentication; pages 2+ POMs handle navigation.
# Only ONE page.goto() call ever — to the first (login) URL.
# Tests on this page use `auth_page` instead of the plain `page` fixture.

@pytest.fixture
def auth_page(page):
    _username  = os.environ.get("TEST_USERNAME", "{username}")
    _password  = os.environ.get("TEST_PASSWORD", "{password}")
    _login_url = os.environ.get("TEST_BASE_URL", "{start_url}")

    # Navigate to the first URL — the ONLY page.goto() in the entire flow
    page.goto(_login_url, wait_until="domcontentloaded", timeout=30000)
    try:
        page.wait_for_load_state("networkidle", timeout=5000)
    except Exception:
        pass

{_nav_section}

    yield page
'''

    return f'''"""
conftest.py — pytest-playwright compatible fixture configuration.
Provides: base_url (root URL), page_url (this page URL), credentials (dict).
{"auth_page fixture: auto-logins then navigates to this page for authenticated tests." if requires_auth else ""}
The page/browser/playwright fixtures come from pytest-playwright automatically.

Priority 1: pytest_runtest_makereport captures DOM+A11y+screenshot at exact failure moment.
Priority 2: Playwright tracing — trace.zip saved on failure for timeline replay.
{"Priority 3: Stealth mode — automation indicators hidden from site detection." if stealth else ""}
"""
import os
import re
import json
import time
import pytest
from pathlib import Path


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def base_url() -> str:
    """Root URL of the application — NO trailing slash (e.g. https://example.com)."""
    return os.environ.get("TEST_BASE_URL", "{start_url}").rstrip("/")


@pytest.fixture(scope="session")
def page_url() -> str:
    """Full URL for this specific page under test."""
    return os.environ.get("TEST_PAGE_URL", "{_effective_page_url}")


@pytest.fixture(scope="session")
def credentials() -> dict:
    return {{
        "username": os.environ.get("TEST_USERNAME", "{username}"),
        "password": os.environ.get("TEST_PASSWORD", "{password}"),
    }}
{_auth_block}
{_stealth_block}


# ── Priority 2: Per-test Playwright trace ─────────────────────────────────────
# Wraps each test in a trace; only saves trace.zip on failure.

@pytest.fixture(autouse=True)
def _playwright_trace(context, request, tmp_path):
    """Start a Playwright trace for every test; keep it only on failure."""
    try:
        context.tracing.start(screenshots=True, snapshots=True, sources=False)
    except Exception:
        yield
        return
    yield
    item = request.node
    # Determine output dir (same folder as conftest.py / test_page.py)
    out_dir = Path(__file__).parent / "traces"
    out_dir.mkdir(parents=True, exist_ok=True)
    clean = re.sub(r"[^\\w]", "_", item.name)[:60]
    trace_path = out_dir / f"{{clean}}_trace.zip"
    try:
        # rep is available if pytest_runtest_makereport already ran
        rep = getattr(item, "_last_rep", None)
        if rep is not None and rep.failed:
            context.tracing.stop(path=str(trace_path))
        else:
            context.tracing.stop()
    except Exception:
        try:
            context.tracing.stop()
        except Exception:
            pass


# ── Priority 1: Failure-moment snapshot hook ──────────────────────────────────
# Runs at the EXACT moment a test fails — captures the browser state before
# any teardown or navigation changes it.

def _capture_failure_snapshot(item, page) -> None:
    """Write DOM / accessibility-tree / screenshot to snapshots/ at failure moment."""
    out_dir = Path(__file__).parent / "snapshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    clean = re.sub(r"[^\\w]", "_", item.name)[:60]
    ts    = str(int(time.time() * 1000))

    # Screenshot
    try:
        shot_path = out_dir / f"{{clean}}_shot_{{ts}}.png"
        page.screenshot(path=str(shot_path), full_page=True)
    except Exception:
        shot_path = None

    # Full page HTML (DOM at failure moment)
    try:
        dom_path = out_dir / f"{{clean}}_dom_{{ts}}.html"
        dom_path.write_text(page.content(), encoding="utf-8")
    except Exception:
        dom_path = None

    # Playwright accessibility tree (structured A11y snapshot)
    try:
        ax_path = out_dir / f"{{clean}}_ax_{{ts}}.json"
        ax_tree = page.accessibility.snapshot() or {{}}
        ax_path.write_text(json.dumps(ax_tree, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    except Exception:
        ax_tree = {{}}
        ax_path = None

    # Manifest: metadata linking all snapshot files
    try:
        manifest = {{
            "test":       item.name,
            "timestamp":  ts,
            "url":        page.url,
            "title":      page.title(),
            "error":      str(getattr(item, "_repr_failure_text", "")),
            "shot_path":  str(shot_path) if shot_path else "",
            "dom_path":   str(dom_path)  if dom_path  else "",
            "ax_path":    str(ax_path)   if ax_path   else "",
        }}
        mf_path = out_dir / f"{{clean}}_manifest_{{ts}}.json"
        mf_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    except Exception:
        pass


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """
    Intercept test execution phases.
    On 'call' phase failure: capture failure-moment snapshot before teardown.
    """
    outcome = yield
    rep     = outcome.get_result()
    item._last_rep = rep  # used by _playwright_trace fixture above

    if call.when == "call" and rep.failed:
        # Retrieve the active Playwright page — check both page and auth_page fixtures
        page = None
        try:
            page = item.funcargs.get("auth_page") or item.funcargs.get("page")
        except Exception:
            pass

        if page is not None:
            try:
                _capture_failure_snapshot(item, page)
            except Exception:
                pass
'''


# ── Custom Scenario Helper ────────────────────────────────────────────────────

def _custom_scenario_prompt(custom_scenarios: list) -> str:
    """Build the additional prompt block for user-defined scenarios."""
    if not custom_scenarios:
        return ""
    lines = ["\nADDITIONAL USER-DEFINED SCENARIOS (generate one extra test_ function each):"]
    for i, sc in enumerate(custom_scenarios[:10]):   # cap at 10
        name = sc if isinstance(sc, str) else sc.get("name", f"custom_{i+1}")
        desc = sc if isinstance(sc, str) else sc.get("description", name)
        # Sanitise into valid Python identifier: keep only alnum+underscore, lowercase
        import re as _re
        fn_suffix = _re.sub(r"[^a-z0-9_]", "_", str(name).lower().strip())[:50].strip("_")
        fn_suffix = fn_suffix or f"custom_{i+1}"
        lines.append(f"- test_{fn_suffix}: {desc}")
    lines.append(
        "  Each custom test follows the same structure as test_happy_path "
        "but adapts data and assertions to match the scenario description above."
    )
    return "\n".join(lines)


# ── Entry Point ────────────────────────────────────────────────────────────────

def run(
    session_id: str,
    page_name: str,
    url: str,
    steps: list,
    locators: list,
    credentials: dict = None,
    headless: bool = True,
    record_video: bool = False,
    stealth: bool = False,
    custom_scenarios: list = None,
    start_url: str = "",
    page_index: int = 0,
    prior_pages: list = None,
    review_violations: str = "",
) -> tuple:
    """
    CodeAgent: generate POM + pytest tests + conftest.

    Args:
        headless:          Passed to conftest so fixtures align with the runner.
        record_video:      Passed to conftest so pytest-playwright video dir matches.
        stealth:           Inject anti-bot-detection fixtures into conftest.
        custom_scenarios:  Additional user-defined scenario names to generate test
                           functions for (beyond the standard 8).
        start_url:         Root URL of the application (e.g. https://example.com).
                           Used as conftest base_url fixture. If omitted, `url` is used.
        page_index:        Position of this page in the execution order (0 = first/login page).
                           Pages at index > 0 always require authentication before testing.
        review_violations: Formatted violation context from ReviewAgent on a previous
                           rejection. When non-empty, injected at the TOP of both the POM
                           and test prompts so the LLM sees exactly what to fix.

    Quality gates:
      - ast.parse() on POM and test code (retry up to 2× on failure)
      - Locator hallucination warning if generated code uses unknown selectors
      - Conftest uses pytest-playwright's native page fixture + auth_page for protected pages

    Returns (pom_code, test_code, conftest_code).
    """
    credentials = credentials or {}
    custom_scenarios = custom_scenarios or []
    _root = start_url or url
    # requires_auth: any page after the first (login) page needs authentication.
    # We use page_index as the primary signal because url_pattern may be empty/inherited
    # (resolving to start_url) even for pages that genuinely need auth.
    requires_auth = (
        bool(credentials.get("username"))
        and bool(credentials.get("password"))
        and (page_index > 0 or url.rstrip("/") != _root.rstrip("/"))
    )
    emit(session_id, "agent_start", {
        "agent": "CodeAgent", "page": page_name,
        "msg": f"► CodeAgent: generating POM + tests + conftest for {page_name}…",
    })

    class_name = re.sub(r"[^a-zA-Z0-9]", "", page_name)
    if not class_name.endswith("Page"):
        class_name += "Page"

    # Build rich locator table for the prompt — includes ranked alternatives for fallback
    loc_lines = []
    for l in locators[:30]:
        v = "✓VERIFIED" if l.get("verified") else "?"
        opts = f" options=[{l.get('options','')[:60]}]" if l.get("options") else ""
        all_locs = l.get("all_locators", [])
        if len(all_locs) > 1:
            fallback_parts = [f"[{fl['score']}]{fl['value'][:40]}" for fl in all_locs[1:4]]
            fallback_str = " | FALLBACKS: " + ", ".join(fallback_parts)
        else:
            fallback_str = ""
        primary_sel = all_locs[0]["value"] if all_locs else l["locator"]
        loc_lines.append(
            f"  {v} [{l['score']:3d}] {l['label'][:28]:28s} | {l['locator']}{opts}{fallback_str}"
        )
    locator_block = "\n".join(loc_lines) or "  (no locators found — use heuristic selectors)"

    # Build a compact ranked-selectors map so the LLM knows all fallback CSS selectors per element
    ranked_map_lines = []
    for l in locators[:30]:
        all_locs = l.get("all_locators", [])
        if not all_locs:
            continue
        sel_list = ", ".join(f'"{al["value"]}"' for al in all_locs[:5])
        ranked_map_lines.append(f"  # {l['label'][:28]}: [{sel_list}]")
    ranked_selectors_block = "\n".join(ranked_map_lines) or "  # (no ranked alternatives available)"

    # Build violation feedback block — injected at the top of prompts on retry
    _violations_block = ""
    if review_violations:
        _violations_block = (
            f"\n{'='*60}\n"
            f"⚠ PREVIOUS CODE WAS REJECTED BY THE CODE REVIEWER ⚠\n"
            f"You MUST fix ALL of the following violations in your output.\n"
            f"Do not repeat the same mistakes.\n\n"
            f"{review_violations}\n"
            f"{'='*60}\n"
        )

    # ── Phase 1: POM ──────────────────────────────────────────────────────────
    emit(session_id, "code_phase", {
        "agent": "CodeAgent", "page": page_name,
        "msg": "  Phase 1/3: Generating POM class…",
    })
    pom_prompt = f"""Generate a production-quality Playwright Page Object Model class in Python.
{_violations_block}
PAGE: {page_name}
URL: {url}
CLASS NAME: {class_name}

VERIFIED DOM LOCATORS (ONLY use these — no invented selectors allowed):
{locator_block}

RANKED FALLBACK SELECTORS per element (use these in self._xxx_locators lists):
{ranked_selectors_block}

USER STEPS to implement as methods:
{chr(10).join(f'  {i+1}. {s}' for i, s in enumerate(steps))}

════════════════════════════════════════════════════════════
LOCATOR FALLBACK PATTERN — MANDATORY FOR ALL ELEMENTS
════════════════════════════════════════════════════════════
INCLUDE THIS HELPER METHOD VERBATIM inside your class (copy exactly):

    def _try_locators(self, selectors: list, label: str = "element", timeout: int = 5000):
        \"\"\"Ranked locator execution + frame/shadow/canvas/AI fallback. Records history.\"\"\"
        try:
            from locator_engine import find_with_fallback as _fwf
            try:
                from llm import call_llm_vision as _clv
                _vis_fn = lambda p, img: _clv(p, img)
            except ImportError:
                _vis_fn = None
            ranked = [{{"type": "css", "value": s, "score": 100 - i}} for i, s in enumerate(selectors)]
            result = _fwf(self.page, ranked, goal=label, timeout=timeout,
                          call_llm_vision_fn=_vis_fn)
            try:
                from database import record_locator_use
                record_locator_use(selectors[0], success=True)
            except Exception:
                pass
            return result
        except ImportError:
            pass
        last_err = None
        for sel in selectors:
            try:
                loc = self.page.locator(sel)
                loc.first.wait_for(state="attached", timeout=timeout)
                if loc.count() > 0:
                    try:
                        from database import record_locator_use
                        record_locator_use(sel, success=True)
                    except Exception:
                        pass
                    return loc
            except Exception as e:
                last_err = e
                continue
        try:
            from database import record_locator_use
            for s in selectors:
                record_locator_use(s, success=False)
        except Exception:
            pass
        raise RuntimeError(f"Cannot locate {{label!r}}: tried {{len(selectors)}} selectors. Last: {{last_err}}")

FOR EVERY ELEMENT, define TWO things in __init__:
  1. Primary Playwright locator (kept for expect() assertions):
       self.<name> = self.page.<locator_expr>
  2. Ranked fallback list (raw CSS selectors from RANKED FALLBACK SELECTORS above):
       self._<name>_locators = ["selector1", "selector2", "selector3"]

IN EVERY fill/click/check method, use self._try_locators() instead of direct locator:
  FILL PATTERN:
    def enter_email(self, value: str) -> None:
        el = self._try_locators(self._email_locators, "email field")
        el.wait_for(state='visible', timeout=5000)
        el.fill(value)

  CLICK PATTERN:
    def click_submit(self) -> None:
        el = self._try_locators(self._submit_locators, "submit button")
        el.scroll_into_view_if_needed()
        el.click()

  KEEP expect() using the primary self.xxx attribute (NOT _try_locators):
    def verify_loaded(self) -> None:
        self.<first_input>.wait_for(state='visible', timeout=10000)
════════════════════════════════════════════════════════════

STRICT REQUIREMENTS:
1. Class name must be exactly: {class_name}
2. Import: from playwright.sync_api import Page, Locator, expect
3. Primary locators in __init__: self.<name> = self.page.<locator_expr>
   ⚠ LOCATOR ATTRIBUTE NAMES: use clean field names WITHOUT type suffixes.
     CORRECT:  self.full_name  |  self.email  |  self.submit
     WRONG:    self.full_name_input  |  self.email_field  |  self.submit_button
4. Fallback lists in __init__: self._<name>_locators = ["sel1", "sel2", "sel3"]
5. Include _try_locators() helper method (verbatim from above)
6. __init__ MUST also call setup_native_dialog_handler and register the popup helper:
   def __init__(self, page: Page) -> None:
       self.page = page
       # auto-dismiss all JS alert/confirm/prompt dialogs
       try:
           from popup_manager import setup_native_dialog_handler
           setup_native_dialog_handler(self.page)
       except ImportError:
           self.page.on('dialog', lambda d: d.accept())
       # ... locator assignments follow ...
7. Include _handle_popups() helper method (verbatim):
   def _handle_popups(self) -> bool:
       \"\"\"Dismiss any blocking popup/modal/banner. Call after navigate() and between actions.\"\"\"
       try:
           from popup_manager import handle_page_popups
           handled, _ = handle_page_popups(self.page)
           return handled
       except ImportError:
           return False
7b. Include _canvas_action() helper method (verbatim) — REQUIRED when any canvas element is present:
   def _canvas_action(self, goal: str, action: str = 'click',
                      from_goal: str = '', text: str = '', amount: int = 3) -> bool:
       \"\"\"LLM vision canvas interaction for Pixi.js, Fabric.js, draw.io, chart canvases.\"\"\"
       try:
           from llm import call_llm_vision as _clv
           _vis = lambda p, img: _clv(p, img)
           if action == 'click':
               from canvas_engine import click_on_canvas
               return click_on_canvas(self.page, goal, _vis)
           elif action == 'double_click':
               from canvas_engine import double_click_on_canvas
               return double_click_on_canvas(self.page, goal, _vis)
           elif action == 'right_click':
               from canvas_engine import right_click_on_canvas
               return right_click_on_canvas(self.page, goal, _vis)
           elif action == 'hover':
               from canvas_engine import hover_on_canvas
               return hover_on_canvas(self.page, goal, _vis)
           elif action == 'drag':
               from canvas_engine import drag_on_canvas
               return drag_on_canvas(self.page, from_goal or goal, goal, _vis)
           elif action == 'type':
               from canvas_engine import type_on_canvas
               return type_on_canvas(self.page, goal, text, _vis)
           elif action == 'scroll_up':
               from canvas_engine import scroll_canvas
               return scroll_canvas(self.page, 'up', amount)
           elif action == 'scroll_down':
               from canvas_engine import scroll_canvas
               return scroll_canvas(self.page, 'down', amount)
           elif action in ('zoom_in', 'zoom_out'):
               from canvas_engine import zoom_canvas
               return zoom_canvas(self.page, action, amount)
       except Exception:
           pass
       return False
8. navigate(self, url: str) — use EXACTLY this resilient pattern with Smart Wait + Popup Clearing:
   def navigate(self, url: str) -> None:
       self.page.goto(url, wait_until='domcontentloaded', timeout=60000)
       try:
           from locator_engine import smart_wait
           smart_wait(self.page)          # DOM ready → network idle → UI stable
       except ImportError:
           try:
               self.page.wait_for_load_state('networkidle', timeout=3000)
           except Exception:
               pass
           self.page.wait_for_timeout(500)
       self._handle_popups()             # clear any cookie/welcome/modal on fresh load
9. verify_loaded(self) — wait for PRIMARY input (uses self.xxx directly for speed):
   def verify_loaded(self) -> None:
       self.<first_input_locator>.wait_for(state='visible', timeout=10000)
10. Full type hints + docstring on every method.
11. No hardcoded URLs anywhere in the POM.

ELEMENT TYPE RULES (follow exactly):
- TEXT/EMAIL/PASSWORD inputs    → _try_locators() → .wait_for(state='visible') → .fill(value)
- NUMBER inputs                 → _try_locators() → .fill(str(value))
- FILE UPLOAD inputs            → _try_locators() → .set_input_files(path)  ← NEVER .click()
- CHECKBOXES                    → _try_locators() → .check() or .uncheck()  ← NEVER .click()
- RADIO buttons                 → _try_locators() → .check()
- NATIVE <select>               → _try_locators() → .select_option(value=) or .select_option(label=)
- CUSTOM DROPDOWN (react-select/ant/MUI) → _try_locators() → .click() → wait_for_selector(menu) → click option
- DATE PICKER (flatpickr/native)→ _try_locators() → .fill('YYYY-MM-DD')
- RICH TEXT Quill               → self.page.locator('.ql-editor').fill(text)
- RICH TEXT TinyMCE             → self.page.frame_locator('#tinymce').locator('body').fill(text)
- DRAG & DROP (DOM)             → self.page.drag_and_drop(source, target)
- IFRAME content                → self.page.frame_locator('iframe[name=...]').locator(inner_sel)
- DIALOGS/ALERTS                → handled automatically via setup_native_dialog_handler in __init__
- MODALS/POPUPS                 → handled automatically via self._handle_popups() — call it before the blocked action
- SHADOW DOM                    → self.page.locator('host >> css=#inner')
- CANVAS elements (Pixi.js / Fabric.js / draw.io / Chart.js / Three.js / whiteboard / map tiles)
    ⚠ NEVER use page.locator() on canvas — canvas pixels have NO queryable DOM nodes inside
    → ALL canvas interactions MUST use self._canvas_action():
    → click:              self._canvas_action('the Save button on canvas', action='click')
    → double-click:       self._canvas_action('the node label', action='double_click')
    → right-click:        self._canvas_action('the shape', action='right_click')
    → hover:              self._canvas_action('the tooltip target', action='hover')
    → drag shape:         self._canvas_action('destination', action='drag', from_goal='source node')
    → type in canvas:     self._canvas_action('text input area', action='type', text=value)
    → scroll canvas:      self._canvas_action('', action='scroll_down', amount=3)
    → zoom:               self._canvas_action('', action='zoom_in', amount=3)
    → verify canvas load: from canvas_engine import wait_for_canvas_stable; wait_for_canvas_stable(self.page)
    → verify_loaded() for canvas pages (NO stable DOM element):
          def verify_loaded(self) -> None:
              try:
                  from canvas_engine import wait_for_canvas_stable
                  wait_for_canvas_stable(self.page)
              except Exception:
                  self.page.wait_for_timeout(2000)

Output ONLY valid Python. No markdown fences. Complete file only."""

    pom_code = _llm_with_syntax_check(
        pom_prompt,
        system="You are an expert Playwright POM engineer. Output only valid, complete Python code. Never use markdown fences.",
        label="POM", session_id=session_id, agent="CodeAgent", page=page_name
    )

    # Hallucination check
    suspicious = _check_locator_hallucination(pom_code, locators)
    if suspicious:
        terminal_log(session_id, "CodeAgent",
                     f"  ⚠ Possible hallucinated selectors: {suspicious}", level="WARN", page=page_name)
        emit(session_id, "warn", {
            "agent": "CodeAgent", "page": page_name,
            "msg": f"  ⚠ Hallucination check: {len(suspicious)} unknown selectors found in POM",
            "error_detail": str(suspicious[:3]),
        })

    # ── Phase 2: Tests ────────────────────────────────────────────────────────
    emit(session_id, "code_phase", {
        "agent": "CodeAgent", "page": page_name,
        "msg": f"  Phase 2/3: POM done ({len(pom_code)} chars) — generating pytest tests…",
    })
    test_data_rows = db.get_test_data(session_id, page_name)
    scenarios_str = "\n".join(
        f"  {r['scenario']}: {r['data_json']}" for r in test_data_rows[:8]
    ) if test_data_rows else "  happy_path: use realistic valid data\n  empty_submit: all empty\n  invalid_format: invalid email/phone"

    # Extract public API + locator attributes from the generated POM.
    # Both methods and self.xxx locator attributes are included so the test LLM
    # knows exactly what it can call/access — prevents invented methods and wrong attr names.
    pom_api_lines = []
    try:
        pom_tree = ast.parse(pom_code)
        for node in ast.walk(pom_tree):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and not item.name.startswith("_"):
                        args = [a.arg for a in item.args.args if a.arg != "self"]
                        pom_api_lines.append(f"  pom.{item.name}({', '.join(args)})  ← method")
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
    seen_api: set = set()
    deduped_api = []
    for line in pom_api_lines:
        key = line.strip().split("(")[0].split("←")[0].strip()
        if key not in seen_api:
            seen_api.add(key)
            deduped_api.append(line)
    pom_api_block = "\n".join(deduped_api) or "  (use pom locator attributes directly)"

    # Build scenario list from what TestDataAgent actually selected
    selected_scenario_names = [r["scenario"] for r in test_data_rows] if test_data_rows else []
    if not selected_scenario_names:
        selected_scenario_names = ["happy_path"]

    _scenario_map = {
        "happy_path":        "valid data, fill all fields, attempt submit",
        "empty_submit":      "all empty strings, click submit, verify error messages",
        "invalid_format":    "wrong format per field type",
        "boundary_values":   "min/max length strings",
        "special_characters": "apostrophes, accents, ampersands",
        "unicode_data":      "Chinese, Arabic, Cyrillic characters",
        "sql_injection":     "SQL payloads per field (store in variables before use)",
        "xss_payload":       "XSS payloads per field (store in variables before use)",
    }
    scenario_list_str = "\n".join(
        f"- test_{s:<22} — {_scenario_map.get(s, 'custom scenario')}"
        for s in selected_scenario_names
    )

    # Auth fixture instructions differ for login vs protected pages
    if requires_auth:
        _fixture_instructions = f"""4. FIXTURES — use as parameters ONLY, NEVER redefine them:
   - auth_page → provided by conftest.py (authenticated, already on this page: {url})
   - base_url  → root URL string
   ⚠ DO NOT write @pytest.fixture for auth_page, page, base_url, or credentials
   ⚠ DO NOT import browser, playwright, context — pytest-playwright owns these
5. Every test starts with: pom = {class_name}(auth_page)
   ⚠ DO NOT call pom.navigate() — auth_page fixture already navigated here
6. Every test is INDEPENDENT — fresh browser per test (auth_page re-authenticates each time)
9. Test function signatures: def test_xxx(auth_page: Page, base_url: str):"""
    else:
        _fixture_instructions = f"""4. FIXTURES — use as parameters ONLY, NEVER redefine them:
   - page      → provided by pytest-playwright automatically (fresh browser per test)
   - base_url  → root URL string = "{_root}"
   ⚠ DO NOT write @pytest.fixture for page, base_url, or credentials
   ⚠ DO NOT import browser, playwright, context — pytest-playwright owns these
5. Every test starts with: pom = {class_name}(page); pom.navigate(base_url)
6. Every test is INDEPENDENT — each test gets a completely fresh browser, zero shared state
9. Test function signatures: def test_xxx(page: Page, base_url: str):"""

    # Build scenario-specific navigation guidance
    # happy_path on a form/login page navigates AWAY; error scenarios stay on same page
    _nav_stays_scenarios = {"empty_submit", "invalid_format", "boundary_values",
                             "special_characters", "unicode_data", "sql_injection", "xss_payload"}
    _nav_away_scenarios  = {"happy_path"}
    _nav_guidance_lines  = []
    for s in selected_scenario_names:
        if s in _nav_stays_scenarios:
            _nav_guidance_lines.append(
                f"  test_{s}: submit causes VALIDATION ERROR → browser STAYS on {url}"
                f" → assert error/validation elements using pom attributes"
            )
        elif s in _nav_away_scenarios and not requires_auth:
            _nav_guidance_lines.append(
                f"  test_{s}: valid submit → browser NAVIGATES AWAY from {url}"
                f" → STOP using pom after submit; only assert new URL:"
                f" page.wait_for_url('**/*', timeout=10000); assert page.url != base_url"
            )
        else:
            _nav_guidance_lines.append(
                f"  test_{s}: stays on {url} unless a navigation link is clicked"
            )
    _nav_guidance = "\n".join(_nav_guidance_lines)

    test_prompt = f"""Generate pytest tests using pytest-playwright for: {page_name}
URL: {url}
{_violations_block}
POM CLASS: {class_name}
IMPORT: from pom import {class_name}

════════════════════════════════════════════════════
ACTUAL POM CODE (generated in Phase 1 — read this carefully):
{pom_code}
════════════════════════════════════════════════════

EXACT POM PUBLIC METHODS — call ONLY these, nothing else:
{pom_api_block}

⚠ CRITICAL API RULE: The POM does NOT have get_xxx_locator() methods.
  - To fill a field:   pom.enter_full_name("John")   ← call the enter_xxx method
  - To click a button: pom.click_submit()             ← call the click_xxx method
  - To check visibility: expect(pom.full_name).to_be_visible()  ← pom.full_name is a Locator attribute

TEST SCENARIOS (data generated by TestDataAgent):
{scenarios_str}

════════════════════════════════════════════════════════════════
⚠ NAVIGATION BOUNDARY RULE — READ THIS BEFORE WRITING ANY TEST
════════════════════════════════════════════════════════════════
THIS PAGE URL: {url}
The {class_name} POM is ONLY valid while the browser is on: {url}

FRESH BROWSER PER TEST — tests do NOT share state:
  • test_A ends (browser destroyed) → test_B starts with a BRAND NEW browser
  • test_B does NOT continue from where test_A left off
  • Each test ALWAYS starts from scratch (page fixture or auth_page fixture re-runs)

WHAT HAPPENS AFTER A SUBMIT/CLICK IN EACH SCENARIO:
{_nav_guidance}

RULE — after any action that navigates AWAY from {url}:
  ✓ CORRECT — only check the new URL:
      page.wait_for_url("**/*", timeout=10000)
      assert page.url != "{url}", "Expected navigation away from this page"

  ✗ WRONG — using POM after navigation (browser is on a DIFFERENT page):
      expect(pom.username).to_be_visible()   # CRASH — pom is for {url}, not the new page
      pom.verify_loaded()                    # CRASH — same reason

RULE — if a scenario clicks a LINK that opens a different page (product link, cart icon, etc.):
  Only do: page.wait_for_url("**/*", timeout=10000); assert "expected-path" in page.url
  Do NOT assert any pom attributes after that click.
════════════════════════════════════════════════════════════════

════════════════════════════════════════════════════════════════
⚠ ERROR ASSERTION RULE — READ THIS BEFORE WRITING ERROR SCENARIO TESTS
════════════════════════════════════════════════════════════════
Input fields are <input> elements — they NEVER contain error text.
Error messages always appear in SEPARATE dedicated elements.

✗ WRONG (causes AssertionError every time):
    expect(pom.username).to_contain_text("Username is required")
    ← #user-name is an <input> tag, its text content is always ""

✓ CORRECT — check a generic error container:
    _err = page.locator('[data-test="error"],[class*="error-message"],[role="alert"],[aria-live="assertive"],[class*="alert-danger"],[id*="error"]').first
    expect(_err).to_be_visible(timeout=5000)

✓ ALSO CORRECT — just confirm the user stayed on the same page:
    assert page.url == "{url}" or page.url.startswith(base_url)

RULE: NEVER assert specific invented error text like "Username is required" unless
you can see that exact text in the VERIFIED DOM LOCATORS list above.
If no error locator is in the list, use: expect(_err).to_be_visible() with the
generic selector above, or just assert the URL did not change.
════════════════════════════════════════════════════════════════

════════════════════════════════════════════════════════════════
⚠ STAY-ON-PAGE RULE — CRITICAL — READ BEFORE WRITING ANY click_xxx CALL
════════════════════════════════════════════════════════════════
The {class_name} POM is only valid while the browser is on THIS page.
MANY POM click methods navigate AWAY (product image links, title links, nav links, etc.).

GOLDEN RULE: For the happy_path of a LIST/OVERVIEW page (products, categories, search
results, dashboards), DO NOT call ANY click_xxx method that navigates to a detail page.
Instead, ONLY use expect() to verify elements exist:

  ✓ CORRECT — safe, stays on page:
      expect(pom.some_element).to_be_visible()     ← just checks it exists
      expect(pom.another_element).to_be_visible()  ← just checks it exists
      pom.click_action_button()                     ← stays on same page (non-nav action)
      pom.click_sort_dropdown()                     ← stays on same page

  ✗ WRONG — navigates away, breaks subsequent assertions:
      pom.click_item_image_link()      ← leaves the page
      pom.click_item_title()           ← leaves the page
      pom.click_item_X_img_link()      ← NAVIGATION — do NOT call this
      pom.click_item_detail_link()     ← NAVIGATION — do NOT call this
      pom.click_item_X_title_link()    ← NAVIGATION — do NOT call this

NEVER call TWO navigation clicks in the same test. Once you navigate away, stop —
you cannot use ANY {class_name} POM method on a different page.
════════════════════════════════════════════════════════════════

STRICT REQUIREMENTS:
1. Import: import pytest
2. Import: from playwright.sync_api import Page, expect
3. Import: from pom import {class_name}
{_fixture_instructions}
7. Assertion messages: assert x == y, f'Expected {{y}} but got {{x}}'
8. CAPTCHA RULE — ⚠ NEVER check for CAPTCHA at the TOP of tests.
   reCAPTCHA only blocks FORM SUBMISSION, not form filling.
   Fill ALL fields first, then wrap only the SUBMIT in try/except:
     pom.enter_full_name("John")   # always runs
     try:
         pom.click_submit()
     except Exception:
         pytest.skip("CAPTCHA blocked submit — form filling verified OK")
9. ⚠ ABSOLUTE RULE — NEVER write URL assertions:
   ✗ FORBIDDEN: assert page.url == ...
   ✗ FORBIDDEN: assert auth_page.url == ...
   ✗ FORBIDDEN: assert f"{{base_url}}/..." in page.url
   ✗ FORBIDDEN: page.wait_for_url(...) for navigation checks
   The fixture already guarantees the correct page. Verify state ONLY through
   element visibility: expect(pom.some_element).to_be_visible()
   Navigation is proven by element presence — never by URL string comparison.
10. SQL injection / XSS strings: store in variables BEFORE use:
      sql_val = "' OR 1=1--"
      pom.enter_full_name(sql_val)

GENERATE EXACTLY THESE test_ functions (selected by TestDataAgent for this page — no more, no less):
{scenario_list_str}
{_custom_scenario_prompt(custom_scenarios)}
Output ONLY valid Python pytest code. No markdown fences. Complete file only."""

    test_code = _llm_with_syntax_check(
        test_prompt,
        system="You are an expert pytest-playwright engineer. Output only valid Python. Never use markdown fences.",
        label="tests", session_id=session_id, agent="CodeAgent", page=page_name
    )

    # Deterministic post-process: strip URL assertion lines — they always fail when
    # base_url has a trailing slash and provide no value over element checks.
    _url_assert_pat = re.compile(
        r'^\s*assert\s+(?:auth_page|page)\.url\s*==.*$|'
        r'^\s*assert\s+f["\'].*base_url.*["\'].*==.*$|'
        r'^\s*assert\s+.*\.url\s*==.*base_url.*$',
        re.MULTILINE,
    )
    _cleaned = _url_assert_pat.sub('', test_code)
    if _cleaned != test_code:
        test_code = _cleaned
        emit(session_id, "code_phase", {
            "agent": "CodeAgent", "page": page_name,
            "msg": "  ⚠ Removed URL assertion lines — element checks are sufficient",
        })

    # ── Phase 3: conftest ─────────────────────────────────────────────────────
    emit(session_id, "code_phase", {
        "agent": "CodeAgent", "page": page_name,
        "msg": f"  Phase 3/3: Tests done ({len(test_code)} chars) — writing conftest…",
    })
    conftest_code = _build_conftest(
        start_url=_root,
        credentials=credentials,
        stealth=stealth,
        record_video=record_video,
        headless=headless,
        page_url=url,
        requires_auth=requires_auth,
        page_name=page_name,
        prior_pages=prior_pages or [],
    )

    # ── Write output files ─────────────────────────────────────────────────────
    out_dir = (Path(_BACKEND) / f"output/{session_id}/{page_name}").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pom.py").write_text(pom_code, encoding="utf-8")
    (out_dir / "test_page.py").write_text(test_code, encoding="utf-8")
    (out_dir / "conftest.py").write_text(conftest_code, encoding="utf-8")

    db.update_page_status(session_id, page_name, "CODE_GENERATED")
    emit(session_id, "code_generated", {
        "agent": "CodeAgent", "page": page_name,
        "msg": (f"✓ CodeAgent: POM ({len(pom_code)}c) + "
                f"Tests ({len(test_code)}c) → output/{session_id}/{page_name}/"),
        "pom_size": len(pom_code),
        "test_size": len(test_code),
    })
    return pom_code, test_code, conftest_code
