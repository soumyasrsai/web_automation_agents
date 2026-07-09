"""Navigation Guard: detects page redirects, session expiry, and auth walls."""
from __future__ import annotations
import re
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.scenario.navguard")

AUTH_WALL_INDICATORS = [
    "sign in", "log in", "login", "please authenticate", "session expired",
    "your session has expired", "unauthorized", "access denied",
    "you must be logged in", "403 forbidden", "401 unauthorized",
]

ERROR_PAGE_INDICATORS = [
    "404 not found", "page not found", "500 internal server error",
    "502 bad gateway", "503 service unavailable", "oops", "something went wrong",
    "unexpected error", "application error",
]

REDIRECT_PATTERNS = [
    r"login\?redirect=",
    r"/auth/signin",
    r"/account/login",
    r"/sso/redirect",
]


class NavigationGuard:
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}

    def check_page_state(self, page) -> Dict[str, Any]:
        """Inspect current Playwright page state and return detected issues."""
        try:
            url = page.url
            title = page.title()
            text = page.inner_text("body")[:2000].lower()

            if self._is_auth_wall(url, text):
                return {"issue": "auth_wall", "url": url, "action": "relogin"}
            if self._is_error_page(text, page.evaluate("() => document.readyState")):
                return {"issue": "error_page", "url": url, "action": "navigate_back"}
            if self._is_redirect(url):
                return {"issue": "unexpected_redirect", "url": url, "action": "handle_redirect"}
            return {"issue": None, "url": url}
        except Exception as e:
            return {"issue": "check_failed", "error": str(e)}

    def check_desktop_state(self, window_title: str, window_text: str = "") -> Dict[str, Any]:
        """Check for session expiry dialogs in desktop apps."""
        combined = (window_title + " " + window_text).lower()
        if any(ind in combined for ind in AUTH_WALL_INDICATORS):
            return {"issue": "session_expired", "action": "relogin"}
        if any(ind in combined for ind in ERROR_PAGE_INDICATORS):
            return {"issue": "error_dialog", "action": "dismiss_and_retry"}
        return {"issue": None}

    def handle_auth_wall(self, page, credentials: Dict[str, str]) -> bool:
        """Attempt re-login after session expiry."""
        try:
            url = page.url
            log.warning("auth_wall_detected", url=url)
            username_sel = "input[type='email'], input[name='username'], input[name='email'], #username"
            password_sel = "input[type='password'], #password"
            el_user = page.query_selector(username_sel)
            el_pass = page.query_selector(password_sel)
            if el_user and el_pass:
                el_user.fill(credentials.get("username", ""))
                el_pass.fill(credentials.get("password", ""))
                page.keyboard.press("Enter")
                page.wait_for_load_state("networkidle", timeout=15000)
                log.info("relogin_attempted")
                return True
            return False
        except Exception as e:
            log.error("relogin_failed", error=str(e))
            return False

    def extract_page_errors(self, page) -> List[str]:
        """Collect JS console errors and network failures from Playwright."""
        errors = []
        try:
            page.on("console", lambda msg: errors.append(f"JS[{msg.type}]: {msg.text}") if msg.type == "error" else None)
            page.on("pageerror", lambda err: errors.append(f"PageError: {err}"))
        except Exception:
            pass
        return errors

    def wait_for_url_change(self, page, original_url: str, timeout: int = 15) -> str:
        """Wait until the page URL changes from original_url."""
        import time
        deadline = time.time() + timeout
        while time.time() < deadline:
            if page.url != original_url:
                return page.url
            time.sleep(0.5)
        return original_url

    def _is_auth_wall(self, url: str, text: str) -> bool:
        if any(re.search(p, url, re.IGNORECASE) for p in REDIRECT_PATTERNS):
            return True
        return any(ind in text for ind in AUTH_WALL_INDICATORS)

    def _is_error_page(self, text: str, ready_state: str) -> bool:
        return any(ind in text for ind in ERROR_PAGE_INDICATORS)

    def _is_redirect(self, url: str) -> bool:
        return any(re.search(p, url, re.IGNORECASE) for p in REDIRECT_PATTERNS)
