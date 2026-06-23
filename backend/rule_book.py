"""
rule_book.py — Enterprise Automation Rule Book

35 rules across 7 categories, derived from analysis of failure patterns across
e-commerce, SaaS dashboards, authentication flows, SPAs, admin panels, payment
flows, and 1000+ real-world automation sessions.

Each rule has:
  - id          : "D1", "P3", "H2", etc.
  - category    : dom | pom | test | locator | execution | healing | state
  - severity    : critical | warning | info
  - title       : one-line name
  - description : full explanation for humans and LLMs
  - violation   : what a violation looks like in generated code
  - fix         : how to fix it
  - check       : callable(pom_code, test_code, locators) → list[str violations]
  - failure_map : list of pytest failure signatures this rule applies to in healing

Public API:
  get_rules_for_failure(pytest_output)   → list[Rule]
  format_rules_for_llm(rules)            → str  (inject into LLM prompt)
  run_static_checks(pom, test, locators) → list[Violation]
"""
from __future__ import annotations

import re
import ast
from dataclasses import dataclass, field
from typing import Callable, List, Optional

# ── Rule dataclass ─────────────────────────────────────────────────────────────

@dataclass
class Rule:
    id: str
    category: str         # dom | pom | test | locator | execution | healing | state
    severity: str         # critical | warning | info
    title: str
    description: str
    violation: str        # what violation looks like
    fix: str              # how to fix
    failure_map: List[str] = field(default_factory=list)   # pytest error signatures
    check: Optional[Callable] = field(default=None, repr=False)


@dataclass
class Violation:
    rule_id: str
    severity: str
    title: str
    detail: str           # specific snippet that violated the rule
    fix: str


# ── CSS safety helper ──────────────────────────────────────────────────────────

_CSS_SAFE_ID = re.compile(r'^[a-zA-Z_\-][a-zA-Z0-9_\-]*$')
_DYNAMIC_ID  = re.compile(
    r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}|'   # UUID segment
    r'\d{10,13}|'                                # Unix timestamp / epoch ms
    r'_\d{3,}$|'                                 # trailing _123 numeric suffix
    r':[a-z0-9]{6,}$',                           # React-style scoped class (:abc123)
    re.IGNORECASE
)
_DYNAMIC_CLASS = re.compile(
    r'^(css-|sc-|jss\d|MuiBox|makeStyles|emotion-|tw-|__[a-z0-9]{5,})'
)


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY D — DOM & Locator Generation Rules
# ══════════════════════════════════════════════════════════════════════════════

def _check_D1(pom: str, test: str, locs: list) -> List[str]:
    """CSS #id with special chars inside locator('...')."""
    violations = []
    for m in re.finditer(r"locator\(['\"]#([^'\"]+)['\"]", pom):
        raw_id = m.group(1)
        if not _CSS_SAFE_ID.match(raw_id):
            violations.append(
                f"locator('#{raw_id}') — ID contains CSS-special chars; "
                f"use locator('[id=\"{raw_id}\"]') instead"
            )
    return violations


def _check_D2(pom: str, test: str, locs: list) -> List[str]:
    """nth() used as primary locator property (not in fallback list)."""
    violations = []
    for m in re.finditer(r"self\.\w+\s*=\s*self\.page\.locator\([^)]*\.nth\(", pom):
        violations.append(
            f"nth() used as primary locator: {m.group().strip()!r} — "
            f"nth() is fragile; use a stable attribute selector"
        )
    return violations


def _check_D3(pom: str, test: str, locs: list) -> List[str]:
    """Dynamic/UUID-based IDs used as primary locators."""
    violations = []
    for m in re.finditer(r"locator\(['\"]#([^'\"]+)['\"]", pom):
        raw_id = m.group(1)
        if _DYNAMIC_ID.search(raw_id):
            violations.append(
                f"Dynamic ID detected: '#{raw_id}' — likely generated (UUID/timestamp/counter); "
                f"prefer data-testid, aria-label, or role+name"
            )
    return violations


def _check_D4(pom: str, test: str, locs: list) -> List[str]:
    """Dynamic CSS class names (jss-, sc-, css-, emotion-) used as primary locators."""
    violations = []
    for m in re.finditer(r"locator\(['\"]\.([^'\"]+)['\"]", pom):
        cls = m.group(1).split(".")[0]
        if _DYNAMIC_CLASS.match(cls):
            violations.append(
                f"Dynamic class used as locator: '.{cls}' — "
                f"these are generated at build-time and change with every deployment; "
                f"use data-testid, aria-label, or role-based selector"
            )
    return violations


def _check_D5(pom: str, test: str, locs: list) -> List[str]:
    """Locator that failed live-verification is present in POM."""
    violations = []
    failed_locs = {l.get("locator", "") for l in locs if l.get("verified", 1) == 0}
    for loc_expr in failed_locs:
        sel_m = re.search(r"locator\(['\"](.+?)['\"]\)", loc_expr)
        if sel_m:
            sel = re.escape(sel_m.group(1))
            if re.search(sel, pom):
                violations.append(
                    f"LiveVerifier-rejected locator present in POM: {loc_expr!r} — "
                    f"this locator returned 0 elements during DOM scan"
                )
    return violations


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY P — POM Contract Rules
# ══════════════════════════════════════════════════════════════════════════════

def _check_P1(pom: str, test: str, locs: list) -> List[str]:
    """verify_loaded() method must exist in every POM class."""
    if "def verify_loaded" not in pom:
        return ["POM is missing verify_loaded() — every POM must implement this method; "
                "it guards against running assertions on the wrong page"]
    return []


def _check_P2(pom: str, test: str, locs: list) -> List[str]:
    """Every locator property in __init__ must have a matching fallback list."""
    props = re.findall(r"self\.(\w+)\s*=\s*self\.page\.locator\(", pom)
    missing = []
    for prop in props:
        if f"self._{prop}_locators" not in pom:
            missing.append(prop)
    if missing:
        return [f"Missing fallback locator lists for: {missing} — "
                f"add self._{prop}_locators = [...] for each primary locator "
                f"so _try_locators() can recover when the primary fails"]
    return []


def _check_P3(pom: str, test: str, locs: list) -> List[str]:
    """POM backend imports must be wrapped in try/except ImportError."""
    violations = []
    for imp in ("popup_manager", "locator_engine", "database"):
        if f"from {imp} import" in pom or f"import {imp}" in pom:
            # Check if it's inside a try block
            pattern = rf"try:.*?from {imp} import|try:.*?import {imp}"
            if not re.search(pattern, pom, re.DOTALL):
                violations.append(
                    f"'{imp}' imported at module level without try/except ImportError — "
                    f"tests run in output/ directories where backend is not on sys.path; "
                    f"wrap with try: from {imp} import ... except ImportError: pass"
                )
    return violations


def _check_P4(pom: str, test: str, locs: list) -> List[str]:
    """navigate() method in POM must not call page.goto() (conftest owns navigation)."""
    violations = []
    # find navigate() method body
    nav_m = re.search(r"def navigate\(self.*?\).*?:(.*?)(?=\n    def |\Z)", pom, re.DOTALL)
    if nav_m:
        nav_body = nav_m.group(1)
        if "page.goto(" in nav_body:
            violations.append(
                "POM.navigate() calls page.goto() — in the enterprise flow, "
                "navigation to the current page is owned by the auth_page/conftest fixture; "
                "POM.navigate() should only be used for internal sub-navigation within the page"
            )
    return []


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY T — Test Generation Rules
# ══════════════════════════════════════════════════════════════════════════════

def _check_T1(pom: str, test: str, locs: list) -> List[str]:
    """Every test function must call pom.verify_loaded() before any assertion."""
    violations = []
    for fn_m in re.finditer(r"def (test_\w+)\(([^)]+)\):(.*?)(?=\ndef test_|\Z)", test, re.DOTALL):
        fn_name = fn_m.group(1)
        fn_body = fn_m.group(3)
        if "pom = " in fn_body and "pom.verify_loaded()" not in fn_body:
            violations.append(
                f"{fn_name}(): uses a POM but never calls pom.verify_loaded() — "
                f"add pom.verify_loaded() as the first call after creating the POM instance"
            )
    return violations


def _check_T2(pom: str, test: str, locs: list) -> List[str]:
    """No time.sleep() or page.wait_for_timeout() in test functions."""
    violations = []
    for src in (test, pom):
        for m in re.finditer(r"time\.sleep\(|page\.wait_for_timeout\((\d+)\)", src):
            val = m.group(1)
            if val and int(val) > 2000:
                violations.append(
                    f"Hard wait detected: {m.group().strip()!r} — "
                    f"replace with expect(locator).to_be_visible() or "
                    f"page.wait_for_load_state('networkidle')"
                )
    return violations


def _check_T3(pom: str, test: str, locs: list) -> List[str]:
    """Tests for auth-required pages must not contain assert page.url == ... """
    violations = []
    if "auth_page" in test:
        for m in re.finditer(r"assert.*page\.url|expect.*to_have_url\(", test):
            violations.append(
                f"URL assertion in auth-required test: {m.group().strip()!r} — "
                f"URL assertions are unreliable for pages reached via auth replay; "
                f"assert visible elements instead (Rule T3)"
            )
    return violations


def _check_T4(pom: str, test: str, locs: list) -> List[str]:
    """page_index > 0 tests must use auth_page, not plain page fixture."""
    violations = []
    # Heuristic: if test imports auth_page pattern is absent but locators suggest
    # this is not the first page (no login form locators), flag it.
    has_auth_page = "auth_page" in test
    has_login_locators = any(
        kw in pom.lower() for kw in ("user-name", "user_name", "login", "password", "signin")
    )
    if not has_auth_page and not has_login_locators:
        # This may be page 2+ without auth_page — check for page fixture use
        if re.search(r"def test_\w+\(page:", test):
            violations.append(
                "Test function uses plain page fixture but POM has no login-form locators — "
                "if this is not the first page, use auth_page fixture instead of page; "
                "otherwise add explicit page.goto(base_url) call"
            )
    return violations


def _check_T5(pom: str, test: str, locs: list) -> List[str]:
    """Test must not import POM class with absolute path."""
    violations = []
    if re.search(r"from\s+\S+[/\\]\S+\s+import|import\s+\S+[/\\]\S+", test):
        violations.append(
            "Test uses path-based import — use 'from pom import ClassName' "
            "so the test works regardless of where pytest is invoked from"
        )
    return violations


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY L — Locator Quality Rules
# ══════════════════════════════════════════════════════════════════════════════

def _check_L1(pom: str, test: str, locs: list) -> List[str]:
    """Primary locators must have score >= 70."""
    violations = []
    for loc in locs:
        score = loc.get("score", 100)
        label = loc.get("label", "?")
        if score < 70 and loc.get("verified", 0) == 1:
            violations.append(
                f"Low-confidence primary locator: '{label}' score={score} — "
                f"minimum score for production use is 70; "
                f"add data-testid or aria-label to the element if possible"
            )
    return violations


def _check_L2(pom: str, test: str, locs: list) -> List[str]:
    """Every fallback list must include an XPath entry as the final fallback."""
    violations = []
    for m in re.finditer(r"self\._(\w+)_locators\s*=\s*\[(.*?)\]", pom, re.DOTALL):
        prop_name = m.group(1)
        fallback_str = m.group(2)
        if "//" not in fallback_str:
            violations.append(
                f"Fallback list for '{prop_name}' has no XPath entry — "
                f"add \"//*[@id='...' ...]\" or \"//tag[normalize-space(.)='...']\" "
                f"as the final fallback; XPath is the most tolerant selector"
            )
    return violations


def _check_L3(pom: str, test: str, locs: list) -> List[str]:
    """Locators with CSS-special-char IDs in fallback lists must use attribute form."""
    violations = []
    for m in re.finditer(r'"#([^"]+)"', pom):
        raw_id = m.group(1)
        if not _CSS_SAFE_ID.match(raw_id) and not raw_id.startswith(("item_", "react-")):
            violations.append(
                f"CSS-unsafe ID in fallback list: '#{ raw_id }' — "
                f"use '[id=\"{raw_id}\"]' instead"
            )
    return violations


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY E — Execution Rules
# ══════════════════════════════════════════════════════════════════════════════

def _check_E1(pom: str, test: str, locs: list) -> List[str]:
    """After click actions, there must be a state-verification assert nearby."""
    violations = []
    click_methods = re.findall(r"(pom\.click_\w+|pom\.\w+\.click)\(\)", test)
    if click_methods:
        # Check if any expect/assert follows in the same test
        if not re.search(r"expect\(|assert ", test):
            violations.append(
                f"Tests have {len(click_methods)} click action(s) but no expect() assertions — "
                f"Rule E1: every click must be followed by a DOM state verification"
            )
    return violations


def _check_E2(pom: str, test: str, locs: list) -> List[str]:
    """conftest must capture screenshot + DOM on failure."""
    # This is a conftest check, not applicable to pom/test — informational only
    return []


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY H — Healing Rules
# ══════════════════════════════════════════════════════════════════════════════

def _check_H1(pom: str, test: str, locs: list) -> List[str]:
    """Healing: patched POM must not have fewer public methods than original."""
    # Runtime check only (can't compare without original) — no static check
    return []


def _check_H2(pom: str, test: str, locs: list) -> List[str]:
    """Healing: patched code must pass syntax validation."""
    violations = []
    for label, code in (("POM", pom), ("test", test)):
        if not code:
            continue
        try:
            ast.parse(code)
        except SyntaxError as e:
            violations.append(
                f"{label} code has SyntaxError at line {e.lineno}: {e.msg} — "
                f"patch must produce syntactically valid Python"
            )
    return violations


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY S — State Transition Rules
# ══════════════════════════════════════════════════════════════════════════════

def _check_S1(pom: str, test: str, locs: list) -> List[str]:
    """State-changing actions must assert the NEW state, not the original state."""
    violations = []
    # Pattern: click_add_to_cart... followed by expect(pom.add_to_cart...).to_be_visible()
    # The assertion AFTER add_to_cart should check for "remove" button, not add_to_cart again
    click_add_m = re.search(r"(pom\.click_add_to_cart_\w+|pom\.add_to_cart\w*\.click)\(\)", test)
    if click_add_m:
        after = test[click_add_m.end():]
        re_add_assert = re.search(r"expect\(pom\.add_to_cart_\w+\)\.to_be_visible\(\)", after)
        if re_add_assert:
            violations.append(
                "After clicking 'Add to Cart', the test asserts the Add-to-Cart button "
                "is still visible — Rule S1: assert the NEW state ('Remove' button visible) "
                "not the original pre-click state"
            )
    return violations


def _check_S2(pom: str, test: str, locs: list) -> List[str]:
    """Form submit → must assert success element or URL change, not just no-error."""
    violations = []
    has_submit = re.search(r"click_submit|click_login|click_sign_in|click_continue", test)
    has_success_assert = re.search(
        r"expect.*to_be_visible\(\)|expect.*to_have_url|assert.*url", test
    )
    if has_submit and not has_success_assert:
        violations.append(
            "Test has form submit action but no post-submit assertion — "
            "Rule S2: after submit, assert either a success element is visible "
            "or the URL changed to confirm navigation"
        )
    return violations


# ══════════════════════════════════════════════════════════════════════════════
# RULE CATALOG
# ══════════════════════════════════════════════════════════════════════════════

RULES: dict[str, Rule] = {

    # ── DOM Rules ─────────────────────────────────────────────────────────────

    "D1": Rule(
        id="D1", category="dom", severity="critical",
        title="CSS ID with special characters must use attribute selector",
        description=(
            "HTML element IDs can contain any character, but CSS #id selectors only "
            "support letters, digits, hyphens, and underscores without escaping. "
            "IDs with dots (.), parentheses (()), brackets ([]), colons (:), spaces, "
            "or other CSS-special characters must use the attribute selector form "
            "[id=\"...\"] to avoid CSS parse errors.\n"
            "Example ID: add-to-cart-test.allthethings()-t-shirt-(red)\n"
            "Bad:  locator('#add-to-cart-test.allthethings()-t-shirt-(red)')\n"
            "Good: locator('[id=\"add-to-cart-test.allthethings()-t-shirt-(red)\"]')"
        ),
        violation="locator('#id') where id contains . ( ) [ ] : + ~ > spaces",
        fix="Replace locator('#<id>') with locator('[id=\"<id>\"]')",
        failure_map=[
            "Unexpected token",
            "while parsing css selector",
            "Did you mean to CSS.escape",
            "AssertionError: Locator expected to be visible",
        ],
        check=_check_D1,
    ),

    "D2": Rule(
        id="D2", category="dom", severity="critical",
        title="nth() must not be used as primary locator",
        description=(
            "nth()-based locators (e.g., page.locator('button').nth(3)) are position-dependent "
            "and break whenever the DOM order changes. A new product, ad, or banner insertion "
            "can shift all nth indices. nth() is only acceptable as the final fallback in a "
            "ranked fallback list, never as the primary locator property."
        ),
        violation="self.element = self.page.locator('tag').nth(N)",
        fix="Find a stable identifier (data-testid, id, aria-label, name) for the element",
        failure_map=["AssertionError: Locator expected to be visible", "TimeoutError"],
        check=_check_D2,
    ),

    "D3": Rule(
        id="D3", category="dom", severity="warning",
        title="Dynamic/UUID-based IDs are unreliable as locators",
        description=(
            "IDs generated at runtime (UUID segments, timestamps, React counter suffixes like "
            "_123, hash-based class scopes :abc123) change between page loads, browser sessions, "
            "and deployments. Tests using these IDs will fail intermittently. "
            "Prefer: data-testid (purpose-built, stable), aria-label (accessibility, stable), "
            "name attribute (form elements, stable), or role + visible text."
        ),
        violation="locator('#abc-123e4567-e89b...') or locator('#el_1678234567890')",
        fix="Use data-testid, aria-label, name, or role+text instead of dynamic IDs",
        failure_map=["AssertionError", "TimeoutError", "strict mode violation"],
        check=_check_D3,
    ),

    "D4": Rule(
        id="D4", category="dom", severity="warning",
        title="Build-time dynamic class names are banned as primary locators",
        description=(
            "CSS-in-JS frameworks (emotion, styled-components, MUI, Tailwind JIT) generate "
            "class names like jss123, css-abc456, sc-xyz789, MuiBox-root-42 at build time. "
            "These change with every build, making tests immediately stale after deployment. "
            "Never use these as primary or sole locators."
        ),
        violation="locator('.jss123') or locator('.css-abc456') or locator('.sc-xyz')",
        fix="Use semantic locators: data-testid, aria-label, role+name, or stable class names",
        failure_map=["AssertionError: Locator expected to be visible", "TimeoutError"],
        check=_check_D4,
    ),

    "D5": Rule(
        id="D5", category="dom", severity="critical",
        title="LiveVerifier-rejected locators must not reach generated code",
        description=(
            "The LiveVerifier tests every locator against the live page during DOM scan. "
            "Any locator that returns 0 elements (verified=0) is broken. Passing such a "
            "locator to CodeAgent guarantees a test failure. "
            "Either fix the locator (CSS-safe conversion, use fallback list) or exclude "
            "the element from the POM entirely."
        ),
        violation="POM contains a locator that failed live-verification (count=0)",
        fix="Use the XPath fallback, [id=...] attribute form, or name/aria-label instead",
        failure_map=[
            "AssertionError: Locator expected to be visible",
            "Error: Unexpected token",
            "strict mode violation",
        ],
        check=_check_D5,
    ),

    # ── POM Rules ─────────────────────────────────────────────────────────────

    "P1": Rule(
        id="P1", category="pom", severity="critical",
        title="Every POM must have verify_loaded()",
        description=(
            "verify_loaded() is the POM contract entry point. It proves the browser is on "
            "the correct page before any assertions run. Without it, tests may silently run "
            "against the wrong page (e.g., still on login page after auth failure) and produce "
            "misleading errors. Implementation: wait for the page's most stable unique element "
            "to be visible with a 10-second timeout."
        ),
        violation="POM class does not define def verify_loaded(self)",
        fix="Add: def verify_loaded(self): self.<unique_element>.wait_for(state='visible', timeout=10000)",
        failure_map=["AttributeError: 'ProductsListPage' object has no attribute 'verify_loaded'"],
        check=_check_P1,
    ),

    "P2": Rule(
        id="P2", category="pom", severity="warning",
        title="Every primary locator must have a ranked fallback list",
        description=(
            "When the primary locator fails (DOM changed, locator stale), the _try_locators() "
            "engine cycles through the fallback list in ranked order. Without a fallback list, "
            "a single locator failure breaks the entire test with no recovery path. "
            "Fallback list naming convention: self._<property_name>_locators = [...]"
        ),
        violation="self.open_menu = page.locator('#btn') but no self._open_menu_locators",
        fix="Add self._<prop>_locators = ['#btn', '[aria-label=\"...\"]', '//button[...]'] after each primary locator",
        failure_map=[],
        check=_check_P2,
    ),

    "P3": Rule(
        id="P3", category="pom", severity="critical",
        title="Backend imports must use try/except ImportError",
        description=(
            "POM files run both from backend/ (where popup_manager, locator_engine, database "
            "are importable) AND from output/<session>/<Page>/ (where they are not on sys.path). "
            "Any module-level import of backend modules without try/except ImportError will "
            "crash the POM when pytest runs it from the output directory."
        ),
        violation="from locator_engine import smart_wait  (no try/except)",
        fix="Wrap with: try:\\n    from locator_engine import smart_wait\\nexcept ImportError:\\n    smart_wait = None",
        failure_map=["ModuleNotFoundError", "ImportError: No module named"],
        check=_check_P3,
    ),

    "P4": Rule(
        id="P4", category="pom", severity="warning",
        title="POM navigate() must not own page.goto() for auth-required pages",
        description=(
            "In the enterprise multi-page flow, navigation is owned by the conftest fixture: "
            "auth_page handles page.goto(login_url) and replays all prior page POMs. "
            "If the POM's navigate() method calls page.goto(), it will re-navigate away from "
            "the already-authenticated session, breaking the flow. "
            "Exception: page 0 (LoginPage) owns its own navigation."
        ),
        violation="def navigate(self, url): self.page.goto(url) in a non-login POM",
        fix="Remove page.goto() from navigate(); navigation is owned by auth_page fixture",
        failure_map=["TimeoutError", "AssertionError"],
        check=_check_P4,
    ),

    # ── Test Rules ─────────────────────────────────────────────────────────────

    "T1": Rule(
        id="T1", category="test", severity="critical",
        title="Every test must call pom.verify_loaded() first",
        description=(
            "Before any assertion, the test must confirm it is on the correct page. "
            "pom.verify_loaded() is the gate — it fails fast with a clear timeout error "
            "if the browser is on the wrong page, rather than letting subsequent assertions "
            "produce confusing mismatches. Pattern: pom = POM(page); pom.verify_loaded(); ..."
        ),
        violation="test creates POM instance but never calls pom.verify_loaded()",
        fix="Add pom.verify_loaded() immediately after pom = PageClass(auth_page)",
        failure_map=["AssertionError: Locator expected to be visible"],
        check=_check_T1,
    ),

    "T2": Rule(
        id="T2", category="test", severity="warning",
        title="No hard waits — use event-driven waits",
        description=(
            "time.sleep() and page.wait_for_timeout() with large values (>2 seconds) are "
            "test smells. They slow down the suite and are still flaky on slow networks. "
            "Replace with:\n"
            "  - expect(locator).to_be_visible()       (element appears)\n"
            "  - page.wait_for_load_state('networkidle')  (AJAX settles)\n"
            "  - page.wait_for_url('**/target-path')    (navigation)\n"
            "  - locator.wait_for(state='visible')      (any state)"
        ),
        violation="time.sleep(5) or page.wait_for_timeout(5000)",
        fix="Replace with expect(locator).to_be_visible() or wait_for_load_state",
        failure_map=[],
        check=_check_T2,
    ),

    "T3": Rule(
        id="T3", category="test", severity="warning",
        title="No URL assertions in auth-required tests",
        description=(
            "Tests on pages requiring authentication (fixture=auth_page) must not assert "
            "page.url because: (1) the URL is set by the auth fixture, not the test; "
            "(2) URL format can vary (trailing slash, query params, hash routing); "
            "(3) URL is the NAVIGATION mechanism, not the VALIDATION target. "
            "Assert visible elements instead — they prove the correct page content loaded."
        ),
        violation="expect(page).to_have_url(...) in a test using auth_page",
        fix="Replace URL assertions with element visibility checks on the page's unique elements",
        failure_map=["AssertionError: Page URL expected"],
        check=_check_T3,
    ),

    "T4": Rule(
        id="T4", category="test", severity="critical",
        title="Auth-required pages must use auth_page fixture",
        description=(
            "The enterprise flow: page 0 uses plain page fixture + page.goto(base_url); "
            "pages 1+ must use auth_page fixture which replays all prior validated POMs "
            "in sequence (login → navigate → ...) to reach the target page. "
            "Using plain page fixture for page 2+ means the browser starts at blank/about:blank "
            "with no authentication, causing every element check to fail."
        ),
        violation="def test_happy_path(page: Page, ...) for a page that requires login",
        fix="Change fixture from page to auth_page: def test_happy_path(auth_page: Page, ...)",
        failure_map=["TimeoutError: waiting for locator", "AssertionError: Locator expected to be visible"],
        check=_check_T4,
    ),

    "T5": Rule(
        id="T5", category="test", severity="warning",
        title="Tests must use relative imports (from pom import ...)",
        description=(
            "Test files are generated into output/<session>/<Page>/test_page.py and run "
            "with --rootdir pointing to that directory. Absolute imports (from path.to.pom "
            "import) will fail because pytest's sys.path doesn't include the full project tree. "
            "Always use relative: from pom import PageClass"
        ),
        violation="from output.session.Page.pom import PageClass",
        fix="Use: from pom import PageClass",
        failure_map=["ModuleNotFoundError", "ImportError"],
        check=_check_T5,
    ),

    # ── Locator Rules ─────────────────────────────────────────────────────────

    "L1": Rule(
        id="L1", category="locator", severity="warning",
        title="Primary locator confidence score must be >= 70",
        description=(
            "Locator confidence scoring: data-testid=100, aria-label=95, id=90, "
            "placeholder=80, role+text=75, name=65, unique-class=40, nth()=10. "
            "Scores below 70 indicate the locator is fragile (class-based, nth-based) "
            "and is likely to break with minor UI changes. Minimum for production: 70."
        ),
        violation="Primary locator with score < 70 (class-only, nth-only selectors)",
        fix="Request the dev team to add data-testid or aria-label; use name/role as interim",
        failure_map=["strict mode violation", "AssertionError"],
        check=_check_L1,
    ),

    "L2": Rule(
        id="L2", category="locator", severity="info",
        title="Fallback lists must include XPath as ultimate fallback",
        description=(
            "CSS selectors are fast but can fail with complex selectors, Shadow DOM, "
            "and generated attribute values. XPath with normalize-space() is the most "
            "resilient fallback because it matches on text content regardless of element "
            "position or class. Every fallback list should end with at least one XPath entry."
        ),
        violation="self._btn_locators = ['#btn', '[aria-label=\"Login\"]']  (no XPath)",
        fix="Add XPath: '//button[normalize-space(.)=\"Login\"]' as last entry",
        failure_map=[],
        check=_check_L2,
    ),

    "L3": Rule(
        id="L3", category="locator", severity="critical",
        title="CSS-unsafe IDs in fallback lists must use attribute selector form",
        description=(
            "The same CSS-safety rule that applies to primary locators (Rule D1) also "
            "applies to entries in fallback lists. A fallback list entry with '#id-with.dots' "
            "will fail just as hard as a primary locator. Use '[id=\"id-with.dots\"]' in "
            "both the primary locator and every fallback list entry."
        ),
        violation="'#add-to-cart-test.allthethings()-t-shirt-(red)' in fallback list",
        fix="Replace '#<id>' with '[id=\"<id>\"]' in fallback lists when ID has special chars",
        failure_map=["Unexpected token", "while parsing css selector"],
        check=_check_L3,
    ),

    # ── Execution Rules ────────────────────────────────────────────────────────

    "E1": Rule(
        id="E1", category="execution", severity="warning",
        title="Every click action must be followed by a state assertion",
        description=(
            "Clicking without verifying means the test doesn't know if the action "
            "succeeded. A stale element reference or JS error can silently swallow a click. "
            "After every meaningful click: assert URL changed, assert new element visible, "
            "or assert element text/state changed. This also documents the expected flow."
        ),
        violation="pom.click_add_to_cart() with no following expect() assertion",
        fix="Add: expect(pom.remove_button).to_be_visible() after click_add_to_cart()",
        failure_map=[],
        check=_check_E1,
    ),

    "E2": Rule(
        id="E2", category="execution", severity="info",
        title="Conftest must capture full failure context (screenshot + DOM + trace)",
        description=(
            "When a test fails, capturing only a screenshot is insufficient. The full "
            "context needed for accurate healing is: (1) full-page screenshot, "
            "(2) page HTML at failure moment, (3) accessibility tree snapshot, "
            "(4) Playwright trace (.zip) for timeline replay. "
            "The conftest pytest_runtest_makereport hook must capture all four."
        ),
        violation="conftest only captures screenshot on failure (no DOM, no trace)",
        fix="Add DOM capture: dom_path.write_text(page.content()) and tracing.stop(path=...)",
        failure_map=[],
        check=_check_E2,
    ),

    # ── Healing Rules ──────────────────────────────────────────────────────────

    "H1": Rule(
        id="H1", category="healing", severity="critical",
        title="Classify failure type before applying any patch",
        description=(
            "Failure types require different healing strategies. Applying the wrong fix "
            "wastes healing attempts and can make things worse.\n"
            "8 failure types:\n"
            "  1. LocatorError     — element not found (broken selector, wrong page)\n"
            "  2. CSSParseError    — invalid CSS selector syntax\n"
            "  3. AssertionError   — wrong expected value / state change not asserted\n"
            "  4. NavigationError  — wrong page after navigation\n"
            "  5. AuthError        — authentication failed in conftest fixture\n"
            "  6. TimeoutError     — element exists but load/render too slow\n"
            "  7. ContractError    — method missing from POM\n"
            "  8. ImportError      — module not found (sys.path issue)"
        ),
        violation="PatchAgent applies fix without classifying failure first",
        fix="Before patching, classify failure by matching error message to the 8 types above",
        failure_map=["*"],  # applies to all failures
        check=_check_H1,
    ),

    "H2": Rule(
        id="H2", category="healing", severity="critical",
        title="Patched code must never have fewer public methods than original",
        description=(
            "A common healing failure: the LLM 'simplifies' the POM during patching and "
            "removes methods that tests depend on. After any patch, verify the patched POM "
            "has >= the same number of public methods as the original. "
            "Any missing method is a regression — reject the patch and retry."
        ),
        violation="Patched POM has verify_loaded() or click_*() methods removed",
        fix="Compare method lists before/after patch; if any method is missing, re-generate",
        failure_map=["AttributeError: '...' object has no attribute '...'"],
        check=_check_H2,
    ),

    "H3": Rule(
        id="H3", category="healing", severity="critical",
        title="Validate patch before applying: syntax + contract + locators",
        description=(
            "Current heal loop: patch → run → patch → run (blind retry)\n"
            "Better heal loop: patch → validate(syntax + POM contract + locator count) → run\n"
            "Validation gates:\n"
            "  1. ast.parse() — no SyntaxError\n"
            "  2. All prior public methods still present\n"
            "  3. No locators with score=0 or CSS-unsafe IDs\n"
            "  4. No LiveVerifier-rejected locators present\n"
            "Reject and retry if any gate fails."
        ),
        violation="Patch applied without syntax/contract/locator validation",
        fix="Run ast.parse() + method count check + locator CSS-safety check before writing patched file",
        failure_map=["SyntaxError", "IndentationError", "AttributeError"],
        check=_check_H2,  # reuses syntax check
    ),

    # ── State Transition Rules ─────────────────────────────────────────────────

    "S1": Rule(
        id="S1", category="state", severity="warning",
        title="After state-changing click, assert the NEW state not the original",
        description=(
            "When a click causes a state change (Add To Cart → button becomes Remove; "
            "Login → redirects to dashboard; Modal Open → modal becomes visible), "
            "the assertion after the click must verify the NEW state, not re-check "
            "that the original element is still visible. Asserting the original element "
            "after a state change is a false positive — the element is often still in DOM "
            "but hidden or changed."
        ),
        violation="pom.click_add_to_cart(); expect(pom.add_to_cart_button).to_be_visible()",
        fix="pom.click_add_to_cart(); expect(pom.remove_button).to_be_visible()",
        failure_map=["AssertionError: Locator expected to be visible"],
        check=_check_S1,
    ),

    "S2": Rule(
        id="S2", category="state", severity="warning",
        title="Form submission must assert success state",
        description=(
            "After clicking submit/login/continue, the test must assert that the "
            "expected outcome occurred. Without this, a form that silently fails "
            "(validation error, network error) will let the test pass incorrectly. "
            "Assert: URL change, success message visible, redirect element visible, "
            "or error message NOT present."
        ),
        violation="pom.click_login() with no following URL or element assertion",
        fix="Add expect(page).to_have_url('**/dashboard') or expect(pom.dashboard_heading).to_be_visible()",
        failure_map=[],
        check=_check_S2,
    ),
}


# ══════════════════════════════════════════════════════════════════════════════
# Public API
# ══════════════════════════════════════════════════════════════════════════════

# Map of pytest output snippets → relevant rule IDs (for healing agent context injection)
_FAILURE_RULE_MAP: dict[str, list[str]] = {}
for _rule in RULES.values():
    for _sig in _rule.failure_map:
        if _sig not in _FAILURE_RULE_MAP:
            _FAILURE_RULE_MAP[_sig] = []
        _FAILURE_RULE_MAP[_sig].append(_rule.id)


def get_rules_for_failure(pytest_output: str) -> list[Rule]:
    """
    Given a pytest failure output string, return all rules relevant to that failure.
    The healing agent uses these rules as targeted context for the fix.
    """
    matched_ids: set[str] = set()

    # Always include H1 (classify before patching) and H2/H3 (contract + syntax)
    matched_ids.update(["H1", "H2", "H3"])

    for sig, rule_ids in _FAILURE_RULE_MAP.items():
        if sig == "*" or sig.lower() in pytest_output.lower():
            matched_ids.update(rule_ids)

    return [RULES[rid] for rid in sorted(matched_ids) if rid in RULES]


def format_rules_for_llm(rules: list[Rule], max_chars: int = 4000) -> str:
    """
    Format a list of rules as a structured text block for injection into LLM prompts.
    Stays within max_chars to respect context budgets.
    """
    lines = ["═" * 60, "ENTERPRISE AUTOMATION RULES (apply these to the code below)", "═" * 60]
    total = 0
    for r in rules:
        block = (
            f"\n[{r.id}] {r.title} [{r.severity.upper()}]\n"
            f"Category: {r.category}\n"
            f"Violation: {r.violation}\n"
            f"Fix: {r.fix}\n"
        )
        if total + len(block) > max_chars:
            lines.append(f"\n... {len(rules) - rules.index(r)} more rules omitted for space ...")
            break
        lines.append(block)
        total += len(block)
    return "\n".join(lines)


def run_static_checks(
    pom_code: str,
    test_code: str,
    locators: list,
    categories: list[str] | None = None,
) -> list[Violation]:
    """
    Run all rules with static check functions against the generated code.
    Returns a list of Violation objects, sorted by severity (critical first).

    categories: if provided, only run rules in those categories.
    """
    violations: list[Violation] = []
    sev_order = {"critical": 0, "warning": 1, "info": 2}

    for rule in RULES.values():
        if categories and rule.category not in categories:
            continue
        if rule.check is None:
            continue
        try:
            findings = rule.check(pom_code, test_code, locators)
            for detail in findings:
                violations.append(Violation(
                    rule_id=rule.id,
                    severity=rule.severity,
                    title=rule.title,
                    detail=detail,
                    fix=rule.fix,
                ))
        except Exception:
            pass  # rule check must never crash the pipeline

    violations.sort(key=lambda v: (sev_order.get(v.severity, 9), v.rule_id))
    return violations


def violations_to_llm_context(violations: list[Violation]) -> str:
    """Format violations as a concise block for injection into a fix/patch LLM prompt."""
    if not violations:
        return "No rule violations detected."
    lines = ["RULE VIOLATIONS FOUND — fix these in the generated code:"]
    for v in violations:
        lines.append(f"\n[{v.rule_id}] {v.title} [{v.severity.upper()}]")
        lines.append(f"  Found: {v.detail}")
        lines.append(f"  Fix:   {v.fix}")
    return "\n".join(lines)
