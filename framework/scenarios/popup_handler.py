"""
Popup Handler: detects and dismisses unexpected dialogs/banners/overlays across
both the OS layer (native Windows dialogs) and the in-page DOM layer (cookie
banners, modals, chat widgets, etc.) so that a bot run doesn't stall or
misfire on an unrelated interrupt.

Two independent layers:
  _dismiss_windows_dialogs()  — pywinauto: OS-level modal windows (UAC, IE/Edge
                                 error dialogs, "Unhandled Exception" boxes, ...)
  dismiss_dom_popups()        — Playwright: in-page popups, keyed off a 14-category
                                 pattern library (cookie consent, session warnings,
                                 chat widgets, rate-limit overlays, etc.)

Neither layer uses an LLM — these are fast, deterministic pattern matches meant
to run on every step without adding meaningful latency. Vision-based detection
(`detect_popup`) remains available for anything the pattern library misses.
"""
from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.scenario.popup")

POPUP_BUTTON_LABELS = [
    "OK", "Accept", "Close", "Dismiss", "Yes", "No", "Cancel",
    "Continue", "Got it", "I Agree", "Don't show", "Remind me later",
]

POPUP_WINDOW_TITLES = [
    "Error", "Warning", "Information", "Alert", "Confirmation",
    "Microsoft Edge", "Windows Security", "User Account Control",
    "Unhandled Exception", "Application Error",
]

# ── DOM Popup Library (14 categories) ───────────────────────────────────────
# Each entry: priority (lower = handled first), detect selectors (find the
# container), dismiss button selectors (tried inside the container, in order),
# and a fallback action if no button matched.

_POPUP_LIBRARY: List[Dict[str, Any]] = [
    {
        "name": "cookie_consent", "priority": 1,
        "detect": [
            "[id*='cookie-consent' i]", "[id*='cookie-banner' i]",
            "[class*='cookie-banner' i]", "[class*='cookie-notice' i]",
            "[class*='cookie-consent' i]", "[class*='cookie-popup' i]",
            "[id*='gdpr' i]", "[class*='gdpr' i]",
            "[aria-label*='cookie' i]", "[data-testid*='cookie' i]",
            "[data-testid*='consent' i]",
            "#onetrust-banner-sdk", ".cc-window", "#cookieConsentBanner",
            ".cookie-law-info-bar", "#CybotCookiebotDialog", ".osano-cm-window",
        ],
        "buttons": [
            "button:has-text('Accept All Cookies')", "button:has-text('Accept All')",
            "button:has-text('Accept Cookies')", "button:has-text('Accept')",
            "button:has-text('Allow All')", "button:has-text('Allow')",
            "button:has-text('I Accept')", "button:has-text('I Agree')",
            "button:has-text('Agree')", "button:has-text('Got it')",
            "[data-testid*='accept-all' i]", "[id*='accept-all' i]",
            "#onetrust-accept-btn-handler", ".cc-accept-all",
            "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll",
        ],
        "fallback": "escape",
    },
    {
        "name": "session_warning", "priority": 2,
        "detect": [
            "[id*='session-timeout' i]", "[class*='session-timeout' i]",
            "[id*='session-warning' i]", "[class*='session-warning' i]",
            "[id*='timeout-modal' i]", "[id*='inactivity' i]",
        ],
        "buttons": [
            "button:has-text('Continue')", "button:has-text('Stay Logged In')",
            "button:has-text('Keep Me Logged In')", "button:has-text('Extend Session')",
            "button:has-text('Yes, Continue')", "button:has-text('Yes')", "button:has-text('OK')",
        ],
        "fallback": "none",
    },
    {
        "name": "modal_dialog", "priority": 3,
        "detect": [
            "[role='dialog'][aria-modal='true']", "[role='alertdialog']",
            ".modal.show", ".modal.in", ".modal.active", ".modal.is-open", ".modal.is-active",
            ".MuiDialog-root:not([style*='display: none'])",
            ".ant-modal-root:not([style*='display: none'])",
            ".chakra-modal__overlay", "[class*='modal-open']", ".v-dialog--active",
        ],
        "buttons": [
            "button:has-text('OK')", "button:has-text('Close')", "button:has-text('Done')",
            "button:has-text('Got It')", "button:has-text('Dismiss')", "button:has-text('Continue')",
            "[aria-label='Close']", "[aria-label='Dismiss']", "button.close", "button.btn-close",
            "[data-bs-dismiss='modal']", "[data-dismiss='modal']", "[data-testid*='close' i]",
            ".MuiDialogTitle-root button", ".ant-modal-close", ".chakra-modal__close-btn",
        ],
        "fallback": "escape",
    },
    {
        "name": "welcome_modal", "priority": 4,
        "detect": [
            "[id*='welcome' i]", "[class*='welcome-modal' i]",
            "[id*='onboarding' i]", "[class*='onboarding' i]",
            "[id*='product-tour' i]", "[id*='intro-modal' i]",
            "[data-testid*='welcome' i]", "[data-testid*='onboarding' i]",
        ],
        "buttons": [
            "button:has-text('Skip Tour')", "button:has-text('Skip Intro')", "button:has-text('Skip')",
            "button:has-text('Maybe Later')", "button:has-text('Not Now')", "button:has-text('Close')",
            "button:has-text('Get Started')", "[aria-label='Close']",
        ],
        "fallback": "escape",
    },
    {
        "name": "announcement", "priority": 5,
        "detect": [
            "[id*='announcement' i]", "[id*='notification-bar' i]",
            "[id*='update-banner' i]", "[class*='alert-banner' i]",
            "[class*='info-banner' i]", "[role='status']", ".alert-dismissible",
        ],
        "buttons": [
            "[aria-label='Dismiss']", "[aria-label='Close']", "button.close", "button.btn-close",
            "button:has-text('Dismiss')", "button:has-text('Got It')", "button:has-text('OK')",
            "button:has-text('Close')", "[data-bs-dismiss='alert']", "[data-dismiss='alert']",
        ],
        "fallback": "none",
    },
    {
        "name": "subscription_popup", "priority": 6,
        "detect": [
            "[id*='newsletter' i]", "[class*='newsletter-popup' i]",
            "[id*='subscribe-modal' i]", "[id*='signup-modal' i]",
            "[class*='email-capture' i]", "[class*='lead-capture' i]",
        ],
        "buttons": [
            "button:has-text('No Thanks')", "button:has-text('No, thank you')",
            "button:has-text('Maybe Later')", "button:has-text('Not Now')",
            "button:has-text('Skip')", "button:has-text('Close')",
            "[aria-label='Close']", "[aria-label='No thanks']",
        ],
        "fallback": "escape",
    },
    {
        "name": "survey_popup", "priority": 7,
        "detect": [
            "[id*='survey' i]", "[id*='feedback-modal' i]", "[id*='nps' i]",
            "[class*='qualtrics' i]", "[id*='usabilla' i]", "[class*='hotjar' i]",
            "#delighted-web-survey", ".pendo-guide-container",
        ],
        "buttons": [
            "button:has-text('No Thanks')", "button:has-text('Not Now')", "button:has-text('Skip')",
            "button:has-text('Dismiss')", "button:has-text('Close')", "[aria-label='Close']",
        ],
        "fallback": "escape",
    },
    {
        "name": "age_gate", "priority": 8,
        "detect": [
            "[id*='age' i][id*='gate' i]", "[class*='age-gate' i]",
            "[id*='age-verify' i]", "[id*='age-check' i]", "[data-testid*='age-gate' i]",
        ],
        "buttons": [
            "button:has-text('I am 18')", "button:has-text('I am over 18')", "button:has-text('Yes, I am')",
            "button:has-text('Yes')", "button:has-text('Enter')", "button:has-text('Confirm')",
        ],
        "fallback": "none",
    },
    {
        "name": "chat_widget", "priority": 9,
        "detect": [
            "#intercom-container", ".intercom-launcher", "#zopim", ".zd-messenger",
            "#crisp-chatbox", ".crisp-launcher", "[id*='drift' i]",
            "[class*='chat-widget' i]", "[class*='live-chat' i]",
            "[data-testid='chat-launcher-header']",
        ],
        "buttons": [
            "[aria-label='Close']", "[aria-label='Minimize']",
            "button:has-text('Close')", "[data-testid='close-conversation']",
        ],
        "fallback": "none",
    },
    {
        "name": "rate_limit", "priority": 10,
        "detect": [
            "[id*='rate-limit' i]", "[id*='throttle' i]",
            "[id*='too-many-requests' i]", "[class*='rate-limited' i]", "[class*='retry-overlay' i]",
        ],
        "buttons": [
            "button:has-text('Retry')", "button:has-text('Try Again')", "button:has-text('Refresh')",
            "button:has-text('OK')", "button:has-text('Close')", "[aria-label='Close']",
        ],
        "fallback": "none",
    },
    {
        "name": "sticky_interstitial", "priority": 11,
        "detect": [
            "[class*='interstitial' i]", "[class*='paywall' i]",
            "[class*='gate' i][class*='content' i]", "[class*='splash-screen' i]",
            "[class*='entry-gate' i]", "[class*='fullscreen-overlay' i]", "[class*='blocking-overlay' i]",
        ],
        "buttons": [
            "button:has-text('Continue')", "button:has-text('Continue to Site')", "button:has-text('Skip')",
            "button:has-text('Skip Ad')", "button:has-text('Close')", "button:has-text('No Thanks')",
            "button:has-text('Enter Site')", "button:has-text('Proceed')",
            "[aria-label='Close']", "[aria-label='Skip']",
        ],
        "fallback": "escape",
    },
    {
        "name": "terms_of_service", "priority": 12,
        "detect": [
            "[id*='terms' i][id*='modal' i]", "[class*='terms-modal' i]", "[id*='tos' i]",
            "[id*='legal-modal' i]", "[class*='eula' i]", "[class*='consent-modal' i]",
        ],
        "buttons": [
            "button:has-text('I Accept')", "button:has-text('I Agree')", "button:has-text('Accept')",
            "button:has-text('Agree')", "button:has-text('Accept and Continue')",
            "button:has-text('Agree & Continue')", "button:has-text('Continue')", "button:has-text('OK')",
        ],
        "fallback": "none",
    },
    {
        "name": "app_update", "priority": 13,
        "detect": [
            "[id*='update-prompt' i]", "[id*='upgrade-modal' i]",
            "[class*='version-update' i]", "[class*='new-version' i]", "[class*='release-notes' i]",
        ],
        "buttons": [
            "button:has-text('Update Later')", "button:has-text('Maybe Later')", "button:has-text('Not Now')",
            "button:has-text('Skip')", "button:has-text('Dismiss')", "button:has-text('Close')",
            "button:has-text('Remind Me Later')", "[aria-label='Close']",
        ],
        "fallback": "escape",
    },
    {
        "name": "idle_notification", "priority": 14,
        "detect": [
            "[class*='autosave' i]", "[class*='idle-warning' i]",
            "[class*='saved-banner' i]", "[class*='save-success' i]",
            "[class*='toast-notification' i]", "[class*='snackbar' i]",
            ".MuiSnackbar-root", ".ant-message", ".Toastify__toast",
        ],
        "buttons": [
            "[aria-label='Close']", "[aria-label='Dismiss']", "button.close",
            "button:has-text('OK')", "button:has-text('Dismiss')",
            "[data-bs-dismiss='alert']", ".MuiSnackbar-root button", ".Toastify__close-button",
        ],
        "fallback": "none",
    },
]

_LOADING_SELECTORS = [
    "[class*='loading-overlay' i]", "[id*='loading-overlay' i]",
    "[class*='page-loader' i]", "[id*='page-loader' i]",
    "[class*='global-spinner' i]", "[id*='spinner' i]",
    "[class*='skeleton-loader' i]", "[role='progressbar']",
    "[aria-label='Loading']", "[aria-busy='true']",
    ".pace", "#nprogress", ".nprogress-busy",
    "[class*='app-loading' i]", "[class*='route-loading' i]",
    "[class*='suspense-fallback' i]", "[data-testid*='loading' i]",
]

_CAPTCHA_SELECTORS = [
    "iframe[src*='recaptcha']", "iframe[src*='hcaptcha']", "iframe[src*='turnstile']",
    ".g-recaptcha", ".h-captcha", "#recaptcha", "[class*='recaptcha' i]",
    "iframe[title*='reCAPTCHA' i]", "iframe[title*='hCaptcha' i]", "iframe[title*='challenge' i]",
]

_MAINTENANCE_SELECTORS = [
    "[class*='maintenance' i]", "[id*='maintenance' i]",
    "[class*='downtime' i]", "[class*='error-page' i]",
    "[class*='503' i]", "[class*='under-construction' i]",
]

_GLOBAL_ACCEPT_BUTTONS = [
    ("button:has-text('Accept All Cookies')", "cookie_consent"),
    ("button:has-text('Accept All')", "cookie_consent"),
    ("button:has-text('Accept Cookies')", "cookie_consent"),
    ("button:has-text('Allow All Cookies')", "cookie_consent"),
    ("#onetrust-accept-btn-handler", "cookie_consent"),
    (".cc-accept-all", "cookie_consent"),
]

_QUICK_CHECK_JS = """() => {
    const sels = [
        '[role="dialog"],[role="alertdialog"]',
        '.modal.show,.modal.active,.modal.in',
        '[aria-modal="true"]',
        '[id*="cookie"],[id*="consent"],[id*="gdpr"]',
        '[class*="cookie-banner"],[class*="cookie-notice"]',
        '[id*="newsletter"],[class*="newsletter-popup"]',
        '[id*="welcome"],[class*="onboarding"]',
        '[id*="session-timeout"],[id*="timeout-modal"]',
        '[class*="alert-banner"],[class*="announcement"]',
        '[id*="age-gate"],[class*="age-gate"]',
        '[class*="interstitial"],[id*="interstitial"]',
        '[class*="rate-limit"],[id*="rate-limit"]',
        '[class*="terms-modal"],[class*="eula"]',
        '.MuiSnackbar-root,.Toastify__toast,[class*="snackbar"]',
        '[class*="app-update"],[class*="upgrade-modal"]',
    ];
    for (const s of sels) {
        for (const el of document.querySelectorAll(s)) {
            const r = el.getBoundingClientRect();
            if (r.width > 0 && r.height > 0) {
                const st = window.getComputedStyle(el);
                if (st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity) > 0.05) return true;
            }
        }
    }
    return false;
}"""


def handle_popups(state: AgentState) -> AgentState:
    """LangGraph-style entry point: scan for OS-level and in-page popups and dismiss them."""
    try:
        dismissed = _dismiss_windows_dialogs()
        config = state.get("config", {})
        page = config.get("_playwright_page")
        if page is not None:
            handled, category = dismiss_dom_popups(page)
            if handled:
                dismissed.append({"category": category})
        if dismissed:
            log.info(f"popup_dismissed count={len(dismissed)}")
            state.setdefault("results", []).append({"popup_dismissed": dismissed})
    except Exception as e:
        log.warning(f"popup_handler_error: {e}")
    return state


def _dismiss_windows_dialogs() -> list:
    """Use pywinauto to find and close OS-level modal dialogs (UAC, browser crash boxes, etc.)."""
    dismissed = []
    try:
        import pywinauto
        desktop = pywinauto.Desktop(backend="uia")
        for win in desktop.windows():
            title = win.window_text()
            if any(t.lower() in title.lower() for t in POPUP_WINDOW_TITLES):
                for btn_label in POPUP_BUTTON_LABELS:
                    try:
                        btn = win.child_window(title=btn_label, control_type="Button")
                        if btn.exists(timeout=0.5):
                            btn.click_input()
                            dismissed.append({"title": title, "button": btn_label})
                            log.info(f"popup_closed title={title} button={btn_label}")
                            break
                    except Exception:
                        pass
    except Exception:
        pass
    return dismissed


def setup_native_dialog_handler(page: Any, accept: bool = True) -> None:
    """Register a Playwright dialog listener to auto-handle alert/confirm/prompt/beforeunload.
    Call once right after the page is created, before any navigation."""
    def _on_dialog(dialog: Any) -> None:
        try:
            dialog_type = dialog.type
            if dialog_type == "alert":
                dialog.accept()
            elif dialog_type in ("confirm", "beforeunload"):
                dialog.accept() if accept else dialog.dismiss()
            elif dialog_type == "prompt":
                dialog.accept("")
            else:
                dialog.accept()
        except Exception:
            pass
    try:
        page.on("dialog", _on_dialog)
    except Exception:
        pass


def _quick_popup_visible(page: Any) -> bool:
    try:
        return bool(page.evaluate(_QUICK_CHECK_JS))
    except Exception:
        return False


def _find_container(page: Any, detect_selectors: list) -> Optional[Any]:
    for sel in detect_selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=400):
                return loc
        except Exception:
            continue
    return None


def _try_click(locator_root: Any, button_selector: str) -> bool:
    try:
        btn = locator_root.locator(button_selector).first
        if btn.count() > 0 and btn.is_visible(timeout=300):
            btn.scroll_into_view_if_needed()
            btn.click()
            return True
    except Exception:
        pass
    return False


def dismiss_dom_popups(page: Any, max_rounds: int = 3) -> Tuple[bool, str]:
    """
    Scan the live page against the 14-category popup library and dismiss
    anything blocking, looping up to `max_rounds` times to handle stacked
    popups (e.g. cookie banner behind a welcome modal).

    Returns (was_handled, last_category_handled).
    """
    any_handled = False
    last_category = "none"

    for _round in range(max_rounds):
        if not _quick_popup_visible(page):
            break

        round_handled = False

        for cfg in sorted(_POPUP_LIBRARY, key=lambda c: c["priority"]):
            container = _find_container(page, cfg["detect"])
            if container is None:
                continue

            for btn_sel in cfg["buttons"]:
                if _try_click(container, btn_sel):
                    _stabilize(page)
                    any_handled = True
                    round_handled = True
                    last_category = cfg["name"]
                    log.info(f"popup_dismissed category={cfg['name']} via={btn_sel}")
                    break

            if round_handled:
                break

            if cfg["fallback"] == "escape":
                try:
                    page.keyboard.press("Escape")
                    _stabilize(page)
                    any_handled = True
                    round_handled = True
                    last_category = cfg["name"]
                    log.info(f"popup_dismissed category={cfg['name']} via=Escape")
                    break
                except Exception:
                    pass

        if round_handled:
            continue

        handled_globally = False
        for btn_sel, category in _GLOBAL_ACCEPT_BUTTONS:
            if _try_click(page, btn_sel):
                _stabilize(page)
                any_handled = True
                last_category = category
                handled_globally = True
                log.info(f"popup_dismissed category={category} via=[global] {btn_sel}")
                break
        if not handled_globally:
            break

    return any_handled, last_category


def _stabilize(page: Any, ms: int = 400) -> None:
    try:
        page.wait_for_timeout(ms)
    except Exception:
        pass


def wait_for_loading_complete(page: Any, timeout: int = 30000) -> bool:
    """Wait until all known loading spinners/skeleton screens disappear (never clicks anything)."""
    for sel in _LOADING_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=500):
                loc.wait_for(state="hidden", timeout=timeout)
        except Exception:
            continue
    return True


def detect_captcha(page: Any) -> bool:
    """True if a CAPTCHA widget is currently blocking the page — caller should escalate, not retry blindly."""
    for sel in _CAPTCHA_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=500):
                return True
        except Exception:
            continue
    return False


def detect_maintenance_mode(page: Any) -> bool:
    """True if the page shows a maintenance/503/downtime screen — an environment issue, not an automation bug."""
    for sel in _MAINTENANCE_SELECTORS:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            continue
    try:
        title = page.title().lower()
        if any(k in title for k in ("maintenance", "503", "down for", "unavailable", "coming soon")):
            return True
    except Exception:
        pass
    return False


def detect_popup(screenshot_path: str) -> Dict[str, Any]:
    """Vision-based popup detection (OmniParser) — fallback for popups the DOM-pattern library misses."""
    try:
        from framework.vision.omniparser_client import OmniParserClient
        client = OmniParserClient()
        elements = client.parse_screenshot(screenshot_path)
        popup_elements = [e for e in elements
                          if e.label and any(lbl.lower() in e.label.lower() for lbl in POPUP_BUTTON_LABELS)]
        return {"has_popup": bool(popup_elements), "elements": popup_elements}
    except Exception as e:
        return {"has_popup": False, "error": str(e)}
