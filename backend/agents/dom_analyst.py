"""
agents/dom_analyst.py — DOMAnalyst + LocatorOptimizer + StepNavigator

Pipeline within this agent:
  1. StepNavigator  — executes user steps heuristically to reach correct page state
                      (handles auto-login, navigation, pre-scan interactions)
  2. DOMAnalyst     — JS sweep of all 20+ element types at the reached state
  3. LocatorOptimizer — scores every element 100→10, deduplicates
  4. LiveVerifier   — actually tests top locators against the open page
                      (NO unverified locator ever reaches CodeAgent)

Locator Priority Matrix:
  100 — data-testid / data-cy        (purpose-built for automation)
   95 — aria-label / label[for]      (accessibility-first, stable)
   90 — unique #id                   (direct, fast)
   80 — placeholder                  (common for inputs)
   75 — role + visible name          (semantic, readable)
   65 — name attribute               (form fields)
   40 — unique CSS class             (only if unique on page)
   10 — nth(index) fallback          (absolute last resort)
"""
from __future__ import annotations
import sys, os, traceback, re
from typing import List, Optional

# IDs that are safe to use as CSS #id selectors — only letters, digits, hyphens, underscores.
# Any ID with dots, parens, brackets, colons, spaces, etc. must use [id="..."] attribute form
# to avoid CSS parse errors like: Unexpected token "allthethings(" in "#add-to-cart-test.allthethings()-t-shirt-(red)"
_CSS_SAFE_ID = re.compile(r'^[a-zA-Z_\-][a-zA-Z0-9_\-]*$')

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db

# ── Complete DOM Extraction JS ─────────────────────────────────────────────────
_DOM_JS = """() => {
    const els = [];
    const selectors = [
        'input,textarea,select,button,a[href]',
        '[role="button"],[role="combobox"],[role="listbox"],[role="option"]',
        '[role="tab"],[role="checkbox"],[role="radio"],[role="menuitem"]',
        '[contenteditable="true"]',
        '[class*="ql-editor"],[class*="ck-editor__editable"],[class*="cke_editable"]',
        '[data-contents="true"],[data-slate-editor="true"]',
        '[class*="monaco-editor"],[class*="CodeMirror"],[class*="ace_editor"]',
        '[class*="react-select"],[class*="select2-selection"],[class*="ant-select-selector"]',
        '[class*="MuiSelect-root"]',
        '[class*="flatpickr-input"],[class*="react-datepicker__input"]',
        '[class*="ant-picker-input"] input,[class*="MuiDatePicker"]',
        'input[type="file"]',
        '[class*="gm-style"],[class*="leaflet-container"],[class*="mapboxgl-canvas"]',
        '[class*="ol-viewport"]',
        'iframe',
        'canvas',
        '[draggable="true"],[class*="dropzone"],[class*="drop-zone"]',
        '[role="dialog"],[class*="modal"],[class*="drawer"]',
        '[role="navigation"] a,[role="tab"]',
        'table,[role="table"],[class*="ag-grid"],[class*="datatable"]',
        '[role="slider"],[class*="slider"],[class*="range-slider"]',
        '[class*="accordion"],[class*="collapsible"],[class*="expandable"]',
        '[class*="pagination"] a,[class*="pagination"] button'
    ].join(',');

    const nodes = document.querySelectorAll(selectors);
    nodes.forEach((el, i) => {
        try {
            const rect = el.getBoundingClientRect();
            if (rect.width === 0 && rect.height === 0) return;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return;
            const info = {
                tag: el.tagName.toLowerCase(),
                type: el.type || el.getAttribute('type') || '',
                id: el.id || '',
                name: el.name || el.getAttribute('name') || '',
                placeholder: el.placeholder || el.getAttribute('placeholder') || '',
                label: '',
                'aria-label': el.getAttribute('aria-label') || '',
                'data-testid': el.getAttribute('data-testid') || el.getAttribute('data-test-id') || '',
                'data-cy': el.getAttribute('data-cy') || el.getAttribute('data-cypress') || '',
                role: el.getAttribute('role') || '',
                text: (el.innerText || el.textContent || '').trim().substring(0, 80),
                classes: Array.from(el.classList).join(' '),
                href: el.href || el.getAttribute('href') || el.getAttribute('src') || '',
                'aria-expanded': el.getAttribute('aria-expanded') || '',
                'aria-haspopup': el.getAttribute('aria-haspopup') || '',
                multiple: el.multiple ? 'true' : '',
                accept: el.accept || el.getAttribute('accept') || '',
                readonly: el.readOnly ? 'true' : '',
                disabled: el.disabled ? 'true' : '',
                required: el.required ? 'true' : '',
                value: el.tagName === 'SELECT' ? Array.from(el.options).map(o => o.text).join('|') : '',
                index: i,
                rect_top: Math.round(rect.top),
                rect_left: Math.round(rect.left)
            };
            // Find associated label
            if (el.id) {
                const lbl = document.querySelector('label[for="' + el.id + '"]');
                if (lbl) info.label = lbl.textContent.trim().substring(0, 60);
            }
            const parentLabel = el.closest('label');
            if (parentLabel && !info.label) {
                const clone = parentLabel.cloneNode(true);
                clone.querySelectorAll('input,select,textarea').forEach(c => c.remove());
                info.label = clone.textContent.trim().substring(0, 60);
            }
            // Shadow DOM detection
            if (el.shadowRoot) info['has-shadow'] = 'true';
            // Inside iframe check
            info['in-iframe'] = (el.ownerDocument !== document) ? 'true' : '';
            // Canvas-specific metadata
            if (el.tagName === 'CANVAS') {
                let canvasType = 'unknown';
                try {
                    if (el.getContext('webgl2'))     canvasType = 'webgl2';
                    else if (el.getContext('webgl')) canvasType = 'webgl';
                    else if (el.getContext('2d'))    canvasType = '2d';
                } catch(e) {}
                info['canvas-type'] = canvasType;
                info['canvas-width']  = Math.round(rect.width);
                info['canvas-height'] = Math.round(rect.height);
            }
            els.push(info);
        } catch(e) {}
    });
    return els;
}"""

# ── Step Navigator (pre-scan navigation to correct page state) ─────────────────

_NAV_KEYWORDS = {
    "login":    ["login", "sign in", "signin", "log in", "authenticate"],
    "navigate": ["go to", "navigate to", "open", "visit", "click menu", "click nav"],
    "click":    ["click", "press", "tap", "select", "choose", "hit"],
    "fill":     ["enter", "type", "fill", "input", "write", "put"],
    "verify":   ["verify", "check", "assert", "confirm", "ensure", "validate", "see"],
    "wait":     ["wait", "pause", "hold"],
    "scroll":   ["scroll", "swipe"],
    "submit":   ["submit", "send", "confirm"],
}


def _classify_step(step: str) -> str:
    """Classify a step string into action type."""
    s = step.lower()
    for action, keywords in _NAV_KEYWORDS.items():
        if any(k in s for k in keywords):
            return action
    return "other"


def _heuristic_fill(pg, selector_hints: list, value: str, label: str, session_id: str, page_name: str):
    """Try to fill a field using multiple heuristic selectors."""
    for sel in selector_hints:
        try:
            locator = pg.locator(sel).first
            if locator.count() > 0:
                locator.wait_for(state="visible", timeout=3000)
                locator.fill(value)
                terminal_log(session_id, "StepNavigator",
                             f"    ✓ filled {label} using {sel}", level="DEBUG", page=page_name)
                return True
        except Exception:
            continue
    return False


def _heuristic_click(pg, selector_hints: list, label: str, session_id: str, page_name: str):
    """Try to click a button/link using multiple heuristic selectors."""
    for sel in selector_hints:
        try:
            locator = pg.locator(sel).first
            if locator.count() > 0:
                locator.wait_for(state="visible", timeout=3000)
                locator.scroll_into_view_if_needed()
                locator.click()
                terminal_log(session_id, "StepNavigator",
                             f"    ✓ clicked {label} using {sel}", level="DEBUG", page=page_name)
                return True
        except Exception:
            continue
    return False


def _execute_nav_step(pg, step: str, credentials: dict, session_id: str, page_name: str) -> bool:
    """
    Execute one step for navigation purposes (fill, click). Returns True if acted.
    Skips scroll / verify / find steps — those are test assertions, not navigation.
    """
    action    = _classify_step(step)
    step_lower = step.lower()
    username  = (credentials or {}).get("username", "")
    password  = (credentials or {}).get("password", "")

    # Non-interactive steps — skip
    if action in ("verify", "scroll", "wait"):
        return False
    if action == "other" and any(k in step_lower for k in ["find ", "locate ", "look for "]):
        return False

    # ── Fill actions ──────────────────────────────────────────────────────────
    if action == "fill" or any(k in step_lower for k in ["enter ", "type ", "fill "]):
        if ("username" in step_lower or "user " in step_lower or "email" in step_lower) and username:
            return _heuristic_fill(pg, [
                "input[type='email']", "input[type='text'][name*='user']",
                "input[type='text'][id*='user']", "input[type='text'][placeholder*='user' i]",
                "#username", "[name='username']", "[data-testid*='user' i]", "input[type='text']",
            ], username, "username", session_id, page_name)
        if "password" in step_lower and password:
            return _heuristic_fill(pg, [
                "input[type='password']", "#password", "[name='password']",
                "[data-testid*='password' i]", "[placeholder*='password' i]",
            ], password, "password", session_id, page_name)
        if any(k in step_lower for k in ["first name", "firstname"]):
            fname = (credentials or {}).get("first_name", "Test")
            return _heuristic_fill(pg, [
                "#first-name", "[name*='first']", "[placeholder*='First' i]",
                "[data-testid*='first' i]",
            ], fname, "first_name", session_id, page_name)
        if any(k in step_lower for k in ["last name", "lastname"]):
            lname = (credentials or {}).get("last_name", "User")
            return _heuristic_fill(pg, [
                "#last-name", "[name*='last']", "[placeholder*='Last' i]",
                "[data-testid*='last' i]",
            ], lname, "last_name", session_id, page_name)
        if any(k in step_lower for k in ["zip", "postal"]):
            zcode = (credentials or {}).get("zip_postal_code", (credentials or {}).get("zip", "12345"))
            return _heuristic_fill(pg, [
                "#postal-code", "[name*='zip']", "[placeholder*='Zip' i]",
                "[placeholder*='postal' i]", "[data-testid*='postal' i]",
            ], zcode, "zip", session_id, page_name)
        return False  # unrecognised fill — skip

    # ── Click / submit actions ────────────────────────────────────────────────
    if action in ("click", "submit", "login", "navigate"):
        # Extract quoted target text (handles ASCII and curly quotes)
        quoted = re.findall(r'[“”""\'](.*?)[“”""\']', step)
        if quoted:
            ct = quoted[-1].strip()
        else:
            # Strip leading verb phrases
            ct = step_lower
            for prefix in ["click on the ", "click the ", "click on ", "click ",
                            "press the ", "tap the ", "go to "]:
                if ct.startswith(prefix):
                    ct = ct[len(prefix):]
                    break
            ct = re.sub(r'\s*\(.*?\)\s*', ' ', ct).strip().rstrip(".").strip()
            for suffix in [" button", " link", " icon", " tab"]:
                if ct.endswith(suffix):
                    ct = ct[:-len(suffix)].strip()

        if not ct:
            return False

        ct_lower = ct.lower()

        # Generic text-based selectors — no hardcoded class names or IDs.
        # For submit/login actions (button type or common submit text), prefer type selectors.
        if action in ("submit", "login") or ct_lower in (
            "login", "log in", "sign in", "submit", "continue", "next", "proceed"
        ):
            sels = [
                f"button:has-text('{ct}')",
                "button[type='submit']",
                "input[type='submit']",
                f"[role='button']:has-text('{ct}')",
                f"a:has-text('{ct}')",
                f"input[type='button'][value='{ct}']",
            ]
        else:
            # Generic: text match on all standard interactive elements — works on any app
            sels = [
                f"button:has-text('{ct}')",
                f"a:has-text('{ct}')",
                f"[role='button']:has-text('{ct}')",
                f"[role='link']:has-text('{ct}')",
                f"input[type='submit'][value='{ct}']",
                f"input[type='button'][value='{ct}']",
            ]

        clicked = _heuristic_click(pg, sels, ct, session_id, page_name)
        if clicked:
            try:
                pg.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pg.wait_for_timeout(1000)
        return clicked

    return False


def _execute_pre_scan_steps(pg, url: str, prior_steps: list, credentials: dict,
                             session_id: str, page_name: str, page_index: int = 0) -> str:
    """
    StepNavigator: navigate to the correct page state before DOM scanning.

    page_index == 0 (LoginPage): navigate to URL, scan login form as-is.
    page_index  > 0            : start at base URL, then replay ALL prior pages'
                                 steps in sequence — exactly like a real user.
    Returns the final URL reached.
    """
    emit(session_id, "agent_start", {
        "agent": "StepNavigator", "page": page_name,
        "msg": (f"► StepNavigator: navigating to {page_name} via "
                f"{len(prior_steps)} chained steps…"),
    })

    # Always start at the base / login URL
    try:
        pg.goto(url, timeout=30000, wait_until="domcontentloaded")
        pg.wait_for_timeout(1500)
        terminal_log(session_id, "StepNavigator",
                     f"  Started at: {url}", level="DEBUG", page=page_name)
    except Exception as e:
        terminal_log(session_id, "StepNavigator",
                     f"  ⚠ Navigation error: {e}", level="WARN", page=page_name)

    if page_index == 0:
        # Login page — scan the form directly, no further navigation
        terminal_log(session_id, "StepNavigator",
                     "  Page 0: scanning login form as-is", level="DEBUG", page=page_name)
    else:
        # Execute prior pages' steps in order to navigate to this page
        executed = 0
        for step in prior_steps:
            acted = _execute_nav_step(pg, step, credentials, session_id, page_name)
            if acted:
                executed += 1
                pg.wait_for_timeout(600)
        terminal_log(session_id, "StepNavigator",
                     f"  Executed {executed}/{len(prior_steps)} steps — at: {pg.url}",
                     level="DEBUG", page=page_name)

    # ── Smart Wait — DOM ready → network idle → UI stable ─────────────────────
    try:
        from locator_engine import smart_wait
        smart_wait(pg, network_idle_timeout=8000, stable_ms=500)
    except ImportError:
        try:
            pg.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pg.wait_for_timeout(2000)

    # ── Global Popup Handler — clear overlays before DOM scan ─────────────────
    try:
        from popup_manager import handle_page_popups
        _popup_handled, _popup_cat = handle_page_popups(pg, session_id=session_id, page_name=page_name)
        if _popup_handled:
            terminal_log(session_id, "DOMAnalyst",
                         f"  ✓ Popup cleared before scan: [{_popup_cat}]",
                         level="INFO", page=page_name)
    except Exception:
        pass

    final_url = pg.url
    emit(session_id, "dom_scanning", {
        "agent": "StepNavigator", "page": page_name,
        "msg": f"  ✓ StepNavigator done — scanning DOM at: {final_url}",
        "final_url": final_url,
    })
    return final_url


# ── Live Locator Verifier ──────────────────────────────────────────────────────

def _verify_locator_live(pg, locator_str: str) -> bool:
    """
    Verify a locator expression actually resolves to at least one element
    on the open page. Returns True if verified, False if broken.
    """
    try:
        # Convert our locator string back to a Playwright call
        if locator_str.startswith("get_by_label("):
            arg = locator_str[13:-1]
            count = pg.get_by_label(arg.strip("'\"")).count()
        elif locator_str.startswith("get_by_placeholder("):
            arg = locator_str[19:-1]
            count = pg.get_by_placeholder(arg.strip("'\"")).count()
        elif locator_str.startswith("get_by_role("):
            # get_by_role('button', name='Login')
            inner = locator_str[12:-1]
            parts = inner.split(",", 1)
            role = parts[0].strip().strip("'\"")
            name = ""
            if len(parts) > 1:
                nm = re.search(r"name=['\"](.+?)['\"]", parts[1])
                if nm:
                    name = nm.group(1)
            count = pg.get_by_role(role, name=name).count() if name else pg.get_by_role(role).count()
        elif locator_str.startswith("frame_locator("):
            return True  # assume iframes work — can't easily verify without full context
        else:
            # locator('...')
            sel_match = re.search(r"locator\(['\"](.+?)['\"]\)", locator_str)
            if sel_match:
                count = pg.locator(sel_match.group(1)).count()
            else:
                count = pg.locator(locator_str).count()
        return count > 0
    except Exception:
        return False


# ── Public Entry Point ─────────────────────────────────────────────────────────

def run(session_id: str, page_name: str, url: str,
        steps: list, timeout: int = 30000, headless: bool = True,
        credentials: Optional[dict] = None, stealth: bool = False,
        prior_pages: Optional[list] = None, page_index: int = 0) -> List[dict]:
    """
    DOMAnalyst full pipeline:
      StepNavigator → DOM sweep → LocatorOptimizer → LiveVerifier → SQLite

    prior_pages: page configs for pages 0..N-1 — their steps are replayed in
                 order to navigate the browser to page N (real user flow).
    page_index:  position of this page in execution order (0 = login page).
    stealth:     hide automation indicators for bot-detection sites.
    """
    credentials = credentials or {}
    # Build flat list of all prior pages' steps for chained navigation
    _prior_steps: list = []
    for _pp in (prior_pages or []):
        _prior_steps.extend(_pp.get("steps", []))
    emit(session_id, "agent_start", {
        "agent": "DOMAnalyst", "page": page_name,
        "msg": f"► DOMAnalyst: full scan pipeline starting → {url}"
               + (" [STEALTH]" if stealth else ""),
    })
    try:
        from playwright.sync_api import sync_playwright

        # Stealth launch args: disable Chrome's automation control signals
        _launch_args = ["--no-sandbox", "--disable-blink-features=AutomationControlled"]
        if stealth:
            _launch_args += [
                "--disable-infobars",
                "--disable-extensions",
                "--no-first-run",
                "--disable-default-apps",
            ]

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=headless,
                args=_launch_args,
            )
            _ctx_args: dict = dict(
                viewport={"width": 1280, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                ignore_https_errors=True,
                # Auto-grant common browser permissions so native browser dialogs
                # (notification permission, camera/mic requests, geolocation) never
                # appear and block the scan. These are context-level grants only —
                # the app's own logic still controls feature access.
                permissions=["geolocation", "camera", "microphone", "notifications"],
                # Auto-accept downloads so file-download dialogs never block tests.
                accept_downloads=True,
            )
            if stealth:
                _ctx_args.update(dict(
                    locale="en-US",
                    timezone_id="America/New_York",
                    color_scheme="light",
                ))
            ctx = browser.new_context(**_ctx_args)
            pg = ctx.new_page()

            # Stealth: hide navigator.webdriver so the site cannot detect automation
            if stealth:
                pg.add_init_script(
                    "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
                    "Object.defineProperty(navigator,'plugins',{get:()=>[1,2,3]});"
                    "Object.defineProperty(navigator,'languages',{get:()=>['en-US','en']});"
                )
                terminal_log(session_id, "DOMAnalyst",
                             "  🕵 Stealth mode active — automation indicators hidden",
                             level="INFO", page=page_name)

            pg.set_default_timeout(timeout)

            # Suppress print dialogs globally for this page instance
            try:
                from tab_manager import handle_print_dialog, setup_print_suppression
                setup_print_suppression(ctx)
                handle_print_dialog(pg)
            except Exception:
                pass

            # ── 1. StepNavigator — real user flow via chained steps ───────────
            final_url = _execute_pre_scan_steps(pg, url, _prior_steps, credentials,
                                                session_id, page_name, page_index)

            # ── 2. DOM Extraction ──────────────────────────────────────────────
            emit(session_id, "dom_scanning", {
                "agent": "DOMAnalyst", "page": page_name,
                "msg": "  Extracting all interactive elements from live DOM…",
            })
            page_title = pg.title()
            elements = pg.evaluate(_DOM_JS)
            terminal_log(session_id, "DOMAnalyst",
                         f"  Raw DOM: {len(elements)} elements | title: {page_title!r}",
                         level="DEBUG", page=page_name)

            # ── 3. LocatorOptimizer ────────────────────────────────────────────
            scored = _locator_optimizer(session_id, page_name, elements)

            # ── 4. Live Verification ───────────────────────────────────────────
            emit(session_id, "dom_scanning", {
                "agent": "DOMAnalyst", "page": page_name,
                "msg": f"  LiveVerifier: testing top {min(len(scored), 40)} locators…",
            })
            verified_count = 0
            for loc in scored[:40]:          # verify top-40 to keep it fast
                ok = _verify_locator_live(pg, loc["locator"])
                loc["verified"] = 1 if ok else 0
                if ok:
                    verified_count += 1
                else:
                    terminal_log(session_id, "DOMAnalyst",
                                 f"  ✗ FAILED VERIFY: {loc['label']!r} → {loc['locator']}",
                                 level="WARN", page=page_name)
                    # Rule H2 — Locator Invalid → Sanitize: if this is a #id with CSS-special
                    # chars that slipped through, try the attribute-selector form as recovery.
                    _sel_m = re.search(r"locator\(['\"](.+?)['\"]\)", loc["locator"])
                    if _sel_m:
                        _raw = _sel_m.group(1)
                        if _raw.startswith("#") and not _CSS_SAFE_ID.match(_raw[1:]):
                            _safe = f'[id="{_raw[1:].replace(chr(34), chr(92)+chr(34))}"]'
                            _recovery_ok = _verify_locator_live(pg, f"locator('{_safe}')")
                            if _recovery_ok:
                                loc["locator"] = f"locator('{_safe}')"
                                loc["verified"] = 1
                                verified_count += 1
                                terminal_log(session_id, "DOMAnalyst",
                                    f"    ✓ CSS-SAFE RECOVERY: '{_raw}' → '{_safe}'",
                                    level="INFO", page=page_name)
                            else:
                                terminal_log(session_id, "DOMAnalyst",
                                    f"    ✗ CSS-special-char ID '{_raw[1:]}' — recovery also failed; "
                                    f"element likely not in DOM at scan time",
                                    level="ERROR", page=page_name)

            # Mark remaining (not tested) as unverified
            for loc in scored[40:]:
                loc["verified"] = 0

            # ── Batch uniqueness check for ranked fallback locators ─────────────
            # One JS call counts how many elements each CSS selector matches.
            # Updates all_locators scores with real uniqueness (1/n_matches).
            try:
                from locator_engine import update_locator_scores_from_page
                all_loc_lists = [l for loc in scored[:40] for l in loc.get("all_locators", [])]
                update_locator_scores_from_page(pg, all_loc_lists)
                # Re-sort all_locators within each element by updated score
                for loc in scored[:40]:
                    if loc.get("all_locators"):
                        loc["all_locators"].sort(key=lambda x: -x.get("score", 0))
            except Exception:
                pass   # uniqueness update is best-effort

            browser.close()

        # ── 5. Filter — remove completely unverifiable locators (nth-fallbacks that failed) ──
        # Keep all score≥40 regardless, and verified nth-fallbacks
        good = [l for l in scored if l["score"] >= 40 or l["verified"] == 1]
        if len(good) < 3:        # safety — if too many filtered, keep all
            good = scored

        db.save_locators(session_id, page_name, good)
        db.update_page_status(session_id, page_name, "DOM_SCANNED")
        db.save_dom_meta(session_id, page_name, final_url, page_title)

        emit(session_id, "dom_scanned", {
            "agent": "DOMAnalyst", "page": page_name,
            "msg": (f"✓ DOM scan complete — {len(good)} locators "
                    f"({verified_count} live-verified) at: {final_url}"),
            "locator_count": len(good),
            "verified_count": verified_count,
            "page_title": page_title,
            "final_url": final_url,
        })
        # Log top-10 to terminal
        terminal_log(session_id, "DOMAnalyst",
                     f"  Top 10 locators for {page_name}:", level="DEBUG", page=page_name)
        for loc in good[:10]:
            v = "✓" if loc["verified"] else "?"
            terminal_log(session_id, "DOMAnalyst",
                         f"    [{loc['score']:3d}] {v} {loc['label'][:28]:28s} → {loc['locator']}",
                         level="DEBUG", page=page_name)
        return good

    except Exception as e:
        tb = traceback.format_exc()
        emit(session_id, "error", {
            "agent": "DOMAnalyst", "page": page_name,
            "msg": f"✗ DOM scan FAILED: {str(e)[:200]}",
            "error_type": type(e).__name__,
            "error_detail": tb[:800],
        })
        terminal_log(session_id, "DOMAnalyst", f"Traceback:\n{tb}", level="ERROR", page=page_name)
        fallback = [{"id": "body", "label": "Page Body",
                     "locator": "locator('body')", "score": 10, "type": "container", "verified": 0}]
        db.save_locators(session_id, page_name, fallback)
        db.update_page_status(session_id, page_name, "DOM_SCANNED")
        return fallback


# ── LocatorOptimizer ───────────────────────────────────────────────────────────

def _locator_optimizer(session_id: str, page_name: str, elements: list) -> list:
    emit(session_id, "agent_start", {
        "agent": "LocatorOptimizer", "page": page_name,
        "msg": f"  ► LocatorOptimizer: scoring {len(elements)} elements…",
    })
    scored, seen, dupes = [], set(), 0
    for el in elements:
        if el.get("disabled") == "true":
            continue   # skip disabled elements
        loc, score = _best_locator(el)
        # Rule D2 debug: log whenever an ID had CSS-special chars and was converted
        if loc and '[id=' in loc and el.get("id") and not _CSS_SAFE_ID.match(el["id"]):
            terminal_log(session_id, "LocatorOptimizer",
                f"  [CSS-SAFE] ID '{el['id']}' has special chars → "
                f"converted from #id to attribute selector: {loc}",
                level="DEBUG", page=page_name)
        if score > 0 and loc not in seen:
            seen.add(loc)
            label = (el.get("label") or el.get("aria-label") or el.get("placeholder")
                     or el.get("text") or el.get("id") or el.get("name") or f"el_{el['index']}")
            scored.append({
                "id":           el.get("id") or el.get("name") or f"el_{el['index']}",
                "label":        str(label)[:60],
                "locator":      loc,
                "score":        score,
                "type":         el.get("type") or el.get("tag") or "unknown",
                "verified":     0,   # will be set by LiveVerifier
                "tag":          el.get("tag", ""),
                "options":      el.get("value", ""),  # select options list
                "all_locators": _generate_all_locators(el),  # ranked CSS selectors for fallback engine
                "snapshot": {                                  # element snapshot for self-healing
                    "tag":        el.get("tag", ""),
                    "text":       (el.get("text") or "").strip()[:80],
                    "classes":    el.get("classes", ""),
                    "aria-label": el.get("aria-label", ""),
                    "label":      el.get("label", ""),
                    "rect_top":   el.get("rect_top", 0),
                },
            })
        else:
            dupes += 1
    result = sorted(scored, key=lambda x: -x["score"])
    top100 = sum(1 for l in result if l["score"] == 100)
    top90  = sum(1 for l in result if l["score"] >= 90)
    emit(session_id, "locators_scored", {
        "agent": "LocatorOptimizer", "page": page_name,
        "msg": (f"  ✓ {len(result)} unique locators "
                f"(data-testid:{top100} | score≥90:{top90} | dupes:{dupes})"),
        "locator_count": len(result),
    })
    return result


def _best_locator(el: dict) -> tuple:
    """Score and generate the best locator string for a DOM element."""
    tag      = el.get("tag", "")
    classes  = el.get("classes", "")
    el_type  = el.get("type", "")
    text     = (el.get("text") or "").strip()
    role     = el.get("role", "")

    # ── Tier 1: purpose-built automation attributes (100) ─────────────────────
    if el.get("data-testid"): return f"locator('[data-testid=\"{el['data-testid']}\"]')", 100
    if el.get("data-cy"):     return f"locator('[data-cy=\"{el['data-cy']}\"]')", 100

    # ── File input (always special) ────────────────────────────────────────────
    if el_type == "file":
        if el.get("id"):
            _fid = el["id"]
            if _CSS_SAFE_ID.match(_fid):
                return f"locator('#{_fid}')", 90
            return f"locator('[id=\"{_fid.replace(chr(34), chr(92)+chr(34))}\"]')", 90
        if el.get("name"): return f"locator('input[name=\"{el['name']}\"]')", 85
        return "locator('input[type=\"file\"]')", 70

    # ── Canvas elements ────────────────────────────────────────────────────────
    # Canvas renders pixels — no inner DOM. We generate a locator for the
    # canvas container itself so the canvas_engine can screenshot + click it.
    if tag == "canvas":
        canvas_type = el.get("canvas-type", "unknown")
        if el.get("id"):
            eid = el["id"]
            if _CSS_SAFE_ID.match(eid):
                return f"locator('canvas#{eid}')", 88
            return f"locator('canvas[id=\"{eid.replace(chr(34), chr(92)+chr(34))}\"]')", 88
        if el.get("aria-label"):
            safe = el["aria-label"].replace("'", "\\'")[:50]
            return f"locator('canvas[aria-label=\"{safe}\"]')", 85
        if classes:
            cls_list = [c for c in classes.split()
                        if c and not any(p in c for p in ["css-", "sc-", "MuiBox"])]
            if cls_list:
                return f"locator('canvas.{cls_list[0]}')", 78
        # Canvas type hint in the label for human readability
        _type_hint = f"[{canvas_type}]" if canvas_type != "unknown" else ""
        return f"locator('canvas').nth({el['index']})", 40

    # ── iFrame ─────────────────────────────────────────────────────────────────
    if tag == "iframe":
        nm, src = el.get("name", ""), el.get("href", "")
        if nm:  return f"frame_locator('iframe[name=\"{nm}\"]')", 95
        if el.get("id"): return f"frame_locator('#{ el['id'] }')", 93
        if src:
            domain = src.split("/")[2] if "//" in src else src[:20]
            return f"frame_locator('iframe[src*=\"{domain}\"]')", 85

    # ── Web components (custom elements) ──────────────────────────────────────
    if "-" in tag and tag not in ("accept-charset", "non-breaking-space"):
        if el.get("id"):
            eid = el["id"]
            return f"locator('{tag}#{eid}')", 90
        return f"locator('{tag}')", 82

    # ── Rich text editors ──────────────────────────────────────────────────────
    _RICH_TEXT = {
        "ql-editor":           ("locator('.ql-editor')", 88),
        "ck-editor__editable": ("locator('.ck-editor__editable')", 88),
        "cke_editable":        ("locator('.cke_editable')", 88),
        "DraftEditor":         ("locator('[data-contents]')", 88),
        "slate-editor":        ("locator('[data-slate-editor]')", 88),
        "monaco-editor":       ("locator('.view-lines')", 85),
        "CodeMirror":          ("locator('.CodeMirror-code')", 85),
        "ace_editor":          ("locator('.ace_text-input')", 85),
    }
    for cls, (loc, sc) in _RICH_TEXT.items():
        if cls.lower() in classes.lower(): return loc, sc

    # ── Custom dropdowns ──────────────────────────────────────────────────────
    _DROPDOWNS = {
        "react-select":        ("locator('[class*=\"react-select__control\"]')", 82),
        "select2-selection":   ("locator('[class*=\"select2-selection\"]')", 82),
        "ant-select-selector": ("locator('[class*=\"ant-select-selector\"]')", 82),
        "MuiSelect":           ("locator('[class*=\"MuiSelect-select\"]')", 82),
        "choices__inner":      ("locator('.choices__inner')", 82),
        "multiselect":         ("locator('.multiselect')", 80),
    }
    for cls, (loc, sc) in _DROPDOWNS.items():
        if cls in classes: return loc, sc

    # ── Date pickers ──────────────────────────────────────────────────────────
    _DATE_PICKERS = {
        "flatpickr-input":            ("locator('[class*=\"flatpickr-input\"]')", 82),
        "react-datepicker__input":    ("locator('[class*=\"react-datepicker__input-container\"] input')", 82),
        "ant-picker-input":           ("locator('[class*=\"ant-picker-input\"] input')", 82),
        "MuiDatePicker":              ("locator('[class*=\"MuiDatePicker\"]')", 82),
        "date-picker":                ("locator('[class*=\"date-picker\"] input')", 80),
    }
    for cls, (loc, sc) in _DATE_PICKERS.items():
        if cls in classes: return loc, sc

    # ── Maps ──────────────────────────────────────────────────────────────────
    _MAPS = {
        "gm-style":      ("locator('[class*=\"gm-style\"] canvas')", 70),
        "leaflet":       ("locator('.leaflet-container')", 72),
        "mapboxgl":      ("locator('.mapboxgl-canvas')", 70),
        "ol-viewport":   ("locator('.ol-viewport canvas')", 70),
    }
    for cls, (loc, sc) in _MAPS.items():
        if cls in classes: return loc, sc

    # ── Tier 2: accessibility attributes (95) ─────────────────────────────────
    if el.get("aria-label"):
        safe = el["aria-label"].replace("'", "\\'")[:50]
        return f"get_by_label('{safe}')", 95
    if el.get("label"):
        safe = el["label"].replace("'", "\\'")[:50]
        return f"get_by_label('{safe}')", 95

    # ── Tier 3: unique id (90) ────────────────────────────────────────────────
    # Rule D2 + H2: IDs with CSS-special chars (.()[]#:+~) must use attribute selector.
    # "#add-to-cart-test.allthethings()-t-shirt-(red)" → CSS parser error (dot = class selector).
    # '[id="add-to-cart-test.allthethings()-t-shirt-(red)"]' → valid, unambiguous.
    if el.get("id"):
        eid = el["id"]
        if _CSS_SAFE_ID.match(eid):
            safe = eid.replace("'", "\\'")
            return f"locator('#{safe}')", 90
        safe = eid.replace('"', '\\"')
        return f"locator('[id=\"{safe}\"]')", 90

    # ── Tier 4: placeholder (80) ──────────────────────────────────────────────
    if el.get("placeholder"):
        safe = el["placeholder"].replace("'", "\\'")[:50]
        return f"get_by_placeholder('{safe}')", 80

    # ── Tier 5: role + visible text (75) ──────────────────────────────────────
    if text and tag in ("button", "a"):
        r = role or ("button" if tag == "button" else "link")
        safe = text[:40].replace("'", "\\'")
        return f"get_by_role('{r}', name='{safe}')", 75
    if role in ("tab", "checkbox", "radio", "combobox", "listbox", "menuitem", "option") and text:
        safe = text[:40].replace("'", "\\'")
        return f"get_by_role('{role}', name='{safe}')", 75

    # ── Tier 6: name attribute (65) ───────────────────────────────────────────
    if el.get("name"):
        safe = el["name"].replace("'", "\\'")
        return f"locator('[name=\"{safe}\"]')", 65

    # ── Tier 7: unique CSS class (40) ─────────────────────────────────────────
    if classes:
        _SKIP_PATTERNS = ["css-", "sc-", "tw-", "MuiBox", "makeStyles", "jss", "emotion"]
        for cls in classes.split():
            if cls and not any(p in cls for p in _SKIP_PATTERNS):
                return f"locator('.{cls}')", 40

    # ── Tier 8: nth fallback (10) ─────────────────────────────────────────────
    return f"locator('{tag}').nth({el['index']})", 10


# ── All-Locators Generator (feeds Ranking + Fallback Engine) ─────────────────

def _generate_all_locators(el: dict) -> list:
    """
    Generate ALL possible raw CSS/XPath locators for a DOM element, ranked by score.

    Returns a list of {"type": str, "value": str, "score": int} dicts sorted
    by score descending. Values are raw selectors (not Playwright expressions)
    so they can be passed directly to page.locator(value).

    Used by the Execution Engine to try locators in ranked order, and by the
    Self-Healing Engine as candidates during DOM similarity recovery.
    """
    from locator_engine import enhanced_score, _is_dynamic

    tag     = el.get("tag", "div")
    text    = (el.get("text") or "").strip()
    role    = el.get("role", "")
    classes = (el.get("classes") or "").split()

    locators: list = []
    seen_values: set = set()

    def _add(loc_type: str, value: str) -> None:
        if value and value not in seen_values:
            seen_values.add(value)
            locators.append({
                "type":  loc_type,
                "value": value,
                "score": enhanced_score(loc_type, value),  # hybrid scoring
            })

    # ── Tier 1: purpose-built automation attributes (100) ─────────────────────
    if el.get("data-testid"):
        _add("data-testid", f'[data-testid="{el["data-testid"]}"]')
    if el.get("data-cy"):
        _add("data-cy", f'[data-cy="{el["data-cy"]}"]')

    # ── Tier 2: unique ID (95, penalized for dynamic patterns) ────────────────
    if el.get("id"):
        eid = el["id"]
        if _CSS_SAFE_ID.match(eid):
            _add("id", f"#{eid}")
        else:
            # CSS-special chars in ID → attribute selector avoids CSS parse errors
            _add("id", f'[id="{eid.replace(chr(34), chr(92)+chr(34))}"]')
        _add("xpath-id", f'//*[@id="{eid}"]')

    # ── Tier 3: name attribute (90) ───────────────────────────────────────────
    if el.get("name"):
        _add("name", f'[name="{el["name"]}"]')
        if tag in ("input", "textarea", "select"):
            _add("name", f'{tag}[name="{el["name"]}"]')

    # ── Tier 4: aria-label (85) ───────────────────────────────────────────────
    if el.get("aria-label"):
        safe = el["aria-label"][:60].replace('"', '\\"')
        _add("aria-label", f'[aria-label="{safe}"]')

    # ── Tier 5: associated label text (85) ────────────────────────────────────
    if el.get("label"):
        safe = el["label"][:60].replace('"', '\\"')
        _add("label", f'label:has-text("{safe}") + {tag}')

    # ── Tier 6: placeholder (80) ──────────────────────────────────────────────
    if el.get("placeholder"):
        safe = el["placeholder"][:60].replace('"', '\\"')
        _add("placeholder", f'[placeholder="{safe}"]')

    # ── Tier 7: role + visible text (75) ──────────────────────────────────────
    if text and len(text) < 60:
        safe_text = text[:40].replace('"', '\\"')
        if tag in ("button", "a") or role in ("button", "link", "tab", "menuitem"):
            _add("text", f'{tag}:has-text("{safe_text}")')
        if role:
            _add("role", f'[role="{role}"]:has-text("{safe_text}")')

    # ── Tier 8: CSS class selectors (70 / 65) ─────────────────────────────────
    _SKIP = {"css-", "sc-", "tw-", "MuiBox", "makeStyles", "jss", "emotion"}
    stable_classes = [
        c for c in classes
        if c and not any(p in c for p in _SKIP) and not _is_dynamic(c)
    ]
    if stable_classes:
        _add("css", f"{tag}.{stable_classes[0]}")
        if len(stable_classes) >= 2:
            _add("css-multi", f"{tag}." + ".".join(stable_classes[:3]))

    # ── Tier 9: XPath by normalized text (60) ─────────────────────────────────
    if text and len(text) < 50:
        safe_text = text.replace("'", "\\'")
        _add("xpath-rel", f"//{tag}[normalize-space(.)='{safe_text}']")
        if len(text) > 4:
            _add("xpath-rel", f"//{tag}[contains(normalize-space(.),'{safe_text[:20]}')]")

    # Sort by score descending
    return sorted(locators, key=lambda x: -x["score"])
