"""
tab_manager.py — New Tab / Pop-out Window Handler

Enterprise apps frequently open work in new browser tabs or windows:
  - "Open in New Tab" links (target="_blank")
  - window.open() from JavaScript
  - PDF / report / export viewers
  - OAuth / SSO login popups (Google, Microsoft, Okta, Auth0, GitHub, GitLab)
  - Printer-friendly / download windows

Playwright fires a 'page' event on the browser context whenever a new page
is created — context.expect_page() / context.pages let us intercept and
manage these tabs without any site-specific hardcoding.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any, Callable, Dict, Generator, List, Optional

from framework.utils.logger import get_logger

log = get_logger("agentui.scenario.tabs")


# ── Core: wait for new tab after an action ──────────────────────────────────

def wait_for_new_tab(context: Any, action_fn: Callable, timeout_ms: int = 15000) -> Optional[Any]:
    """
    Execute `action_fn` and return the new Playwright page it opens, regardless
    of whether it came from target="_blank", window.open(), or a redirect.
    Returns None if no new page appears within timeout_ms.
    """
    try:
        with context.expect_page(timeout=timeout_ms) as page_info:
            action_fn()
        new_page = page_info.value
        try:
            new_page.wait_for_load_state("domcontentloaded", timeout=20000)
        except Exception:
            pass
        return new_page
    except Exception as e:
        log.debug(f"wait_for_new_tab: no new tab opened ({e})")
        return None


@contextlib.contextmanager
def new_tab_context(
    context: Any, original_page: Any, action_fn: Callable,
    close_after: bool = True, timeout_ms: int = 15000,
) -> Generator[Optional[Any], None, None]:
    """Open a new tab via action_fn, yield it, then optionally close it and refocus original_page."""
    new_page = wait_for_new_tab(context, action_fn, timeout_ms)
    try:
        yield new_page
    finally:
        if new_page is not None and close_after:
            try:
                if not new_page.is_closed():
                    new_page.close()
            except Exception:
                pass
        try:
            original_page.bring_to_front()
        except Exception:
            pass


# ── Tab list utilities ───────────────────────────────────────────────────────

def get_all_tabs(context: Any) -> List[Any]:
    try:
        return list(context.pages)
    except Exception:
        return []


def count_tabs(context: Any) -> int:
    return len(get_all_tabs(context))


def switch_to_tab(context: Any, index: int) -> Optional[Any]:
    tabs = get_all_tabs(context)
    if not tabs or index >= len(tabs):
        return None
    tab = tabs[index]
    try:
        tab.bring_to_front()
    except Exception:
        pass
    return tab


def switch_to_newest_tab(context: Any) -> Optional[Any]:
    """Switch to the most recently opened tab in this browser context."""
    tabs = get_all_tabs(context)
    if not tabs:
        return None
    tab = tabs[-1]
    try:
        tab.bring_to_front()
    except Exception:
        pass
    return tab


def switch_to_tab_by_title(context: Any, title_fragment: str) -> Optional[Any]:
    for tab in get_all_tabs(context):
        try:
            if title_fragment.lower() in tab.title().lower():
                tab.bring_to_front()
                return tab
        except Exception:
            continue
    return None


def switch_to_tab_by_url(context: Any, url_fragment: str) -> Optional[Any]:
    for tab in get_all_tabs(context):
        try:
            if url_fragment.lower() in tab.url.lower():
                tab.bring_to_front()
                return tab
        except Exception:
            continue
    return None


def close_tab(tab_page: Any, return_to: Optional[Any] = None) -> bool:
    try:
        if not tab_page.is_closed():
            tab_page.close()
        if return_to is not None:
            try:
                return_to.bring_to_front()
            except Exception:
                pass
        return True
    except Exception:
        return False


def close_all_extra_tabs(context: Any, keep_page: Any) -> int:
    """Close every tab except keep_page. Returns the number of tabs closed."""
    closed = 0
    for tab in get_all_tabs(context):
        if tab is not keep_page:
            try:
                if not tab.is_closed():
                    tab.close()
                    closed += 1
            except Exception:
                continue
    try:
        keep_page.bring_to_front()
    except Exception:
        pass
    return closed


def get_tab_info(context: Any) -> List[dict]:
    info = []
    for i, page in enumerate(get_all_tabs(context)):
        try:
            info.append({"index": i, "url": page.url, "title": page.title(), "closed": page.is_closed()})
        except Exception:
            info.append({"index": i, "url": "?", "title": "?", "closed": True})
    return info


# ── OAuth / SSO popup handler ────────────────────────────────────────────────
# Works against the *shape* of standard OAuth forms (Google, Microsoft, Okta,
# Auth0, GitHub, GitLab, ...) via generic field/button heuristics — never a
# hardcoded selector for a specific provider or site.

_OAUTH_USERNAME_SELS = [
    "input[type='email']",
    "input[type='text'][name*='user' i]", "input[type='text'][id*='user' i]",
    "input[type='text'][id*='email' i]", "input[type='text'][name*='email' i]",
    "input[placeholder*='email' i]", "input[placeholder*='username' i]",
    "#username", "#email", "#identifier",
    "[name='username']", "[name='email']", "[name='identifier']",
    "[autocomplete='username']", "[autocomplete='email']",
]

_OAUTH_PASSWORD_SELS = [
    "input[type='password']", "#password", "[name='password']",
    "input[placeholder*='password' i]", "[autocomplete='current-password']",
]

_OAUTH_NEXT_SELS = [
    "button:has-text('Next')", "button:has-text('Continue')",
    "button[type='submit']", "input[type='submit']",
]

_OAUTH_SUBMIT_SELS = [
    "button:has-text('Sign in')", "button:has-text('Log in')", "button:has-text('Login')",
    "button:has-text('Sign In')", "button:has-text('Continue')", "button:has-text('Next')",
    "button[type='submit']", "input[type='submit']",
]


def handle_oauth_popup(
    context: Any,
    original_page: Any,
    trigger_fn: Callable,
    credentials: Dict[str, str],
    timeout_ms: int = 20000,
) -> bool:
    """
    Handle an OAuth/SSO login popup end-to-end:
      1. Call trigger_fn() (e.g. click "Sign in with Google")
      2. Wait for the popup window to open
      3. Fill username/email -> click Next if the form is split -> fill password -> submit
      4. Wait for the popup to close (provider redirects back to the app)
      5. Restore focus to original_page

    `credentials` must come from the workflow's credential vault at runtime
    (never hardcoded) — expected keys: "username" (or "email") and "password".

    Returns True if a login form was found and filled, False if no popup
    appeared or no recognizable username field was found.
    """
    oauth_page = wait_for_new_tab(context, trigger_fn, timeout_ms)
    if oauth_page is None:
        return False

    try:
        oauth_page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass

    username = credentials.get("username") or credentials.get("email", "")
    password = credentials.get("password", "")
    filled_user = False

    for sel in _OAUTH_USERNAME_SELS:
        try:
            loc = oauth_page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=2000):
                loc.clear()
                loc.fill(username)
                filled_user = True
                break
        except Exception:
            continue

    for sel in _OAUTH_NEXT_SELS:
        try:
            btn = oauth_page.locator(sel).first
            if btn.count() > 0 and btn.is_visible(timeout=1500):
                btn_text = btn.inner_text().strip().lower()
                if btn_text in ("next", "continue"):
                    btn.click()
                    try:
                        oauth_page.wait_for_load_state("networkidle", timeout=5000)
                    except Exception:
                        oauth_page.wait_for_timeout(1200)
                    break
        except Exception:
            continue

    for sel in _OAUTH_PASSWORD_SELS:
        try:
            loc = oauth_page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=3000):
                loc.clear()
                loc.fill(password)
                break
        except Exception:
            continue

    for sel in _OAUTH_SUBMIT_SELS:
        try:
            btn = oauth_page.locator(sel).first
            if btn.count() > 0 and btn.is_visible(timeout=2000):
                btn.click()
                break
        except Exception:
            continue

    try:
        oauth_page.wait_for_event("close", timeout=20000)
    except Exception:
        try:
            if not oauth_page.is_closed():
                oauth_page.close()
        except Exception:
            pass

    try:
        original_page.bring_to_front()
        original_page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass

    return filled_user


# ── Print / download handling ────────────────────────────────────────────────

def handle_print_dialog(page: Any) -> None:
    """Suppress the native browser print dialog by making window.print() a no-op."""
    try:
        page.add_init_script("window.print = function() {};")
    except Exception:
        pass
    try:
        page.evaluate("window.print = function() {};")
    except Exception:
        pass


def setup_print_suppression(context: Any) -> None:
    """Suppress print dialogs across every page opened in this browser context."""
    try:
        context.add_init_script("window.print = function() {};")
    except Exception:
        pass


def handle_download(
    context: Any, page: Any, action_fn: Callable,
    save_dir: Optional[str] = None, timeout_ms: int = 30000,
) -> Optional[str]:
    """Trigger a download via action_fn and save it, bypassing the native save dialog."""
    if save_dir is None:
        save_dir = str(Path("output") / "downloads")
    os.makedirs(save_dir, exist_ok=True)
    try:
        with page.expect_download(timeout=timeout_ms) as download_info:
            action_fn()
        download = download_info.value
        suggested = download.suggested_filename or "download"
        save_path = str(Path(save_dir) / suggested)
        download.save_as(save_path)
        return save_path
    except Exception as e:
        log.debug(f"handle_download failed: {e}")
        return None


def interact_in_new_tab(
    context: Any, original_page: Any, trigger_fn: Callable, interaction_fn: Callable,
    close_after: bool = True, timeout_ms: int = 15000,
) -> bool:
    """Trigger an action that opens a new tab, run interaction_fn(tab), then optionally close it."""
    new_page = wait_for_new_tab(context, trigger_fn, timeout_ms)
    if new_page is None:
        return False
    result = False
    try:
        result = bool(interaction_fn(new_page))
    except Exception:
        result = False
    finally:
        if close_after:
            try:
                if not new_page.is_closed():
                    new_page.close()
            except Exception:
                pass
        try:
            original_page.bring_to_front()
        except Exception:
            pass
    return result
