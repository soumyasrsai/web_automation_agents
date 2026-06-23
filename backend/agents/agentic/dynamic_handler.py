"""
agents/agentic/dynamic_handler.py — Universal Dynamic Interaction Engine

Enterprise-grade, zero-hardcoding handler for every UI element type found
across automation practice sites and real-world applications.

Coverage (from deep analysis of the-internet, demoqa, expandtesting, orangehrm,
automationexercise, saucedemo, and enterprise stacks like Salesforce/ServiceNow):

  1.  Cookie / consent banner    — auto-dismiss on page load (every real site)
  2.  Shadow DOM                 — pierce web components (Salesforce LWC, Lit, Polymer)
  3.  Rich text editors          — TinyMCE, Quill, Slate, CKEditor, CodeMirror, Draft.js
  4.  OTP / split-digit inputs   — 4-8 single-character inputs in sequence
  5.  Auto-complete / typeahead  — type then select from suggestions dropdown
  6.  Multi-select               — Ctrl+click, shift-range, listbox with aria-multiselectable
  7.  Date range picker          — dual date (start + end) widgets of any library
  8.  Progress bar               — wait until value reaches threshold
  9.  Toggle / switch            — click-to-toggle (on/off)
  10. Star rating                — click nth star
  11. Color picker               — hex input or spectrum widget
  12. Tree view                  — expand/collapse node by path
  13. Infinite scroll            — scroll to load more content (dynamic rows)
  14. Entry-ad / on-load popup   — auto-close popups that appear on page load
  15. Basic HTTP Auth            — handle browser credential dialog
  16. Geolocation / permission   — auto-grant or auto-deny permission dialogs
  17. Notification / toast       — wait for toast and capture message
  18. Canvas interaction         — click at percentage-based coordinates
  19. LLM selector fallback      — generates CSS selectors via LLM for unknown elements
  20. Element type classifier     — dynamically classifies any DOM element

Called by executor.py for new action types and as Strategy 7/8 in _find().
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log

# ═══════════════════════════════════════════════════════════════════════════════
# 1. COOKIE / CONSENT BANNER AUTO-DISMISS
# ═══════════════════════════════════════════════════════════════════════════════

# Common accept/dismiss button patterns — ordered by specificity
_CONSENT_ACCEPT_SELS = [
    # By text content
    "button:has-text('Accept All')",
    "button:has-text('Accept all cookies')",
    "button:has-text('Accept Cookies')",
    "button:has-text('I Accept')",
    "button:has-text('Accept')",
    "button:has-text('Agree')",
    "button:has-text('OK')",
    "button:has-text('Got it')",
    "button:has-text('Allow all')",
    "button:has-text('Allow All')",
    "button:has-text('I Understand')",
    "button:has-text('Continue')",
    "button:has-text('Dismiss')",
    "button:has-text('Close')",
    # By ID/class
    "#accept-cookie", "#acceptCookie", "#cookie-accept",
    "[id*='cookie'][id*='accept' i]",
    "[id*='consent'][id*='accept' i]",
    "[id*='gdpr'][id*='accept' i]",
    "[class*='cookie-accept']", "[class*='accept-cookie']",
    "[class*='consent-accept']", "[class*='gdpr-accept']",
    # ARIA
    "[aria-label*='Accept' i][class*='cookie' i]",
    "[aria-label*='Accept all' i]",
    # Close buttons on banners
    "[class*='cookie-close']", "[class*='consent-close']",
    "[class*='banner-close']", "[class*='notice-close']",
    # Generic close ✕ on overlay banners
    ".cc-btn.cc-allow", ".cc-accept", ".cc-dismiss",
    "#onetrust-accept-btn-handler",
    ".onetrust-accept-btn-handler",
    "[class*='onetrust'][class*='accept' i]",
    "#CybotCookiebotDialogBodyButtonAccept",
    "[id*='CybotCookiebot'][id*='Accept' i]",
]

_CONSENT_CONTAINER_SELS = [
    "[id*='cookie']", "[id*='consent']", "[id*='gdpr']",
    "[class*='cookie-banner']", "[class*='cookie-notice']",
    "[class*='consent-banner']", "[class*='cookie-popup']",
    "[class*='gdpr-banner']", "[class*='privacy-banner']",
    "#cookieConsent", "#cookie-consent", "#CookieConsent",
]


def auto_dismiss_banners(page: Any, session_id: str, page_name: str) -> int:
    """
    Auto-detect and dismiss cookie/consent banners and on-load entry ads.
    Returns count of elements dismissed.
    Called automatically by orchestrator after every page.goto().
    """
    dismissed = 0

    # ── 1. Cookie/consent banners ────────────────────────────────────────────
    for sel in _CONSENT_ACCEPT_SELS:
        try:
            btn = page.locator(sel)
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click()
                page.wait_for_timeout(400)
                dismissed += 1
                terminal_log(session_id, "DynamicHandler",
                             f"  ✓ Cookie banner dismissed [{sel[:40]}]",
                             level="INFO", page=page_name)
                break
        except Exception:
            pass

    # ── 2. Entry-ad / on-load modal auto-close ───────────────────────────────
    # Dismiss modals that appeared on load (not triggered by user action)
    _ON_LOAD_CLOSE_SELS = [
        ".modal.show .close", ".modal.show [aria-label='Close']",
        ".modal.show button.close", ".modal.show .btn-close",
        "[class*='entry-ad'] button", "[class*='entry_ad'] button",
        "[class*='popup-close']", "[class*='modal-close']",
        "[class*='overlay-close']", "[class*='lightbox-close']",
    ]
    for sel in _ON_LOAD_CLOSE_SELS:
        try:
            btn = page.locator(sel)
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click()
                page.wait_for_timeout(300)
                dismissed += 1
                terminal_log(session_id, "DynamicHandler",
                             f"  ✓ On-load popup closed [{sel[:40]}]",
                             level="INFO", page=page_name)
        except Exception:
            pass

    return dismissed


# ═══════════════════════════════════════════════════════════════════════════════
# 2. SHADOW DOM PIERCING
# ═══════════════════════════════════════════════════════════════════════════════

def pierce_shadow(page: Any, host_sel: str, inner_sel: str) -> Optional[Any]:
    """
    Find an element inside a Shadow DOM tree.
    Playwright's built-in locators auto-pierce shadow roots for text/role/label,
    but CSS attribute selectors don't cross shadow boundaries.
    This function pierces manually via JS evaluation.

    host_sel:  CSS selector for the shadow host (e.g. "my-component", "#app-root")
    inner_sel: CSS selector INSIDE the shadow root (e.g. "input[name='email']")
    """
    try:
        js = """([hostSel, innerSel]) => {
            const host = document.querySelector(hostSel);
            if (!host || !host.shadowRoot) return null;
            // Recursive pierce through nested shadows
            function pierceQuery(root, sel) {
                const el = root.querySelector(sel);
                if (el) return el;
                for (const child of root.querySelectorAll('*')) {
                    if (child.shadowRoot) {
                        const found = pierceQuery(child.shadowRoot, sel);
                        if (found) return found;
                    }
                }
                return null;
            }
            return pierceQuery(host.shadowRoot, innerSel);
        }"""
        el = page.evaluate_handle(js, [host_sel, inner_sel])
        if el:
            return page.locator(f"{host_sel} >> css={inner_sel}")
    except Exception:
        pass

    # Playwright pierce: works for text/role/label across all shadow roots
    try:
        loc = page.locator(f"css={inner_sel}")
        if loc.count() > 0:
            return loc.first
    except Exception:
        pass
    return None


def find_in_shadow_dom(page: Any, target: str, action: str) -> Optional[Any]:
    """
    Try to find a target element inside any shadow DOM on the page.
    Playwright's get_by_* locators automatically pierce shadow roots.
    This is a deep-search fallback for when normal strategies miss an element.
    """
    try:
        # Playwright natively pierces shadow DOM for role/label/placeholder/text
        words = [w for w in target.lower().split() if len(w) > 2]
        label = " ".join(words[:4])

        if action in ("fill", "type", "clear"):
            for loc_fn in [
                lambda: page.get_by_label(re.compile(re.escape(label[:20]), re.I)),
                lambda: page.get_by_placeholder(re.compile(re.escape(label[:20]), re.I)),
            ]:
                try:
                    loc = loc_fn()
                    if loc.count() > 0:
                        return loc.first
                except Exception:
                    pass
        if action in ("click", "dblclick", "rightclick"):
            try:
                loc = page.get_by_role("button", name=re.compile(re.escape(label[:20]), re.I))
                if loc.count() > 0:
                    return loc.first
            except Exception:
                pass
        # Generic text pierce
        try:
            loc = page.get_by_text(re.compile(re.escape(label[:15]), re.I))
            if loc.count() > 0:
                return loc.first
        except Exception:
            pass
    except Exception:
        pass
    return None


# ═══════════════════════════════════════════════════════════════════════════════
# 3. RICH TEXT EDITOR (TinyMCE / Quill / CKEditor / Slate / CodeMirror)
# ═══════════════════════════════════════════════════════════════════════════════

def fill_rich_text_editor(page: Any, el: Any, value: str,
                           session_id: str, page_name: str) -> bool:
    """
    Type into any rich text editor widget.
    Detection order: TinyMCE → CKEditor → Quill → CodeMirror → Slate → contenteditable
    """
    try:
        # ── TinyMCE ──────────────────────────────────────────────────────────
        # TinyMCE renders in an iframe with id like "mce_N_ifr"
        tinymce_frame = page.locator("iframe[id$='_ifr'],iframe[id*='mce']")
        if tinymce_frame.count() > 0:
            frame = page.frame_locator("iframe[id$='_ifr'],iframe[id*='mce']")
            body  = frame.locator("body#tinymce")
            if body.count() > 0:
                body.click()
                page.keyboard.press("Control+a")
                page.keyboard.type(value)
                terminal_log(session_id, "DynamicHandler",
                             "  ✓ Filled TinyMCE editor", level="INFO", page=page_name)
                return True

        # ── CKEditor 4 / 5 ──────────────────────────────────────────────────
        cke4 = page.locator(".cke_editable")
        if cke4.count() > 0:
            cke4.first.click()
            page.keyboard.press("Control+a")
            page.keyboard.type(value)
            terminal_log(session_id, "DynamicHandler",
                         "  ✓ Filled CKEditor (4) editor", level="INFO", page=page_name)
            return True

        cke5 = page.locator(".ck-editor__editable")
        if cke5.count() > 0:
            cke5.first.click()
            page.keyboard.press("Control+a")
            page.keyboard.type(value)
            terminal_log(session_id, "DynamicHandler",
                         "  ✓ Filled CKEditor (5) editor", level="INFO", page=page_name)
            return True

        # ── Quill ────────────────────────────────────────────────────────────
        quill = page.locator(".ql-editor")
        if quill.count() > 0:
            quill.first.click()
            page.keyboard.press("Control+a")
            page.keyboard.type(value)
            terminal_log(session_id, "DynamicHandler",
                         "  ✓ Filled Quill editor", level="INFO", page=page_name)
            return True

        # ── CodeMirror ──────────────────────────────────────────────────────
        cm = page.locator(".CodeMirror,[class*='cm-content'],[class*='CodeMirror']")
        if cm.count() > 0:
            cm.first.click()
            page.keyboard.press("Control+a")
            page.keyboard.type(value)
            terminal_log(session_id, "DynamicHandler",
                         "  ✓ Filled CodeMirror editor", level="INFO", page=page_name)
            return True

        # ── Slate / Draft.js (ProseMirror) ──────────────────────────────────
        slate = page.locator(".ProseMirror,[data-slate-editor],[class*='DraftEditor']")
        if slate.count() > 0:
            slate.first.click()
            page.keyboard.press("Control+a")
            page.keyboard.type(value)
            terminal_log(session_id, "DynamicHandler",
                         "  ✓ Filled Slate/ProseMirror editor", level="INFO", page=page_name)
            return True

        # ── Generic contenteditable ──────────────────────────────────────────
        if el is not None:
            is_ce = el.evaluate("e => e.getAttribute('contenteditable') === 'true'")
            if is_ce:
                el.click()
                page.keyboard.press("Control+a")
                page.keyboard.type(value)
                terminal_log(session_id, "DynamicHandler",
                             "  ✓ Filled contenteditable element", level="INFO", page=page_name)
                return True

    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Rich text fill failed: {e}", level="WARN", page=page_name)
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# 4. OTP / SPLIT-DIGIT INPUT
# ═══════════════════════════════════════════════════════════════════════════════

def fill_otp(page: Any, code: str, session_id: str, page_name: str) -> bool:
    """
    Fill OTP / verification code into split single-character input fields.
    Handles:
    - N separate <input maxlength="1"> fields
    - Auto-advance inputs (next field gets focus after each digit)
    - React OTP Input, Angular OTP Input, etc.
    """
    digits = [c for c in code if c.isdigit() or c.isalnum()]
    if not digits:
        return False

    try:
        # Find all single-character inputs that look like OTP fields
        otp_sels = [
            "input[maxlength='1']",
            "input[class*='otp']",
            "input[class*='OTP']",
            "input[class*='pin']",
            "input[class*='digit']",
            "input[class*='code'][maxlength]",
            "[class*='otp-input'] input",
            "[class*='pin-input'] input",
            "[class*='digit-input'] input",
        ]

        otp_fields = None
        for sel in otp_sels:
            fields = page.locator(sel)
            if fields.count() >= 2:
                otp_fields = fields
                break

        if otp_fields is None:
            # Fallback: find inputs that appear to be in a group for OTP
            fields = page.locator("input[type='text'][maxlength='1'],input[type='number'][maxlength='1'],input[type='tel'][maxlength='1']")
            if fields.count() >= 2:
                otp_fields = fields

        if otp_fields is None:
            terminal_log(session_id, "DynamicHandler",
                         "  ✗ OTP inputs not found", level="WARN", page=page_name)
            return False

        count = min(otp_fields.count(), len(digits))
        for i in range(count):
            field = otp_fields.nth(i)
            field.click()
            field.fill(digits[i])
            page.wait_for_timeout(100)   # allow auto-advance

        terminal_log(session_id, "DynamicHandler",
                     f"  ✓ OTP filled {count} digits", level="INFO", page=page_name)
        return True

    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ OTP fill failed: {e}", level="WARN", page=page_name)
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# 5. AUTOCOMPLETE / TYPEAHEAD
# ═══════════════════════════════════════════════════════════════════════════════

def fill_autocomplete(page: Any, el: Any, search_text: str, selection: str,
                      session_id: str, page_name: str) -> bool:
    """
    Type into an auto-complete/typeahead input, wait for suggestions to appear,
    then click the matching suggestion.

    search_text: what to type (partial text to trigger suggestions)
    selection:   the suggestion option to click (partial or exact match)
    """
    try:
        el.click()
        el.fill("")
        page.wait_for_timeout(200)
        el.type(search_text, delay=80)   # slow typing to trigger suggestions

        # Wait for suggestions to appear
        suggestion_sels = [
            "[role='listbox']",
            "[role='option']",
            "[class*='suggestion']",
            "[class*='autocomplete'][class*='option']",
            "[class*='autocomplete'][class*='item']",
            "[class*='dropdown'][class*='item']",
            "[class*='react-autosuggest']",
            "[class*='typeahead']",
            "ul[class*='suggest'] li",
            ".pac-item",            # Google Places
            ".aa-Item",             # Algolia
            "[class*='auto-suggest']",
        ]

        suggestions_found = None
        for sel in suggestion_sels:
            try:
                page.wait_for_selector(sel, timeout=3000)
                suggestions_found = page.locator(sel)
                if suggestions_found.count() > 0:
                    break
            except Exception:
                pass

        if suggestions_found is None:
            terminal_log(session_id, "DynamicHandler",
                         f"  ✗ No suggestions appeared for '{search_text}'",
                         level="WARN", page=page_name)
            return False

        # Click the matching option
        target = selection or search_text
        for i in range(min(suggestions_found.count(), 10)):
            try:
                opt = suggestions_found.nth(i)
                text = (opt.text_content() or "").strip()
                if target.lower() in text.lower() and opt.is_visible():
                    opt.click()
                    page.wait_for_timeout(300)
                    terminal_log(session_id, "DynamicHandler",
                                 f"  ✓ Autocomplete selected: '{text[:40]}'",
                                 level="INFO", page=page_name)
                    return True
            except Exception:
                pass

        # Fallback: first visible option
        try:
            opt = suggestions_found.first
            if opt.is_visible():
                opt.click()
                page.wait_for_timeout(300)
                terminal_log(session_id, "DynamicHandler",
                             "  ✓ Autocomplete selected first option",
                             level="INFO", page=page_name)
                return True
        except Exception:
            pass

        return False

    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Autocomplete failed: {e}", level="WARN", page=page_name)
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# 6. MULTI-SELECT
# ═══════════════════════════════════════════════════════════════════════════════

def multi_select(page: Any, el: Any, values: List[str],
                 session_id: str, page_name: str) -> bool:
    """
    Select multiple options from:
    - Native <select multiple> elements
    - ARIA listbox with aria-multiselectable
    - Custom multi-select widgets (React-Select multi, etc.)
    """
    try:
        tag = el.evaluate("e => e.tagName.toLowerCase()")
        is_multiple = el.evaluate("e => e.multiple || e.getAttribute('aria-multiselectable') === 'true'")

        if tag == "select" and is_multiple:
            # Native multi-select
            el.select_option(label=values)
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Multi-selected {values} (native)", level="INFO", page=page_name)
            return True

        # Non-native: click each value individually with Ctrl held
        page.keyboard.down("Control")
        success = 0
        for val in values:
            for sel in [
                f"[role='option']:has-text('{val}')",
                f"li:has-text('{val}')",
                f"[class*='option']:has-text('{val}')",
                f"[class*='item']:has-text('{val}')",
            ]:
                try:
                    opt = page.locator(sel)
                    if opt.count() > 0 and opt.first.is_visible():
                        opt.first.click()
                        page.wait_for_timeout(150)
                        success += 1
                        break
                except Exception:
                    pass
        page.keyboard.up("Control")

        terminal_log(session_id, "DynamicHandler",
                     f"  ✓ Multi-selected {success}/{len(values)} options",
                     level="INFO", page=page_name)
        return success > 0

    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Multi-select failed: {e}", level="WARN", page=page_name)
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# 7. DATE RANGE PICKER
# ═══════════════════════════════════════════════════════════════════════════════

def set_date_range(page: Any, el: Any, start_date: str, end_date: str,
                   session_id: str, page_name: str) -> bool:
    """
    Set start and end dates in a date range picker.
    Supports: daterangepicker, react-daterange, Material DateRangePicker,
              two separate date inputs labeled start/end/from/to.
    """
    from agents.agentic.executor import _dynamic_date_pick, _parse_date_str

    # ── Try two separate input fields ─────────────────────────────────────
    start_sels = [
        "input[name*='start' i]", "input[id*='start' i]",
        "input[placeholder*='start' i]", "input[placeholder*='from' i]",
        "input[aria-label*='start' i]", "input[aria-label*='from' i]",
        "[class*='start-date'] input", "[class*='from-date'] input",
        "input:nth-child(1)",
    ]
    end_sels = [
        "input[name*='end' i]", "input[id*='end' i]",
        "input[placeholder*='end' i]", "input[placeholder*='to' i]",
        "input[aria-label*='end' i]", "input[aria-label*='to' i]",
        "[class*='end-date'] input", "[class*='to-date'] input",
        "input:nth-child(2)",
    ]

    start_el = end_el = None
    for sel in start_sels:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                start_el = loc.first
                break
        except Exception:
            pass
    for sel in end_sels:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible() and loc.first != start_el:
                end_el = loc.first
                break
        except Exception:
            pass

    if start_el and end_el:
        ok1 = _dynamic_date_pick(page, start_el, start_date, session_id, page_name)
        page.wait_for_timeout(500)
        ok2 = _dynamic_date_pick(page, end_el, end_date, session_id, page_name)
        if ok1 and ok2:
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Date range: {start_date} → {end_date}",
                         level="INFO", page=page_name)
            return True

    # ── Single input with range picker popup ─────────────────────────────────
    # Open the picker, pick start date, then end date from same calendar
    if el is not None:
        ok1 = _dynamic_date_pick(page, el, start_date, session_id, page_name)
        page.wait_for_timeout(400)
        # For range pickers, second click selects end date
        ok2 = _dynamic_date_pick(page, el, end_date, session_id, page_name)
        if ok1 or ok2:
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Date range (single input): {start_date} → {end_date}",
                         level="INFO", page=page_name)
            return True

    return False


# ═══════════════════════════════════════════════════════════════════════════════
# 8. PROGRESS BAR — WAIT FOR COMPLETION
# ═══════════════════════════════════════════════════════════════════════════════

def wait_for_progress(page: Any, target_pct: int = 100, timeout_ms: int = 30000,
                      session_id: str = "", page_name: str = "") -> bool:
    """
    Wait until a progress bar reaches the target percentage (default 100%).
    Handles: HTML5 <progress>, ARIA progressbar, custom CSS width-based bars.
    """
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            val = page.evaluate("""(target) => {
                // HTML5 <progress>
                const prog = document.querySelector('progress');
                if (prog) {
                    const v = (prog.value / (prog.max || 100)) * 100;
                    return v >= target;
                }
                // ARIA progressbar
                const aria = document.querySelector('[role="progressbar"]');
                if (aria) {
                    const now = parseFloat(aria.getAttribute('aria-valuenow') || '0');
                    const mx  = parseFloat(aria.getAttribute('aria-valuemax') || '100');
                    return (now / mx) * 100 >= target;
                }
                // CSS width-based (common pattern)
                const bar = document.querySelector(
                    '[class*="progress-bar"],[class*="progressbar"],[class*="progress-fill"]'
                );
                if (bar) {
                    const w = bar.style.width || getComputedStyle(bar).width;
                    return parseFloat(w) >= target;
                }
                return false;
            }""", target_pct)

            if val:
                terminal_log(session_id, "DynamicHandler",
                             f"  ✓ Progress reached {target_pct}%",
                             level="INFO", page=page_name)
                return True
        except Exception:
            pass
        page.wait_for_timeout(500)

    terminal_log(session_id, "DynamicHandler",
                 f"  ✗ Progress did not reach {target_pct}% in {timeout_ms}ms",
                 level="WARN", page=page_name)
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# 9. TOGGLE SWITCH
# ═══════════════════════════════════════════════════════════════════════════════

def set_toggle(page: Any, el: Any, desired_state: bool,
               session_id: str, page_name: str) -> bool:
    """
    Set a toggle/switch to on (True) or off (False).
    Handles: checkbox-based, ARIA switch, CSS toggle, material toggle.
    """
    try:
        is_on = el.evaluate("""el => {
            if (el.type === 'checkbox') return el.checked;
            if (el.getAttribute('role') === 'switch')
                return el.getAttribute('aria-checked') === 'true';
            const cls = el.className || '';
            return /\\bactive\\b|\\bon\\b|\\bchecked\\b|\\benabled\\b/.test(cls);
        }""")

        if bool(is_on) == desired_state:
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Toggle already {'on' if desired_state else 'off'} — skip",
                         level="INFO", page=page_name)
            return True

        el.click()
        page.wait_for_timeout(300)
        terminal_log(session_id, "DynamicHandler",
                     f"  ✓ Toggle set to {'on' if desired_state else 'off'}",
                     level="INFO", page=page_name)
        return True
    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Toggle failed: {e}", level="WARN", page=page_name)
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# 10. STAR RATING
# ═══════════════════════════════════════════════════════════════════════════════

def click_star_rating(page: Any, el: Any, star_number: int,
                      session_id: str, page_name: str) -> bool:
    """
    Click the nth star in a star rating widget.
    Handles common patterns: <input type="radio">, CSS stars, SVG stars.
    """
    try:
        star_sels = [
            f"input[type='radio'][value='{star_number}']",
            f"label:nth-child({star_number})",
            f"[class*='star']:nth-child({star_number})",
            f"[class*='rating-star']:nth-child({star_number})",
            f"svg:nth-child({star_number})",
            f"[aria-label='{star_number} star']",
            f"[aria-label='{star_number} stars']",
        ]
        container = el if el is not None else page

        for sel in star_sels:
            try:
                star = container.locator(sel)
                if star.count() > 0 and star.first.is_visible():
                    star.first.click()
                    terminal_log(session_id, "DynamicHandler",
                                 f"  ✓ Clicked star {star_number}",
                                 level="INFO", page=page_name)
                    return True
            except Exception:
                pass

        # Fallback: count stars in container and click nth
        stars = container.locator("[class*='star'],[class*='rating'] span,svg,[role='radio']")
        cnt = stars.count()
        if cnt >= star_number:
            stars.nth(star_number - 1).click()
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Star rating: clicked #{star_number} of {cnt}",
                         level="INFO", page=page_name)
            return True
    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Star rating failed: {e}", level="WARN", page=page_name)
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# 11. TREE VIEW (expand/collapse node by label)
# ═══════════════════════════════════════════════════════════════════════════════

def tree_expand(page: Any, node_label: str, session_id: str, page_name: str) -> bool:
    """Expand a tree view node by its label text."""
    try:
        sels = [
            f"[role='treeitem']:has-text('{node_label}')",
            f"[class*='tree-node']:has-text('{node_label}')",
            f"[class*='TreeNode']:has-text('{node_label}')",
            f"li[class*='node']:has-text('{node_label}')",
        ]
        for sel in sels:
            node = page.locator(sel)
            if node.count() > 0 and node.first.is_visible():
                is_expanded = node.first.get_attribute("aria-expanded")
                if is_expanded == "true":
                    terminal_log(session_id, "DynamicHandler",
                                 f"  ✓ Tree node '{node_label}' already expanded",
                                 level="INFO", page=page_name)
                    return True
                # Find expand toggle (arrow/chevron/plus)
                toggle = node.first.locator(
                    "[class*='toggle'],[class*='expand'],[class*='arrow'],[class*='caret']"
                )
                if toggle.count() > 0:
                    toggle.first.click()
                else:
                    node.first.click()
                page.wait_for_timeout(400)
                terminal_log(session_id, "DynamicHandler",
                             f"  ✓ Tree node '{node_label}' expanded",
                             level="INFO", page=page_name)
                return True
    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Tree expand failed: {e}", level="WARN", page=page_name)
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# 12. INFINITE SCROLL
# ═══════════════════════════════════════════════════════════════════════════════

def scroll_to_load(page: Any, target_text: str = "", max_scrolls: int = 20,
                   session_id: str = "", page_name: str = "") -> bool:
    """
    Scroll down the page to trigger infinite-scroll content loading.
    Stops when target_text appears or max_scrolls reached.
    """
    for i in range(max_scrolls):
        prev_height = page.evaluate("document.body.scrollHeight")

        if target_text:
            try:
                if page.locator(f"text={target_text}").count() > 0:
                    terminal_log(session_id, "DynamicHandler",
                                 f"  ✓ Infinite scroll: found '{target_text}' after {i} scrolls",
                                 level="INFO", page=page_name)
                    return True
            except Exception:
                pass

        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1200)

        new_height = page.evaluate("document.body.scrollHeight")
        if new_height == prev_height:
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Infinite scroll: page end reached after {i+1} scrolls",
                         level="INFO", page=page_name)
            return not bool(target_text)  # success if no target needed

    return False


# ═══════════════════════════════════════════════════════════════════════════════
# 13. COLOR PICKER
# ═══════════════════════════════════════════════════════════════════════════════

def set_color(page: Any, el: Any, color: str,
              session_id: str, page_name: str) -> bool:
    """
    Set a color picker to a specific value.
    color: hex string like '#FF5733' or 'rgb(255,87,51)'
    """
    try:
        input_type = el.get_attribute("type") or ""
        if input_type == "color":
            # Native HTML5 color input
            page.evaluate("(el, v) => { el.value = v; el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); }",
                          el, color)
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Color set to {color} (native)", level="INFO", page=page_name)
            return True

        # Custom color picker: look for a hex input field nearby
        hex_input = page.locator("input[maxlength='7'],input[class*='hex'],input[placeholder*='#']")
        if hex_input.count() > 0:
            hex_val = color.lstrip('#')
            hex_input.first.triple_click()
            hex_input.first.type(hex_val)
            page.keyboard.press("Enter")
            terminal_log(session_id, "DynamicHandler",
                         f"  ✓ Color set to #{hex_val} (hex input)", level="INFO", page=page_name)
            return True
    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Color set failed: {e}", level="WARN", page=page_name)
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# 14. BASIC HTTP AUTH
# ═══════════════════════════════════════════════════════════════════════════════

def setup_basic_auth(context: Any, username: str, password: str) -> None:
    """
    Set up HTTP Basic Auth credentials on the browser context.
    Must be called BEFORE page.goto() — use in orchestrator startup.
    """
    try:
        context.set_extra_http_headers({
            "Authorization": "Basic " + __import__('base64').b64encode(
                f"{username}:{password}".encode()).decode()
        })
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
# 15. CANVAS INTERACTION
# ═══════════════════════════════════════════════════════════════════════════════

def click_canvas(page: Any, el: Any, x_pct: float, y_pct: float,
                 session_id: str, page_name: str) -> bool:
    """
    Click inside a <canvas> at position (x_pct%, y_pct%) of its bounding box.
    x_pct, y_pct: 0.0–1.0 (percentage of canvas width/height)
    """
    try:
        box = el.bounding_box()
        if not box:
            return False
        x = box["x"] + box["width"]  * x_pct
        y = box["y"] + box["height"] * y_pct
        page.mouse.click(x, y)
        terminal_log(session_id, "DynamicHandler",
                     f"  ✓ Canvas clicked at ({x_pct:.0%}, {y_pct:.0%})",
                     level="INFO", page=page_name)
        return True
    except Exception as e:
        terminal_log(session_id, "DynamicHandler",
                     f"  ✗ Canvas click failed: {e}", level="WARN", page=page_name)
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# 16. NOTIFICATION / TOAST CAPTURE
# ═══════════════════════════════════════════════════════════════════════════════

def wait_and_capture_toast(page: Any, timeout_ms: int = 5000,
                            session_id: str = "", page_name: str = "") -> str:
    """
    Wait for a toast/snackbar notification to appear and return its text.
    Returns "" if none appeared within timeout.
    """
    toast_sels = [
        "[class*='toast']", "[class*='snackbar']", "[class*='notification']",
        "[class*='alert']:not([class*='alert-form'])",
        "[role='alert']", "[role='status']",
        "[class*='Toastify']", "[class*='noty']",
        "[class*='notyf']", "[class*='izitoast']",
        "[class*='swal']",  # SweetAlert
    ]

    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        for sel in toast_sels:
            try:
                loc = page.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    text = (loc.first.text_content() or "").strip()
                    if text:
                        terminal_log(session_id, "DynamicHandler",
                                     f"  ✓ Toast: '{text[:60]}'",
                                     level="INFO", page=page_name)
                        return text
            except Exception:
                pass
        page.wait_for_timeout(300)
    return ""


# ═══════════════════════════════════════════════════════════════════════════════
# 17. ELEMENT TYPE CLASSIFIER (zero-hardcoding universal detector)
# ═══════════════════════════════════════════════════════════════════════════════

_CLASSIFY_JS = """el => {
    const tag  = el.tagName.toLowerCase();
    const type = (el.type || '').toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    const cls  = typeof el.className === 'string' ? el.className.toLowerCase() : '';
    const aria = (el.getAttribute('aria-haspopup') || '').toLowerCase();
    const ce   = el.getAttribute('contenteditable');
    const ml   = parseInt(el.getAttribute('maxlength') || '999');

    // Shadow DOM host
    if (el.shadowRoot) return 'shadow_host';

    // Rich text editor
    if (ce === 'true' || ce === '') return 'rich_text_editor';
    if (/ql-editor|cke_editable|prosemirror|codeMirror|cm-content|DraftEditor/.test(el.className))
        return 'rich_text_editor';
    if (el.closest('iframe[id*="mce"],iframe[id*="cke"]')) return 'rich_text_editor_iframe';

    // OTP digit
    if ((type === 'text' || type === 'number' || type === 'tel') && ml === 1)
        return 'otp_digit';

    // Color picker
    if (type === 'color') return 'color_picker';

    // Range slider
    if (type === 'range') return 'range_slider';

    // File upload
    if (type === 'file') return 'file_upload';

    // Date inputs
    if (['date','datetime-local','month','week','time'].includes(type)) return 'native_date';

    // Native select
    if (tag === 'select') return el.multiple ? 'native_multiselect' : 'native_select';

    // Toggle switch
    if (role === 'switch' || /toggle|switch/.test(cls)) return 'toggle_switch';

    // Progress bar
    if (tag === 'progress' || role === 'progressbar') return 'progress_bar';

    // Tree view
    if (role === 'tree' || role === 'treeitem') return 'tree_view';

    // Star rating
    if (/star|rating/.test(cls)) return 'star_rating';

    // Multi-select listbox
    if (role === 'listbox' && el.getAttribute('aria-multiselectable') === 'true')
        return 'multi_select_listbox';

    // Auto-complete combobox
    if (role === 'combobox' || aria === 'listbox') return 'autocomplete';

    // Canvas
    if (tag === 'canvas') return 'canvas';

    // Standard elements
    if (tag === 'input' && type === 'checkbox') return 'checkbox';
    if (tag === 'input' && type === 'radio')    return 'radio';
    if (tag === 'textarea') return 'textarea';
    if (tag === 'input')    return 'text_input';
    if (tag === 'button' || role === 'button') return 'button';
    if (tag === 'a') return 'link';
    if (/dropdown|select/.test(cls) || aria === 'listbox') return 'custom_dropdown';

    return 'unknown';
}"""


def classify_element(page: Any, el: Any) -> str:
    """Dynamically classify any DOM element to determine its interaction type."""
    try:
        return page.evaluate(_CLASSIFY_JS, el)
    except Exception:
        return "unknown"


# ═══════════════════════════════════════════════════════════════════════════════
# 18. LLM SELECTOR FALLBACK (ultimate fallback for unknown elements)
# ═══════════════════════════════════════════════════════════════════════════════

def llm_generate_selector(page: Any, target: str, action: str,
                           session_id: str) -> Optional[str]:
    """
    When ALL other strategies fail: ask LLM to generate a CSS selector
    based on the page's interactive elements and the target description.

    This is the enterprise safety net for any future unknown element/UI pattern.
    Returns a CSS selector string, or None if LLM unavailable / failed.
    """
    try:
        from llm import call_llm, HAS_LLM, strip_fences
        if not HAS_LLM:
            return None

        # Build compact DOM snapshot — only interactive elements
        dom_snapshot = page.evaluate("""() => {
            const getA = (el, a) => (el.getAttribute(a) || '').slice(0,60);
            const vis  = el => { const s=window.getComputedStyle(el); return s.display!=='none' && s.visibility!=='hidden'; };
            return [...document.querySelectorAll(
                'button,a,input,textarea,select,[role],[data-testid],[aria-label],[class*=btn],[class*=button]'
            )].filter(vis).slice(0,60).map(el => ({
                tag:   el.tagName.toLowerCase(),
                type:  el.type || '',
                id:    el.id || '',
                text:  (el.textContent||'').trim().slice(0,40),
                ph:    el.placeholder || '',
                name:  el.name || '',
                role:  getA(el,'role'),
                label: getA(el,'aria-label'),
                cls:   (el.className||'').slice(0,50),
                tid:   getA(el,'data-testid'),
            }));
        }""")

        prompt = (
            f'Page URL: {page.url}\n'
            f'Target: "{target}"\n'
            f'Action: "{action}"\n\n'
            f'Interactive elements on page:\n'
            f'{json.dumps(dom_snapshot[:40], indent=1)}\n\n'
            f'Return ONLY a valid CSS selector for the target element. '
            f'No explanation. Just the selector string.\n'
            f'Examples: #submit-btn  |  button[type="submit"]  |  '
            f'input[placeholder="Email"]  |  [aria-label="Search"]'
        )

        raw = call_llm(
            prompt,
            system="You are a CSS selector expert. Return ONLY the selector, nothing else.",
            session_id=session_id,
            agent="LLMSelector",
            max_tokens=80,
        )
        selector = strip_fences(raw).strip().strip('"\'').split('\n')[0].strip()
        if selector and len(selector) > 1:
            terminal_log(session_id, "DynamicHandler",
                         f"  🤖 LLM selector: '{selector}'",
                         level="INFO", page="llm_fallback")
            return selector
    except Exception:
        pass
    return None
