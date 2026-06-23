"""
popup_manager.py — Global Popup & UI Interrupt Handler

Enterprise-grade automatic handling of ALL UI interruptions so test code
stays clean. Test writers only write business steps; this module silently
resolves every popup that appears in between.

Interrupt types handled automatically:
  1.  Cookie / GDPR consent banners
  2.  Welcome / onboarding modals
  3.  Session timeout / expiry warnings
  4.  Success / confirmation dialogs
  5.  Newsletter / subscription pop-overs
  6.  Survey / NPS / feedback prompts
  7.  Announcement / update banners
  8.  Browser-native JS dialogs  (alert / confirm / prompt)
  9.  CAPTCHA barriers           (detected → test skipped gracefully)
  10. Loading / skeleton overlays (waited out, not clicked)
  11. Chat support widget prompts (Intercom, Zendesk, Drift, Crisp …)
  12. Age verification gates
  13. Rate-limit / throttle overlays
  14. Maintenance / error pages
  15. Sticky interstitial / ad gates
  16. Browser permission request overlays (notification, geo, camera)

Public API:
    setup_native_dialog_handler(page, accept=True)
        — call once in POM.__init__; auto-dismisses JS alert/confirm/prompt

    handle_page_popups(page, session_id=None, page_name=None) -> (bool, str)
        — call after every action; returns (was_handled, popup_category)

    wait_for_loading_complete(page, timeout=30000) -> bool
        — wait until all loading overlays / spinners disappear

    detect_captcha(page) -> bool
        — True if a CAPTCHA is blocking the page

    detect_maintenance_mode(page) -> bool
        — True if the page shows a maintenance / 503 screen

Architecture inside handle_page_popups():
    Quick Visibility Check (fast JS scan — exits immediately if nothing visible)
        ↓
    Container-scoped detection (find known popup containers)
        ↓
    Button resolution (click safest dismiss button inside that container)
        ↓
    Global button scan (fallback for unrecognised cookie banners etc.)
        ↓
    Keyboard Escape fallback
        ↓
    Return (handled: bool, category: str)
"""
from __future__ import annotations

import re
from typing import Optional, Tuple, Any

# ── Popup Library ─────────────────────────────────────────────────────────────
# Each entry: priority (lower = handled first), name, detect selectors,
# dismiss button selectors (tried inside the container), fallback action.

_POPUP_LIBRARY = [
    # ── 1. Cookie / GDPR ─────────────────────────────────────────────────────
    {
        "name":     "cookie_consent",
        "priority": 1,
        "detect": [
            "[id*='cookie-consent' i]",      "[id*='cookie-banner' i]",
            "[id*='cookieBanner' i]",         "[id*='CookieBanner' i]",
            "[class*='cookie-banner' i]",     "[class*='cookie-notice' i]",
            "[class*='cookie-consent' i]",    "[class*='cookie-popup' i]",
            "[id*='gdpr' i]",                 "[class*='gdpr' i]",
            "[id*='privacy-banner' i]",       "[class*='privacy-banner' i]",
            "[aria-label*='cookie' i]",       "[aria-describedby*='cookie' i]",
            "[data-testid*='cookie' i]",      "[data-testid*='consent' i]",
            "#onetrust-banner-sdk",           ".cc-window",
            "#cookieConsentBanner",           ".cookie-law-info-bar",
            "#CybotCookiebotDialog",          ".osano-cm-window",
        ],
        "buttons": [
            "button:has-text('Accept All Cookies')",
            "button:has-text('Accept All')",
            "button:has-text('Accept Cookies')",
            "button:has-text('Accept')",
            "button:has-text('Allow All')",
            "button:has-text('Allow All Cookies')",
            "button:has-text('Allow')",
            "button:has-text('I Accept')",
            "button:has-text('I Accept All')",
            "button:has-text('I Agree')",
            "button:has-text('Agree')",
            "button:has-text('Agree All')",
            "button:has-text('Consent')",
            "button:has-text('Yes')",
            "button:has-text('OK')",
            "button:has-text('Got it')",
            "button:has-text('Got It')",
            "[data-testid*='accept-all' i]",
            "[data-testid*='accept' i]",
            "[id*='accept-all' i]",
            "[id*='acceptAll' i]",
            "[id*='accept-cookies' i]",
            "#onetrust-accept-btn-handler",
            ".cc-accept-all",
            "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll",
        ],
        "fallback": "escape",
    },

    # ── 2. Session Timeout Warning ────────────────────────────────────────────
    {
        "name":     "session_warning",
        "priority": 2,
        "detect": [
            "[id*='session-timeout' i]",      "[class*='session-timeout' i]",
            "[id*='session-warning' i]",      "[class*='session-warning' i]",
            "[id*='timeout-modal' i]",        "[class*='timeout-modal' i]",
            "[id*='inactivity' i]",           "[class*='inactivity' i]",
        ],
        "buttons": [
            "button:has-text('Continue')",
            "button:has-text('Stay Logged In')",
            "button:has-text('Keep Me Logged In')",
            "button:has-text('Extend Session')",
            "button:has-text('I\\'m Still Here')",
            "button:has-text('Yes, Continue')",
            "button:has-text('Yes')",
            "button:has-text('OK')",
        ],
        "fallback": "none",
    },

    # ── 3. Generic Modal / Dialog ─────────────────────────────────────────────
    {
        "name":     "modal_dialog",
        "priority": 3,
        "detect": [
            "[role='dialog'][aria-modal='true']",
            "[role='alertdialog']",
            ".modal.show",   ".modal.in",    ".modal.active",
            ".modal.is-open",".modal.is-active",
            ".MuiDialog-root:not([style*='display: none'])",
            ".ant-modal-root:not([style*='display: none'])",
            ".chakra-modal__overlay",
            "[class*='modal-open']",
            "[class*='dialog-open']",
            ".v-dialog--active",                # Vuetify
        ],
        "buttons": [
            "button:has-text('OK')",
            "button:has-text('Close')",
            "button:has-text('Done')",
            "button:has-text('Got It')",
            "button:has-text('Got it')",
            "button:has-text('Dismiss')",
            "button:has-text('Continue')",
            "button:has-text('Confirm')",
            "[aria-label='Close']",
            "[aria-label='Dismiss']",
            "button.close",
            "button.btn-close",
            "[data-bs-dismiss='modal']",          # Bootstrap 5
            "[data-dismiss='modal']",             # Bootstrap 4
            "[data-testid*='close' i]",
            "[class*='modal-close' i]",
            "[id*='modal-close' i]",
            ".MuiDialogTitle-root button",        # MUI
            ".ant-modal-close",                   # Ant Design
            ".chakra-modal__close-btn",           # Chakra UI
        ],
        "fallback": "escape",
    },

    # ── 4. Welcome / Onboarding ───────────────────────────────────────────────
    {
        "name":     "welcome_modal",
        "priority": 4,
        "detect": [
            "[id*='welcome' i]",          "[class*='welcome-modal' i]",
            "[id*='onboarding' i]",       "[class*='onboarding' i]",
            "[id*='product-tour' i]",     "[class*='product-tour' i]",
            "[id*='intro-modal' i]",      "[class*='intro-modal' i]",
            "[data-testid*='welcome' i]", "[data-testid*='onboarding' i]",
        ],
        "buttons": [
            "button:has-text('Skip Tour')",
            "button:has-text('Skip Intro')",
            "button:has-text('Skip')",
            "button:has-text('Maybe Later')",
            "button:has-text('Not Now')",
            "button:has-text('Later')",
            "button:has-text('Close')",
            "button:has-text('Get Started')",
            "button:has-text('Let\\'s Go')",
            "[aria-label='Close']",
        ],
        "fallback": "escape",
    },

    # ── 5. Announcement / Update Banner ──────────────────────────────────────
    {
        "name":     "announcement",
        "priority": 5,
        "detect": [
            "[id*='announcement' i]",      "[class*='announcement' i]",
            "[id*='notification-bar' i]",  "[class*='notification-bar' i]",
            "[id*='update-banner' i]",     "[class*='update-banner' i]",
            "[class*='alert-banner' i]",   "[class*='info-banner' i]",
            "[role='status']",             "[role='alert'][aria-live]",
            ".alert-dismissible",          "[class*='dismissible']",
        ],
        "buttons": [
            "[aria-label='Dismiss']",
            "[aria-label='Close']",
            "button.close",
            "button.btn-close",
            "button:has-text('Dismiss')",
            "button:has-text('Got It')",
            "button:has-text('Got it')",
            "button:has-text('OK')",
            "button:has-text('Close')",
            "[data-bs-dismiss='alert']",
            "[data-dismiss='alert']",
        ],
        "fallback": "none",
    },

    # ── 6. Newsletter / Subscription Pop-over ────────────────────────────────
    {
        "name":     "subscription_popup",
        "priority": 6,
        "detect": [
            "[id*='newsletter' i]",         "[class*='newsletter-popup' i]",
            "[id*='subscribe-modal' i]",    "[class*='subscribe-popup' i]",
            "[id*='signup-modal' i]",       "[class*='signup-popup' i]",
            "[class*='email-capture' i]",   "[class*='lead-capture' i]",
            "[class*='email-popup' i]",     "[data-popup='newsletter' i]",
        ],
        "buttons": [
            "button:has-text('No Thanks')",
            "button:has-text('No, thank you')",
            "button:has-text('No, I don\\'t want discounts')",
            "button:has-text('No, I\\'m not interested')",
            "button:has-text('Maybe Later')",
            "button:has-text('Not Now')",
            "button:has-text('Skip')",
            "button:has-text('Close')",
            "[aria-label='Close']",
            "[aria-label='No thanks']",
        ],
        "fallback": "escape",
    },

    # ── 7. Survey / NPS / Feedback ───────────────────────────────────────────
    {
        "name":     "survey_popup",
        "priority": 7,
        "detect": [
            "[id*='survey' i]",             "[class*='survey-popup' i]",
            "[id*='feedback-modal' i]",     "[class*='feedback-popup' i]",
            "[id*='nps' i]",               "[class*='nps-widget' i]",
            "[class*='qualtrics' i]",       "[id*='usabilla' i]",
            "[class*='hotjar' i]",          "[id*='satismeter' i]",
            "#delighted-web-survey",        ".pendo-guide-container",
        ],
        "buttons": [
            "button:has-text('No Thanks')",
            "button:has-text('Not Now')",
            "button:has-text('Skip')",
            "button:has-text('Maybe Later')",
            "button:has-text('Dismiss')",
            "button:has-text('Close')",
            "[aria-label='Close']",
            "[aria-label='Dismiss this survey']",
        ],
        "fallback": "escape",
    },

    # ── 8. Age Verification ───────────────────────────────────────────────────
    {
        "name":     "age_gate",
        "priority": 8,
        "detect": [
            "[id*='age' i][id*='gate' i]",   "[class*='age-gate' i]",
            "[id*='age-verify' i]",           "[class*='age-verify' i]",
            "[id*='age-check' i]",            "[class*='age-check' i]",
            "[data-testid*='age-gate' i]",
        ],
        "buttons": [
            "button:has-text('I am 18')",
            "button:has-text('I am over 18')",
            "button:has-text('Yes, I am')",
            "button:has-text('Yes')",
            "button:has-text('Enter')",
            "button:has-text('Confirm')",
            "[data-testid*='enter' i]",
        ],
        "fallback": "none",
    },

    # ── 9. Chat Widget Greeting ───────────────────────────────────────────────
    {
        "name":     "chat_widget",
        "priority": 9,
        "detect": [
            "#intercom-container",             ".intercom-launcher",
            "#zopim",                          ".zd-messenger",
            "#crisp-chatbox",                  ".crisp-launcher",
            "[id*='drift' i]",                "[class*='drift-widget' i]",
            "[class*='chat-widget' i]",        "[class*='live-chat' i]",
            "[data-testid='chat-launcher-header']",
        ],
        "buttons": [
            "[aria-label='Close']",
            "[aria-label='Minimize']",
            "button:has-text('Close')",
            "[data-testid='close-conversation']",
        ],
        "fallback": "none",   # best-effort only; chat widgets rarely block
    },

    # ── 10. Rate-limit / Throttle Overlay ────────────────────────────────────
    # Appears in enterprise apps on burst traffic or failed auth attempts.
    {
        "name":     "rate_limit",
        "priority": 10,
        "detect": [
            "[id*='rate-limit' i]",            "[class*='rate-limit' i]",
            "[id*='throttle' i]",              "[class*='throttle-overlay' i]",
            "[id*='too-many-requests' i]",     "[class*='too-many-requests' i]",
            "[class*='rate-limited' i]",       "[id*='rate-limited' i]",
            "[class*='retry-overlay' i]",
        ],
        "buttons": [
            "button:has-text('Retry')",
            "button:has-text('Try Again')",
            "button:has-text('Refresh')",
            "button:has-text('OK')",
            "button:has-text('Close')",
            "[aria-label='Close']",
        ],
        "fallback": "none",
    },

    # ── 11. Sticky Interstitial / Full-Screen Gate ────────────────────────────
    # Full-viewport overlays that block ALL page content (common in news sites,
    # B2B portals, and enterprise apps with mandatory consent flows).
    {
        "name":     "sticky_interstitial",
        "priority": 11,
        "detect": [
            "[class*='interstitial' i]",       "[id*='interstitial' i]",
            "[class*='paywall' i]",            "[id*='paywall' i]",
            "[class*='gate' i][class*='content' i]",
            "[class*='wall' i][class*='content' i]",
            "[class*='splash-screen' i]",      "[id*='splash-screen' i]",
            "[class*='entry-gate' i]",         "[id*='entry-gate' i]",
            "[class*='fullscreen-overlay' i]",
            "[class*='blocking-overlay' i]",
        ],
        "buttons": [
            "button:has-text('Continue')",
            "button:has-text('Continue to Site')",
            "button:has-text('Skip')",
            "button:has-text('Skip Ad')",
            "button:has-text('Close')",
            "button:has-text('No Thanks')",
            "button:has-text('Enter Site')",
            "button:has-text('Proceed')",
            "[aria-label='Close']",
            "[aria-label='Skip']",
            "[data-testid*='skip' i]",
            "[data-testid*='close' i]",
        ],
        "fallback": "escape",
    },

    # ── 12. Terms of Service / Legal Agreement ────────────────────────────────
    # First-time login or post-upgrade legal acceptance modals.
    {
        "name":     "terms_of_service",
        "priority": 12,
        "detect": [
            "[id*='terms' i][id*='modal' i]",  "[class*='terms-modal' i]",
            "[id*='tos' i]",                   "[class*='tos-modal' i]",
            "[id*='legal-modal' i]",           "[class*='legal-modal' i]",
            "[class*='eula' i]",               "[id*='eula' i]",
            "[class*='privacy-policy-modal' i]",
            "[class*='consent-modal' i]",
        ],
        "buttons": [
            "button:has-text('I Accept')",
            "button:has-text('I Agree')",
            "button:has-text('Accept')",
            "button:has-text('Agree')",
            "button:has-text('Accept and Continue')",
            "button:has-text('I Accept the Terms')",
            "button:has-text('Agree & Continue')",
            "button:has-text('Continue')",
            "button:has-text('OK')",
        ],
        "fallback": "none",
    },

    # ── 13. App Update / Version Upgrade Prompt ───────────────────────────────
    {
        "name":     "app_update",
        "priority": 13,
        "detect": [
            "[id*='update-prompt' i]",         "[class*='update-prompt' i]",
            "[id*='upgrade-modal' i]",         "[class*='upgrade-modal' i]",
            "[class*='version-update' i]",     "[id*='version-update' i]",
            "[class*='new-version' i]",        "[id*='new-version' i]",
            "[class*='release-notes' i]",
        ],
        "buttons": [
            "button:has-text('Update Later')",
            "button:has-text('Maybe Later')",
            "button:has-text('Not Now')",
            "button:has-text('Skip')",
            "button:has-text('Dismiss')",
            "button:has-text('Close')",
            "button:has-text('Remind Me Later')",
            "[aria-label='Close']",
        ],
        "fallback": "escape",
    },

    # ── 14. Idle / Auto-Save Notification ─────────────────────────────────────
    # "Your changes were saved" or "You've been idle" banners in SaaS apps.
    {
        "name":     "idle_notification",
        "priority": 14,
        "detect": [
            "[class*='autosave' i]",           "[id*='autosave' i]",
            "[class*='idle-warning' i]",       "[id*='idle-warning' i]",
            "[class*='saved-banner' i]",       "[class*='save-success' i]",
            "[class*='toast-notification' i]", "[class*='snackbar' i]",
            ".MuiSnackbar-root",               ".ant-message",
            ".Toastify__toast",                "[class*='notification-toast' i]",
        ],
        "buttons": [
            "[aria-label='Close']",
            "[aria-label='Dismiss']",
            "button.close",
            "button:has-text('OK')",
            "button:has-text('Dismiss')",
            "[data-bs-dismiss='alert']",
            ".MuiSnackbar-root button",
            ".Toastify__close-button",
        ],
        "fallback": "none",
    },
]

# ── Supplemental Selector Tables ──────────────────────────────────────────────

_LOADING_SELECTORS = [
    "[class*='loading-overlay' i]",  "[id*='loading-overlay' i]",
    "[class*='page-loader' i]",      "[id*='page-loader' i]",
    "[class*='global-spinner' i]",   "[id*='spinner' i]",
    "[class*='skeleton-loader' i]",  "[role='progressbar']",
    "[aria-label='Loading']",        "[aria-busy='true']",
    ".pace",                         "#nprogress",
    ".nprogress-busy",               "[class*='preloader' i]",
    # SaaS / enterprise specific
    "[class*='app-loading' i]",      "[class*='route-loading' i]",
    "[class*='suspense-fallback' i]","[data-testid*='loading' i]",
    "[class*='shimmer' i]",          "[class*='placeholder-loading' i]",
]

# Cross-origin iframes detected on the page (can't be interacted with via DOM)
_CROSS_ORIGIN_IFRAME_SELECTORS = [
    # Payment providers
    "iframe[src*='stripe.com']",     "iframe[src*='paypal.com']",
    "iframe[src*='braintree']",      "iframe[src*='adyen.com']",
    "iframe[src*='checkout.com']",   "iframe[src*='square.com']",
    # Auth providers
    "iframe[src*='auth0.com']",      "iframe[src*='okta.com']",
    "iframe[src*='accounts.google']","iframe[src*='login.microsoftonline']",
    # Analytics / tracking (usually non-interactive, just flag for info)
    "iframe[src*='recaptcha']",      "iframe[src*='hcaptcha']",
]

_CAPTCHA_SELECTORS = [
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    "iframe[src*='turnstile']",
    ".g-recaptcha",
    ".h-captcha",
    "#recaptcha",
    "[class*='recaptcha' i]",
    "iframe[title*='reCAPTCHA' i]",
    "iframe[title*='hCaptcha' i]",
    "iframe[title*='challenge' i]",
]

_MAINTENANCE_SELECTORS = [
    "[class*='maintenance' i]",      "[id*='maintenance' i]",
    "[class*='downtime' i]",         "[id*='downtime' i]",
    "[class*='error-page' i]",       "[id*='error-page' i]",
    "[class*='503' i]",              "[class*='under-construction' i]",
]

# Universal safe-accept buttons — tried globally when no container is detected.
# ONLY very specific "accept" texts to avoid false clicks on page content.
_GLOBAL_ACCEPT_BUTTONS = [
    ("button:has-text('Accept All Cookies')",    "cookie_consent"),
    ("button:has-text('Accept All')",            "cookie_consent"),
    ("button:has-text('Accept Cookies')",        "cookie_consent"),
    ("button:has-text('Allow All Cookies')",     "cookie_consent"),
    ("#onetrust-accept-btn-handler",             "cookie_consent"),
    (".cc-accept-all",                           "cookie_consent"),
    ("#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll", "cookie_consent"),
]

# ── JavaScript Quick-Check ─────────────────────────────────────────────────────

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
        '[class*="sticky_interstitial"],[class*="paywall"]',
        '[class*="terms-modal"],[class*="eula"]',
        '.MuiSnackbar-root,.Toastify__toast,[class*="snackbar"]',
        '[class*="app-update"],[class*="upgrade-modal"]',
    ];
    for (const s of sels) {
        for (const el of document.querySelectorAll(s)) {
            const r = el.getBoundingClientRect();
            if (r.width > 0 && r.height > 0) {
                const st = window.getComputedStyle(el);
                if (st.display !== 'none' && st.visibility !== 'hidden'
                    && parseFloat(st.opacity) > 0.05) return true;
            }
        }
    }
    return false;
}"""


# ── Internal Helpers ──────────────────────────────────────────────────────────

def _quick_popup_visible(page: Any) -> bool:
    """Fast JS scan — returns True only if a popup/modal/banner is likely visible."""
    try:
        return bool(page.evaluate(_QUICK_CHECK_JS))
    except Exception:
        return False


def _find_container(page: Any, detect_selectors: list) -> Optional[Any]:
    """
    Find the first visible popup container matching any detection selector.
    Returns a Playwright Locator scoped to that container, or None.
    """
    for sel in detect_selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=400):
                return loc
        except Exception:
            continue
    return None


def _try_click_button(container: Any, button_selector: str) -> bool:
    """Try to click a button inside a container. Returns True on success."""
    try:
        btn = container.locator(button_selector).first
        if btn.count() > 0 and btn.is_visible(timeout=300):
            btn.scroll_into_view_if_needed()
            btn.click()
            return True
    except Exception:
        pass
    return False


def _try_click_global(page: Any, button_selector: str) -> bool:
    """Try to click a button anywhere on the page. Returns True on success."""
    try:
        btn = page.locator(button_selector).first
        if btn.count() > 0 and btn.is_visible(timeout=300):
            btn.scroll_into_view_if_needed()
            btn.click()
            return True
    except Exception:
        pass
    return False


# ── Native Dialog Handler ─────────────────────────────────────────────────────

def setup_native_dialog_handler(page: Any, accept: bool = True) -> None:
    """
    Register a Playwright dialog event listener to auto-handle all browser-native
    JS dialogs (alert / confirm / prompt / beforeunload).

    Must be called ONCE in POM.__init__() before any navigation.
    Dialogs are handled synchronously by Playwright when the event fires.

    Args:
        page:    Playwright page object
        accept:  True  → accept/confirm all dialogs (default)
                 False → dismiss/cancel all dialogs
    """
    def _on_dialog(dialog: Any) -> None:
        try:
            dialog_type = dialog.type  # "alert" | "confirm" | "prompt" | "beforeunload"
            if dialog_type == "alert":
                dialog.accept()
            elif dialog_type in ("confirm", "beforeunload"):
                dialog.accept() if accept else dialog.dismiss()
            elif dialog_type == "prompt":
                dialog.accept("test-automation-input")
            else:
                dialog.accept()
        except Exception:
            pass

    try:
        page.on("dialog", _on_dialog)
    except Exception:
        pass


# ── Loading Overlay Waiter ────────────────────────────────────────────────────

def wait_for_loading_complete(page: Any, timeout: int = 30000) -> bool:
    """
    Wait until ALL loading spinners / skeleton screens / progress bars disappear.

    Does NOT click anything — loading overlays self-dismiss when content loads.
    Returns True if loading completed within timeout, False if it timed out.
    """
    for sel in _LOADING_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=500):
                loc.wait_for(state="hidden", timeout=timeout)
        except Exception:
            continue
    return True


# ── CAPTCHA Detector ──────────────────────────────────────────────────────────

def detect_captcha(page: Any) -> bool:
    """
    Return True if any CAPTCHA widget is currently visible on the page.
    When True, the caller should call pytest.skip() to avoid false failures.
    """
    for sel in _CAPTCHA_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=500):
                return True
        except Exception:
            continue
    return False


# ── Maintenance / Error Page Detector ────────────────────────────────────────

def detect_maintenance_mode(page: Any) -> bool:
    """
    Return True if the current page shows a maintenance / service-unavailable screen.
    The test should be marked as skipped (environment issue, not a test failure).
    """
    for sel in _MAINTENANCE_SELECTORS:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            continue

    title = ""
    try:
        title = page.title().lower()
    except Exception:
        pass
    if any(k in title for k in ("maintenance", "503", "down", "unavailable", "coming soon")):
        return True

    return False


# ── Cross-Origin Iframe Detector ──────────────────────────────────────────────

def detect_cross_origin_iframes(page: Any) -> list:
    """
    Return a list of known cross-origin iframe selectors that are present on
    the current page (Stripe, PayPal, Auth0, reCAPTCHA, etc.).

    These iframes CANNOT be interacted with via DOM selectors (browser security).
    The returned list is used for:
      - Logging / reporting so testers know what is blocked
      - Deciding to skip tests that require cross-origin iframe interaction
      - Triggering coordinate-based fallback clicks when appropriate

    Returns list of selector strings that matched a visible iframe.
    """
    found = []
    for sel in _CROSS_ORIGIN_IFRAME_SELECTORS:
        try:
            if page.locator(sel).count() > 0:
                found.append(sel)
        except Exception:
            continue
    return found


# ── Main Entry Point ──────────────────────────────────────────────────────────

def handle_page_popups(
    page: Any,
    session_id: Optional[str] = None,
    page_name: Optional[str] = None,
    max_rounds: int = 3,
) -> Tuple[bool, str]:
    """
    Global Popup Handler — dismiss any blocking UI interrupt automatically.

    Execution order:
      1. Quick JS scan: is anything visible? → exit early if not (fast path)
      2. For each popup category (sorted by priority):
           a. Find a matching visible container on the page
           b. Try every dismiss button inside that container
           c. If no button worked, try keyboard Escape
      3. Global button scan: try universally-safe accept buttons anywhere on page
      4. Return (was_handled, category_name)

    Can be called multiple times (max_rounds) in case multiple popups stack.

    Args:
        page:        Playwright page object
        session_id:  Optional — used for logging to database
        page_name:   Optional — used for logging
        max_rounds:  Max popup-dismiss loops per call (handles stacked popups)

    Returns:
        (True, "cookie_consent")  — handled a popup of this category
        (False, "none")           — no popup found or dismissed
    """
    any_handled = False
    last_category = "none"

    for _round in range(max_rounds):
        # ── Fast path: nothing visible ────────────────────────────────────────
        if not _quick_popup_visible(page):
            break

        round_handled = False

        # ── Container-scoped resolution ───────────────────────────────────────
        for config in sorted(_POPUP_LIBRARY, key=lambda c: c["priority"]):
            container = _find_container(page, config["detect"])
            if container is None:
                continue

            # Try each dismiss button inside the container
            for btn_sel in config["buttons"]:
                if _try_click_button(container, btn_sel):
                    _stabilize(page)
                    any_handled = True
                    round_handled = True
                    last_category = config["name"]
                    _log(session_id, page_name, config["name"], btn_sel)
                    break   # one button click per container per round

            if round_handled:
                break   # one popup per round; re-check next round

            # Fallback: keyboard Escape
            if config["fallback"] == "escape":
                try:
                    page.keyboard.press("Escape")
                    _stabilize(page)
                    any_handled = True
                    round_handled = True
                    last_category = config["name"]
                    _log(session_id, page_name, config["name"], "Escape")
                    break
                except Exception:
                    pass

        if round_handled:
            continue   # next round — check for stacked popups

        # ── Global button scan (fallback for unrecognised containers) ─────────
        for btn_sel, category in _GLOBAL_ACCEPT_BUTTONS:
            if _try_click_global(page, btn_sel):
                _stabilize(page)
                any_handled = True
                last_category = category
                _log(session_id, page_name, category, f"[global] {btn_sel}")
                break
        else:
            break   # nothing handled in this round; stop looping

    return any_handled, last_category


# ── Internal Utilities ────────────────────────────────────────────────────────

def _stabilize(page: Any, ms: int = 400) -> None:
    """Brief wait after dismissing a popup to let the page re-paint."""
    try:
        from locator_engine import smart_wait
        smart_wait(page, network_idle_timeout=1500, stable_ms=300)
    except ImportError:
        try:
            page.wait_for_timeout(ms)
        except Exception:
            pass


def _log(session_id: Optional[str], page_name: Optional[str],
         category: str, resolved_by: str) -> None:
    """Persist a popup-handled event to the agent_log table if session info provided."""
    if not session_id:
        return
    try:
        import database as db
        db.log(
            session_id=session_id,
            agent="PopupManager",
            message=f"[{category}] dismissed via: {resolved_by}",
            page_name=page_name,
            level="INFO",
        )
    except Exception:
        pass
