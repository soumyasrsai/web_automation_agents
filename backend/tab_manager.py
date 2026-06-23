"""
tab_manager.py — New Tab / Pop-out Window Handler

Enterprise apps frequently open work in new browser tabs or windows:
  • "Open in New Tab" links       (target="_blank")
  • window.open() from JavaScript
  • PDF / report / export viewers
  • OAuth / SSO login popups       (Google, Microsoft, Okta, Auth0)
  • Printer-friendly / download windows
  • Help / documentation overlays

Playwright fires a 'page' event on the browser context whenever any new
page is created — this module hooks that event to intercept and manage tabs.

Public API:
  wait_for_new_tab(context, action_fn, timeout_ms)  → Page | None
  new_tab_context(ctx, page, action_fn, close_after) → contextmanager → Page
  get_all_tabs(context)                              → list[Page]
  switch_to_tab(context, index)                      → Page | None
  switch_to_newest_tab(context)                      → Page | None
  close_tab(tab_page, return_to)                     → bool
  count_tabs(context)                                → int
  handle_oauth_popup(ctx, page, trigger_fn, creds)   → bool
  handle_print_dialog(page)                          → None
  handle_download(context, action_fn, save_dir)      → str | None
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any, Callable, Generator, List, Optional


# ── Core: wait for new tab after an action ─────────────────────────────────────

def wait_for_new_tab(
    context: Any,
    action_fn: Callable,
    timeout_ms: int = 15000,
) -> Optional[Any]:
    """
    Execute *action_fn* and return the new Playwright page that opens as a result.

    Uses context.expect_page() which resolves the moment any new page is created
    inside the same browser context (regardless of target="_blank", window.open,
    or programmatic redirects).

    Args:
        context:    Playwright browser context
        action_fn:  Callable() — the action that triggers the new tab,
                    e.g. lambda: page.click('[target="_blank"]')
        timeout_ms: Max milliseconds to wait for the new tab to appear

    Returns the new Page object, or None if no tab was opened in time.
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
    except Exception:
        return None


# ── Context manager: clean new-tab flows ──────────────────────────────────────

@contextlib.contextmanager
def new_tab_context(
    context: Any,
    original_page: Any,
    action_fn: Callable,
    close_after: bool = True,
    timeout_ms: int = 15000,
) -> Generator[Optional[Any], None, None]:
    """
    Context manager for safe new-tab interaction.

    Opens a new tab via action_fn, yields the new Page object for interaction,
    then optionally closes the tab and restores focus to original_page.

    Usage:
        with new_tab_context(ctx, page, lambda: page.click('#open-report')) as tab:
            if tab:
                tab.wait_for_load_state('networkidle')
                assert 'Report' in tab.title()
        # After block: tab closed, original_page is in focus

    Yields None if action_fn did not open a new tab (stayed on same page).
    """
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


# ── Tab list utilities ─────────────────────────────────────────────────────────

def get_all_tabs(context: Any) -> List[Any]:
    """
    Return all currently open Playwright pages in the browser context.
    Index 0 is always the original (first) page.
    """
    try:
        return list(context.pages)
    except Exception:
        return []


def count_tabs(context: Any) -> int:
    """Return the number of currently open tabs."""
    return len(get_all_tabs(context))


def switch_to_tab(context: Any, index: int) -> Optional[Any]:
    """
    Switch to the tab at the given index and bring it to the front.
    Returns the Playwright page, or None if index is out of range.
    """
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
    """Switch to the most recently opened tab."""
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
    """
    Find and switch to a tab whose title contains title_fragment (case-insensitive).
    Returns the matching page, or None if not found.
    """
    for tab in get_all_tabs(context):
        try:
            if title_fragment.lower() in tab.title().lower():
                tab.bring_to_front()
                return tab
        except Exception:
            continue
    return None


def switch_to_tab_by_url(context: Any, url_fragment: str) -> Optional[Any]:
    """
    Find and switch to a tab whose URL contains url_fragment (case-insensitive).
    """
    for tab in get_all_tabs(context):
        try:
            if url_fragment.lower() in tab.url.lower():
                tab.bring_to_front()
                return tab
        except Exception:
            continue
    return None


def close_tab(tab_page: Any, return_to: Optional[Any] = None) -> bool:
    """
    Close a tab and optionally re-focus another page.
    Returns True on success, False on error.
    """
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
    """
    Close all tabs except keep_page. Returns the count of closed tabs.
    Useful for cleanup after tests that open many new windows.
    """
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


# ── OAuth / SSO popup handler ──────────────────────────────────────────────────

_OAUTH_USERNAME_SELS = [
    "input[type='email']",
    "input[type='text'][name*='user' i]",
    "input[type='text'][id*='user' i]",
    "input[type='text'][id*='email' i]",
    "input[type='text'][name*='email' i]",
    "input[placeholder*='email' i]",
    "input[placeholder*='username' i]",
    "#username", "#email", "#identifier",
    "[name='username']", "[name='email']", "[name='identifier']",
    "[autocomplete='username']", "[autocomplete='email']",
]

_OAUTH_PASSWORD_SELS = [
    "input[type='password']",
    "#password", "[name='password']",
    "input[placeholder*='password' i]",
    "[autocomplete='current-password']",
]

_OAUTH_NEXT_SELS = [
    "button:has-text('Next')",
    "button:has-text('Continue')",
    "button[type='submit']",
    "input[type='submit']",
]

_OAUTH_SUBMIT_SELS = [
    "button:has-text('Sign in')",
    "button:has-text('Log in')",
    "button:has-text('Login')",
    "button:has-text('Sign In')",
    "button:has-text('Continue')",
    "button:has-text('Next')",
    "button[type='submit']",
    "input[type='submit']",
]


def handle_oauth_popup(
    context: Any,
    original_page: Any,
    trigger_fn: Callable,
    credentials: dict,
    timeout_ms: int = 20000,
) -> bool:
    """
    Handle OAuth / SSO login popups that open in a new window.

    Flow:
      1. Call trigger_fn() (e.g. click "Sign in with Google")
      2. Wait for new OAuth window to open
      3. Fill username/email → click Next (if split form) → fill password → submit
      4. Wait for OAuth window to close (provider redirects back to app)
      5. Restore focus to original_page

    Handles single-page and two-step (email then password) OAuth forms.
    Works with: Google, Microsoft, Okta, Auth0, GitHub, GitLab, and any
    standard OAuth provider.

    Returns True if login form was interacted with, False if no popup appeared.
    """
    oauth_page = wait_for_new_tab(context, trigger_fn, timeout_ms)
    if oauth_page is None:
        return False

    try:
        oauth_page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass

    username = credentials.get("username", credentials.get("email", ""))
    password = credentials.get("password", "")
    filled_user = False

    # Fill username / email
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

    # Click "Next" if form is split (email step → password step)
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

    # Fill password (now visible after "Next" or on single-page form)
    for sel in _OAUTH_PASSWORD_SELS:
        try:
            loc = oauth_page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=3000):
                loc.clear()
                loc.fill(password)
                break
        except Exception:
            continue

    # Submit
    for sel in _OAUTH_SUBMIT_SELS:
        try:
            btn = oauth_page.locator(sel).first
            if btn.count() > 0 and btn.is_visible(timeout=2000):
                btn.click()
                break
        except Exception:
            continue

    # Wait for OAuth window to close (success: provider redirects back)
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


# ── Print dialog handler ───────────────────────────────────────────────────────

def handle_print_dialog(page: Any) -> None:
    """
    Suppress browser print dialogs by overriding window.print().

    Must be called BEFORE the action that triggers print.
    The browser's native print dialog cannot be dismissed via DOM manipulation
    or Playwright's dialog handler — it must be prevented at the JS level.

    After calling this, window.print() becomes a no-op silently.
    """
    try:
        page.add_init_script("window.print = function() { console.log('[print suppressed by automation]'); };")
    except Exception:
        pass

    # Also try to override it on the current page if init_script is too late
    try:
        page.evaluate("window.print = function() { console.log('[print suppressed]'); };")
    except Exception:
        pass


def setup_print_suppression(context: Any) -> None:
    """
    Suppress print dialogs across ALL pages in a browser context.
    Call this once when setting up the browser context.
    """
    try:
        context.add_init_script(
            "window.print = function() { console.log('[automation: print suppressed]'); };"
        )
    except Exception:
        pass


# ── Download handler ───────────────────────────────────────────────────────────

def handle_download(
    context: Any,
    page: Any,
    action_fn: Callable,
    save_dir: Optional[str] = None,
    timeout_ms: int = 30000,
) -> Optional[str]:
    """
    Trigger a download action and save the file automatically.

    Uses Playwright's page.expect_download() to intercept the browser
    download event before it shows a native save dialog.

    Args:
        context:    Browser context (used only for accept_downloads setup)
        page:       Current Playwright page
        action_fn:  Callable that triggers the download
                    e.g. lambda: page.click('#download-report-btn')
        save_dir:   Directory to save the file; defaults to output/downloads/
        timeout_ms: Max time to wait for download to start

    Returns the absolute path of the saved file, or None on failure.
    """
    if save_dir is None:
        save_dir = str(Path(__file__).parent / "output" / "downloads")
    os.makedirs(save_dir, exist_ok=True)

    try:
        with page.expect_download(timeout=timeout_ms) as download_info:
            action_fn()
        download = download_info.value
        suggested = download.suggested_filename or "download"
        save_path = str(Path(save_dir) / suggested)
        download.save_as(save_path)
        return save_path
    except Exception:
        return None


def setup_auto_download(context: Any, save_dir: Optional[str] = None) -> str:
    """
    Configure the browser context to automatically accept all downloads.
    Returns the download directory path.

    Note: This should be set at context creation time via:
        browser.new_context(accept_downloads=True)
    This function is a post-hoc fallback; prefer context-level setup.
    """
    if save_dir is None:
        save_dir = str(Path(__file__).parent / "output" / "downloads")
    os.makedirs(save_dir, exist_ok=True)
    return save_dir


# ── Popup-triggered new-tab interaction ───────────────────────────────────────

def interact_in_new_tab(
    context: Any,
    original_page: Any,
    trigger_fn: Callable,
    interaction_fn: Callable,
    close_after: bool = True,
    timeout_ms: int = 15000,
) -> bool:
    """
    Generic helper: trigger an action → interact with the new tab → optionally close it.

    Args:
        trigger_fn:     Opens a new tab (e.g. page.click('#view-pdf'))
        interaction_fn: Receives the new tab page, performs actions, returns bool
                        e.g. lambda tab: tab.wait_for_selector('.pdf-viewer')

    Returns the result of interaction_fn, or False if no tab opened.
    """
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


# ── Frame/tab info utilities ───────────────────────────────────────────────────

def get_tab_info(context: Any) -> List[dict]:
    """
    Return a list of dicts with info about every open tab.
    Useful for diagnostics and session state logging.
    """
    info = []
    for i, page in enumerate(get_all_tabs(context)):
        try:
            info.append({
                "index":  i,
                "url":    page.url,
                "title":  page.title(),
                "closed": page.is_closed(),
            })
        except Exception:
            info.append({"index": i, "url": "?", "title": "?", "closed": True})
    return info
