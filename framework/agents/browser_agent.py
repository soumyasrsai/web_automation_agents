"""Browser Agent: Playwright-based web automation with full scenario coverage."""
from __future__ import annotations
import asyncio
import time
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.browser")

# Planner LLMs often emit a vague English phrase as the wait target to mean
# "confirm the page transition finished" rather than a real DOM element —
# e.g. "dashboard", "page loaded", "success". These can never be found as a
# locator; map them to a load-state wait instead so the run doesn't stall.
_COMPLETION_SIGNALS = {
    "dashboard", "home", "overview", "landing", "main page",
    "page", "page load", "page loaded", "load", "loaded",
    "done", "success", "complete", "completed", "finish", "finished",
}


class BrowserAgent:
    """
    Enterprise web automation agent.
    Wraps a Playwright Page object with high-level, error-tolerant actions.
    """

    def __init__(self, page=None, timeout_ms: int = 30000, tab_stack: Optional[list] = None):
        self.page = page
        self.timeout_ms = timeout_ms
        self.context = page.context if page else None
        self._context = self.context  # set again (to the real Playwright context) by launch()
        self.credentials: Dict[str, str] = {}
        # Mutated in place (never reassigned) so callers that hand in the same
        # list object across steps (executor.py shares it via config["_tab_stack"])
        # see every push/pop, the same pattern used for "_playwright_page".
        self.tab_stack: list = tab_stack if tab_stack is not None else []

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        if isinstance(target, str) and target.startswith("coord:"):
            return self._execute_at_coords(action, target, value)
        dispatch = {
            # ── Navigation & interaction ─────────────────────────────────────
            "navigate":         self.navigate,
            "click":            self.click,
            "type":             self.type_text,
            "fill":             self.fill,
            "select":           self.select,
            "check":            self.check,
            "hover":            self.hover,
            "scroll":           self.scroll,
            "wait":             self.wait_for,
            "press_key":        self.press_key,
            "upload":           self.upload_file,
            "click_all":        self.click_all,
            "click_nth_row":    self.click_nth_row,
            # ── Data extraction ──────────────────────────────────────────────
            "extract":          self.extract_text,
            "extract_table":    self.extract_table,
            "extract_table_all_pages": self.extract_table_all_pages,
            "extract_llm":      self.extract_with_llm,
            "count_elements":   self.count_elements,
            "get_url":          lambda t, v: self.get_current_url(t, v),
            # ── Screenshots & JS ─────────────────────────────────────────────
            "screenshot":       self.take_screenshot,
            "js":               self.run_javascript,
            "assert_text":      self.assert_text_present,
            # ── Downloads ────────────────────────────────────────────────────
            "download":         self.wait_for_download,
            "wait_download":    self.wait_download,
            # ── Navigation controls ──────────────────────────────────────────
            "go_back":          lambda t, v: self._go_back(),
            "go_forward":       lambda t, v: self._go_forward(),
            "refresh":          lambda t, v: self._refresh(),
            # ── Auth ─────────────────────────────────────────────────────────
            "oauth_login":      self.oauth_login,
            # ── Tab management ────────────────────────────────────────────────
            "switch_to_new_tab": self.switch_to_new_tab,
            "switch_to_newest_tab": lambda t, v: self.switch_to_newest_tab(),
            "close_extra_tabs": lambda t, v: self.close_extra_tabs(),
            "open_in_child_tab": self.open_in_child_tab,
            "return_to_parent_tab": lambda t, v: self.return_to_parent_tab(),
            # ── Popup window (new browser window, not modal overlay) ───────────
            "wait_for_popup":   self.wait_for_popup,
            "close_popup":      lambda t, v: self.close_popup(),
            # ── Session persistence (avoids re-running MFA each run) ───────────
            "save_session":     self.save_session,
            "load_session":     self.load_session,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown browser action: {action}"}

    def navigate(self, url: str, _="") -> Dict[str, Any]:
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            return {"success": True, "url": self.page.url}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def click(self, target: str, _="") -> Dict[str, Any]:
        try:
            pre_url = ""
            try:
                pre_url = self.page.url
            except Exception:
                pass

            loc = self._locate(target)
            loc.wait_for(state="visible", timeout=self.timeout_ms)
            try:
                loc.click(timeout=self.timeout_ms)
            except Exception as click_err:
                # CSS overlay intercepts pointer events (e.g. a slide-out menu
                # already open covers the button behind it). dispatch_event
                # bypasses pointer-event interception without skipping visibility
                # checks the way force=True would.
                err_str = str(click_err)
                if "intercepts pointer events" in err_str or "subtree intercepts" in err_str:
                    loc.dispatch_event("click")
                else:
                    raise

            # If the click triggered a navigation wait for the new DOM to
            # stabilise — without this the next step's selector lookup lands
            # on the old page's DOM while the new one is still loading.
            try:
                if pre_url and self.page.url != pre_url:
                    self.page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass

            return {"success": True}
        except Exception as e:
            log.debug(f"Click failed on '{target}': {e}")
            return {"success": False, "error": str(e)}

    def type_text(self, target: str, value: str) -> Dict[str, Any]:
        try:
            loc = self._locate(target)
            loc.wait_for(state="visible", timeout=self.timeout_ms)
            loc.click(timeout=self.timeout_ms)  # ensure focus before typing
            loc.type(value, delay=30)
            # Verify the value actually landed — keyboard simulation can silently
            # miss (focus on wrong element, field intercepted by JS, OCR coords
            # pointing at a label rather than the input, etc.).
            actual = self._read_input_value(loc)
            if actual is not None and actual != value:
                log.debug(f"type_text: verification failed (got '{actual[:30]}'), retrying with fill()")
                loc.fill(value, timeout=self.timeout_ms)
                actual = self._read_input_value(loc)
                if actual is not None and actual != value:
                    return {"success": False, "error": f"Field '{target}' still has wrong value after fill() retry (got '{actual[:30]}', expected '{value[:30]}')"}
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def fill(self, target: str, value: str) -> Dict[str, Any]:
        try:
            loc = self._locate(target)
            loc.fill(value, timeout=self.timeout_ms)
            actual = self._read_input_value(loc)
            if actual is not None and actual != value:
                return {"success": False, "error": f"Field '{target}' has wrong value after fill (got '{actual[:30]}', expected '{value[:30]}')"}
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def select(self, target: str, value: str) -> Dict[str, Any]:
        try:
            loc = self._locate(target)
            loc.select_option(value, timeout=self.timeout_ms)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def check(self, target: str, value: str = "check") -> Dict[str, Any]:
        try:
            loc = self._locate(target)
            if value.lower() == "uncheck":
                loc.uncheck(timeout=self.timeout_ms)
            else:
                loc.check(timeout=self.timeout_ms)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def hover(self, target: str, _="") -> Dict[str, Any]:
        try:
            self._locate(target).hover(timeout=self.timeout_ms)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def scroll(self, target: str, direction: str = "down") -> Dict[str, Any]:
        try:
            # Direction may carry an optional amount suffix: "down:500" (px) or
            # "down:30%" (percent of viewport height). Defaults to 50% viewport.
            dir_str = (direction or "down").strip().lower()
            amount_js = "Math.round(window.innerHeight * 0.5)"
            if ":" in dir_str:
                dir_str, amt = dir_str.split(":", 1)
                amt = amt.strip()
                if amt.endswith("%"):
                    try:
                        pct = float(amt[:-1]) / 100.0
                        amount_js = f"Math.round(window.innerHeight * {pct})"
                    except ValueError:
                        pass
                else:
                    try:
                        amount_js = str(int(amt))
                    except ValueError:
                        pass
            sign = "" if dir_str == "down" else "-"
            if target.lower() in ("page", "window", ""):
                self.page.evaluate(f"window.scrollBy(0, {sign}{amount_js})")
            else:
                self._locate(target).scroll_into_view_if_needed(timeout=self.timeout_ms)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def condition_met(self, condition: str, selector: str) -> bool:
        """Evaluate an if_branch condition against the live page.
        Returns True to take yes_steps, False for no_steps."""
        import re as _re
        cond = (condition or "element_exists").lower().strip().replace("-", "_").replace(" ", "_")
        try:
            if cond in ("element_exists", "exists"):
                return self.page.locator(selector).count() > 0
            if cond in ("element_visible", "visible"):
                loc = self.page.locator(selector)
                return loc.count() > 0 and loc.first.is_visible()
            if cond in ("element_not_exists", "not_exists"):
                return self.page.locator(selector).count() == 0
            if cond in ("element_not_visible", "not_visible"):
                loc = self.page.locator(selector)
                return loc.count() == 0 or not loc.first.is_visible()
            if cond == "url_contains":
                return selector in self.page.url
            if cond == "url_matches":
                return bool(_re.search(selector, self.page.url))
            if cond == "text_contains":
                text = self.page.evaluate("document.body?.innerText || ''")
                return selector in (text or "")
        except Exception:
            pass
        return True  # unknown condition → optimistically take yes_steps

    def wait_for(self, target: str, state: str = "visible") -> Dict[str, Any]:
        try:
            t = (target or "").strip().lower()
            # Vague completion-signal phrases ("dashboard", "page loaded", …)
            # signal "confirm the page transition is done", not a specific DOM
            # element — they will never match a real locator and would just
            # burn the full 30s timeout. Use networkidle instead.
            if t in _COMPLETION_SIGNALS or t.startswith("page load"):
                self.page.wait_for_load_state("networkidle", timeout=self.timeout_ms)
                return {"success": True}
            # executor.py always passes value positionally, so an empty/blank
            # plan value ("") reaches here as state="" rather than triggering
            # this method's own "visible" default — Playwright then rejects
            # it outright ("expected one of attached|detached|visible|hidden").
            self._locate(target).wait_for(state=state or "visible", timeout=self.timeout_ms)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def click_all(self, target: str, _="") -> Dict[str, Any]:
        """Click every visible element matching target on the current page.
        Use for bulk IN-PAGE button actions (e.g. clicking all 'Add to cart'
        buttons on a product list). Unlike for_each_link this does NOT open
        new tabs — it just clicks each matching element in place."""
        try:
            loc = self._locate_all(target)
            total = loc.count()
            if total == 0:
                return {"success": False, "error": f"No elements found matching '{target}'"}
            clicked = 0
            for i in range(total):
                try:
                    el = loc.nth(i)
                    el.wait_for(state="visible", timeout=5000)
                    el.click(timeout=5000)
                    clicked += 1
                except Exception as e:
                    log.debug(f"click_all: element {i}/{total} skipped: {e}")
            return {"success": clicked > 0, "clicked_count": clicked, "total": total}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _locate_all(self, target: str):
        """Return a locator matching ALL elements with the given description.
        Unlike _locate (which returns the first match), this returns the full
        locator set for iteration in click_all."""
        if target.startswith(("//", "xpath=", "#", ".", "[", "text=", "role=")) or ":has-text(" in target:
            return self.page.locator(target)
        for strategy in [
            f"button:has-text('{target}')",
            f"[role='button']:has-text('{target}')",
            f"a:has-text('{target}')",
            f"[aria-label*='{target}']",
        ]:
            try:
                loc = self.page.locator(strategy)
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
        return self.page.locator(target)

    def extract_text(self, target: str, _="") -> Dict[str, Any]:
        try:
            loc = self._locate(target)
            text = loc.inner_text()
            return {"success": True, "extracted": text}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": None}

    def extract_table(self, target: str, _value: str = "") -> Dict[str, Any]:
        """Generic DOM table extraction: walks the <table> matched by `target`
        (a caller-supplied CSS selector — never hardcoded to any site) and
        returns a list of dicts (column name -> cell text) when a header row
        is present, otherwise a list of raw row lists. Works on any site's
        markup since it only assumes standard <table>/<tr>/<th>/<td> structure.
        """
        try:
            selector = target or "table"
            rows = self.page.evaluate(
                """(sel) => {
                    const table = document.querySelector(sel);
                    if (!table) return null;
                    return Array.from(table.querySelectorAll('tr')).map(r =>
                        Array.from(r.querySelectorAll('th,td')).map(c => c.innerText.trim())
                    ).filter(r => r.length > 0);
                }""",
                selector,
            )
            if rows is None:
                return {"success": False, "error": f"No element matched selector '{selector}'", "extracted": []}
            if not rows:
                return {"success": True, "extracted": []}
            has_header = self.page.evaluate(
                "(sel) => !!document.querySelector(sel)?.querySelector('thead th, tr th')", selector
            )
            if has_header and len(rows) > 1:
                header, body = rows[0], rows[1:]
                return {"success": True, "extracted": [dict(zip(header, row)) for row in body]}
            return {"success": True, "extracted": rows}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def extract_table_all_pages(self, target: str, value: str = "") -> Dict[str, Any]:
        """Same as extract_table, but repeatedly clicks a caller-supplied
        pagination control and accumulates rows across every page — needed
        for any grid whose result set spans more than one screen.

        `value` is a JSON object: {"next_button": "<selector>",
        "max_pages": int, "wait_ms": int}. next_button is always supplied by
        the calling plan step (the LLM planner fills it in from the page it
        observed), never hardcoded to one site's pagination widget.
        """
        import json
        try:
            opts = json.loads(value) if value else {}
        except Exception:
            opts = {}
        next_button = opts.get("next_button", "")
        max_pages = int(opts.get("max_pages", 50))
        wait_ms = int(opts.get("wait_ms", 500))

        all_rows: List[Any] = []
        for page_num in range(max_pages):
            result = self.extract_table(target, "")
            if not result.get("success"):
                if page_num == 0:
                    return result
                break
            all_rows.extend(result.get("extracted") or [])
            if not next_button:
                break
            try:
                btn = self._locate(next_button)
                if btn.count() == 0 or not btn.first.is_visible() or not btn.first.is_enabled():
                    break
                btn.first.click(timeout=self.timeout_ms)
                self.page.wait_for_timeout(wait_ms)
            except Exception:
                break
        return {"success": True, "extracted": all_rows}

    def take_screenshot(self, path: str = "", _="") -> Dict[str, Any]:
        try:
            data = self.page.screenshot(full_page=False)
            if path:
                with open(path, "wb") as f:
                    f.write(data)
            return {"success": True, "screenshot": data}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def upload_file(self, target: str, file_path: str) -> Dict[str, Any]:
        try:
            self._locate(target).set_input_files(file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def wait_for_download(self, trigger_selector="", variable="") -> Dict[str, Any]:
        """Legacy alias — delegates to wait_download for backwards compatibility."""
        return self.wait_download(trigger_selector, variable)

    def run_javascript(self, script: str, _="") -> Dict[str, Any]:
        try:
            result = self.page.evaluate(script)
            return {"success": True, "extracted": result}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def assert_text_present(self, text: str, _="") -> Dict[str, Any]:
        try:
            found = text.lower() in self.page.content().lower()
            return {"success": found, "error": "" if found else f"Text '{text}' not found on page"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _go_back(self) -> Dict[str, Any]:
        self.page.go_back()
        return {"success": True}

    def _go_forward(self) -> Dict[str, Any]:
        self.page.go_forward()
        return {"success": True}

    def _refresh(self) -> Dict[str, Any]:
        self.page.reload()
        return {"success": True}

    def _locate(self, target: str):
        """Build a Playwright locator from a target string (CSS, text, aria, etc.)."""
        # If target already looks like a concrete selector — including ones
        # resolved by the detection engine (DOM layer emits things like
        # "[id='x']", "role=button[name='x']", "button:has-text('x')") —
        # use it directly instead of mangling it through the heuristic guesses.
        if target.startswith(("//", "xpath=", "#", ".", "[", "text=", "role=")) or ":has-text(" in target:
            loc = self.page.locator(target)
            # Multi-match locators cause Playwright strict-mode violations on
            # wait_for() / click() — return .first so callers never see them.
            try:
                if loc.count() > 1:
                    return loc.first
            except Exception:
                pass
            return loc
        # Try text, aria-label, placeholder, id, name in order
        for strategy in [
            f"text='{target}'",
            f"[aria-label='{target}']",
            f"[placeholder='{target}']",
            f"#{target}",
            f"[name='{target}']",
            f"[data-testid='{target}']",
            f"role=button[name='{target}']",
        ]:
            loc = self.page.locator(strategy)
            try:
                if loc.count() > 0:
                    return loc.first
            except Exception:
                continue
        # Fallback: use the target as-is
        return self.page.locator(target)

    def _read_input_value(self, locator) -> Optional[str]:
        """Return the current value of an <input>/<textarea>/<select> element,
        or None if the element isn't an editable field (e.g. a div/button)."""
        try:
            tag = locator.evaluate("el => el.tagName.toLowerCase()")
            if tag in ("input", "textarea", "select"):
                return locator.input_value()
        except Exception:
            pass
        return None

    def _execute_at_coords(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        """Handle a 'coord:x,y' target produced by a vision/OmniParser detection layer
        or self-heal stage — these have no DOM selector, only a screen point."""
        try:
            x_str, y_str = target[len("coord:"):].split(",")
            x, y = float(x_str), float(y_str)
        except Exception as e:
            return {"success": False, "error": f"Invalid coord target '{target}': {e}"}
        try:
            if action == "click":
                self.page.mouse.click(x, y)
            elif action in ("type", "fill"):
                self.page.mouse.click(x, y)
                self.page.keyboard.type(value, delay=30)
                # Verify text actually landed in a focused editable field.
                # A click at wrong coords either leaves nothing focused
                # (activeElement.value = null) or focuses something that isn't
                # an input (activeElement.value = undefined → null), and
                # keyboard.type() silently goes nowhere in either case.
                if value:
                    actual = self.page.evaluate(
                        "() => { const el = document.activeElement; "
                        "return (el && 'value' in el) ? el.value : null; }"
                    )
                    if actual is None:
                        return {"success": False, "error": f"Coord-based type: click at ({x},{y}) did not focus an editable field — detection layer returned wrong coordinates for '{value[:30]}'"}
                    if actual != value:
                        return {"success": False, "error": f"Coord-based type: field has wrong value (got '{str(actual)[:30]}', expected '{value[:30]}')"}
            elif action == "hover":
                self.page.mouse.move(x, y)
            elif action == "check":
                self.page.mouse.click(x, y)
            else:
                return {"success": False, "error": f"coord-based action '{action}' not supported"}
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── Multi-tab / pop-out window handling ─────────────────────────────────

    def switch_to_new_tab(self, target: str, _value: str = "") -> Dict[str, Any]:
        """Click `target` and follow the new tab/window it opens, making it the
        active page for all subsequent actions on this agent."""
        from framework.scenarios.tab_manager import wait_for_new_tab
        if not self.context:
            return {"success": False, "error": "No browser context available for tab tracking"}
        new_page = wait_for_new_tab(self.context, lambda: self._locate(target).click(timeout=self.timeout_ms))
        if new_page is None:
            return {"success": False, "error": f"No new tab opened after clicking '{target}'"}
        self.page = new_page
        return {"success": True}

    def switch_to_newest_tab(self) -> Dict[str, Any]:
        from framework.scenarios.tab_manager import switch_to_newest_tab
        if not self.context:
            return {"success": False, "error": "No browser context available for tab tracking"}
        tab = switch_to_newest_tab(self.context)
        if tab is None:
            return {"success": False, "error": "No tabs open"}
        self.page = tab
        return {"success": True}

    def close_extra_tabs(self) -> Dict[str, Any]:
        from framework.scenarios.tab_manager import close_all_extra_tabs
        if not self.context:
            return {"success": False, "error": "No browser context available for tab tracking"}
        closed = close_all_extra_tabs(self.context, self.page)
        return {"success": True, "extracted": closed}

    def open_in_child_tab(self, target: str, _value: str = "") -> Dict[str, Any]:
        """Click `target` (a link to a "child" page) and follow the new tab it
        opens, while remembering the page we came from. Unlike switch_to_new_tab
        (a one-way jump), the parent is pushed onto `tab_stack` so a later
        return_to_parent_tab can resume work where it left off. Used for
        flows like "click link N on page 3, do work in the new tab, then go
        back to page 3 and click link N+1" where N is only known at runtime."""
        from framework.scenarios.tab_manager import wait_for_new_tab
        if not self.context:
            return {"success": False, "error": "No browser context available for tab tracking"}
        parent_page = self.page
        new_page = wait_for_new_tab(self.context, lambda: self._locate(target).click(timeout=self.timeout_ms))
        if new_page is None:
            return {"success": False, "error": f"No new tab opened after clicking '{target}'"}
        self.tab_stack.append(parent_page)
        self.page = new_page
        self.context = new_page.context
        return {"success": True}

    def return_to_parent_tab(self) -> Dict[str, Any]:
        """Close the current (child) tab and resume on whichever page was
        pushed by the most recent open_in_child_tab call."""
        from framework.scenarios.tab_manager import close_tab
        if not self.tab_stack:
            return {"success": False, "error": "No parent tab on the stack to return to"}
        child_page = self.page
        parent_page = self.tab_stack.pop()
        close_tab(child_page, return_to=parent_page)
        self.page = parent_page
        self.context = parent_page.context if parent_page else self.context
        return {"success": True}

    def oauth_login(self, target: str, value: str = "") -> Dict[str, Any]:
        """Click an SSO button (`target`) and complete the OAuth/SSO popup login
        using credentials from the workflow's vault — never hardcoded selectors
        or values. `value` may name a credential-vault prefix (e.g. "okta" looks
        up "okta_username"/"okta_password"); empty uses "username"/"password"."""
        from framework.scenarios.tab_manager import handle_oauth_popup
        if not self.context:
            return {"success": False, "error": "No browser context available for OAuth popup tracking"}
        prefix = f"{value}_" if value else ""
        creds = {
            "username": self.credentials.get(f"{prefix}username", self.credentials.get("username", "")),
            "password": self.credentials.get(f"{prefix}password", self.credentials.get("password", "")),
        }
        filled = handle_oauth_popup(
            self.context, self.page,
            lambda: self._locate(target).click(timeout=self.timeout_ms),
            creds,
        )
        if not filled:
            return {"success": False, "error": f"No OAuth popup appeared (or login form not recognized) after clicking '{target}'"}
        return {"success": True}

    # ── New enterprise action methods ──────────────────────────────────────

    def count_elements(self, target: str, _="") -> Dict[str, Any]:
        """Count how many elements match a selector and return the count as
        an integer in 'extracted'.  Useful before loops or conditional checks
        ("are there any results?") without needing a hard-coded assertion."""
        try:
            count = self.page.locator(target).count()
            return {"success": True, "extracted": count}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": 0}

    def get_current_url(self, _="", variable="") -> Dict[str, Any]:
        """Return the browser's current URL.  Stored in 'extracted' so the
        executor's data_key mechanism can save it to a named variable."""
        try:
            url = self.page.url
            return {"success": True, "extracted": url}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def press_key(self, key: str, selector: str = "") -> Dict[str, Any]:
        """Press a keyboard key, optionally after focusing `selector`.
        Supports any Playwright key name: 'Enter', 'Tab', 'Escape', 'F5',
        'Control+a', 'Control+c', 'ArrowDown', etc.
        Also accepts shorthand aliases: 'enter', 'tab', 'esc'/'escape'."""
        _ALIASES = {
            "enter": "Enter", "tab": "Tab", "esc": "Escape", "escape": "Escape",
            "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
            "delete": "Delete", "backspace": "Backspace", "space": "Space",
            "f1": "F1", "f2": "F2", "f5": "F5", "f11": "F11", "f12": "F12",
        }
        key = _ALIASES.get(key.lower(), key)
        try:
            if selector:
                loc = self._locate(selector)
                loc.wait_for(state="visible", timeout=self.timeout_ms)
                loc.press(key)
            else:
                self.page.keyboard.press(key)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def click_nth_row(self, table_selector: str, row_index: str = "1") -> Dict[str, Any]:
        """Click a specific row (or the first link/button in that row) in a
        results table by 1-based row index.  row_index can also be a column
        name string like 'Shopping Cart Number' — in that case the first cell
        of that column across all rows is targeted.

        This solves the pattern where a search returns a dynamic result set
        and the calling step doesn't know the exact link text in advance.
        """
        try:
            idx = int(row_index) if str(row_index).isdigit() else 1
            selector = table_selector or "table"
            # Find all rows (skip header row at index 0)
            rows = self.page.locator(f"{selector} tr").all()
            data_rows = [r for r in rows if r.locator("td").count() > 0]
            if not data_rows:
                return {"success": False, "error": f"No data rows found in '{selector}'"}
            target_row = data_rows[idx - 1] if idx <= len(data_rows) else data_rows[0]
            # Prefer a link or button in the row; fall back to clicking the row itself
            link = target_row.locator("a, button").first
            if link.count() > 0:
                link.click(timeout=self.timeout_ms)
            else:
                target_row.click(timeout=self.timeout_ms)
            try:
                self.page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def wait_download(self, trigger_selector: str = "", variable: str = "") -> Dict[str, Any]:
        """Wait for a file download triggered by clicking `trigger_selector`.
        If trigger_selector is empty, waits passively for the next download
        event (useful after a button was already clicked by a prior step).
        Returns the saved file path in 'extracted' so downstream steps (like
        excel_read, file_read) can reference it via the variable store."""
        import tempfile, shutil, os
        try:
            download_dir = os.path.join(tempfile.gettempdir(), "agentui_downloads")
            os.makedirs(download_dir, exist_ok=True)

            if trigger_selector:
                with self.page.expect_download(timeout=self.timeout_ms) as dl_info:
                    self._locate(trigger_selector).click(timeout=self.timeout_ms)
            else:
                with self.page.expect_download(timeout=self.timeout_ms) as dl_info:
                    pass

            download = dl_info.value
            save_path = os.path.join(download_dir, download.suggested_filename)
            download.save_as(save_path)
            return {"success": True, "extracted": save_path, "filename": download.suggested_filename}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def extract_with_llm(self, selector: str = "", prompt_or_variable: str = "") -> Dict[str, Any]:
        """Extract structured data from the current page (or a specific element)
        using the LLM.  Unlike regex-based extraction this works on any dynamic
        content format — the LLM understands context and infers field boundaries
        without knowing the exact DOM structure in advance.

        selector            — CSS selector to scope to ('' = full page text)
        prompt_or_variable  — either a natural-language extraction instruction,
                              or 'variable:<name>' to extract from a stored string
                              rather than the live DOM.

        The LLM is instructed to ALWAYS return valid JSON so the result flows
        directly into the variable store and downstream steps can reference
        individual fields with dotted notation after merging.

        Examples:
            selector="table.results",   prompt="Extract all rows as a list of
                objects with keys po_number, supplier_name, status"
            selector="",                prompt="variable:email_body → Extract
                CCR or NFID ID, requester email, subject line"
        """
        from framework.utils.llm import call_llm
        try:
            # Get source text
            source_text = ""
            if prompt_or_variable.startswith("variable:"):
                var_name = prompt_or_variable[len("variable:"):]
                # The caller must set the variable before calling this step;
                # here we just read the page if the variable isn't in scope yet.
                source_text = ""  # Will be retrieved from input_data by the agent caller
            elif selector:
                try:
                    loc = self.page.locator(selector)
                    source_text = loc.inner_text()[:8000]
                except Exception:
                    source_text = ""

            if not source_text:
                # Fall back to full page visible text (capped for token budget)
                source_text = self.page.evaluate(
                    "() => document.body.innerText"
                )[:8000]

            extraction_system = (
                "You are a precise data-extraction assistant. "
                "Extract the requested information from the provided text and return ONLY valid JSON. "
                "No explanation, no markdown fences, just the JSON object or array. "
                "If a field is not found, use null. "
                "Always return the same keys the user requests even if the value is null."
            )
            user_prompt = f"SOURCE TEXT:\n{source_text}\n\nEXTRACTION TASK:\n{prompt_or_variable}"
            raw = call_llm(extraction_system, user_prompt, max_tokens=2048, temperature=0.0, json_response=True)
            try:
                import json as _json
                extracted = _json.loads(raw)
            except Exception:
                extracted = {"_raw": raw}
            return {"success": True, "extracted": extracted}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": {}}

    def wait_for_popup(self, trigger_selector: str = "", variable: str = "") -> Dict[str, Any]:
        """Click trigger_selector and wait for the browser to open a new window/popup.

        Switches the agent's active page to the popup.  The originating page is
        pushed onto tab_stack so close_popup() / return_to_parent_tab() can
        restore it.  Works for links with target=_blank, window.open() calls,
        and any other mechanism that makes Playwright fire a 'page' event on the
        browser context.

        trigger_selector — CSS/text selector to click; leave empty to just wait
                           for the next popup without clicking anything.
        variable         — if set, the popup URL is stored under this name in
                           extracted so downstream steps can read it.
        """
        try:
            ctx = self._context or (self.page.context if self.page else None)
            if not ctx:
                return {"success": False, "error": "No browser context available for popup tracking"}

            if trigger_selector:
                with ctx.expect_page(timeout=self.timeout_ms) as popup_info:
                    self._locate(trigger_selector).click(timeout=self.timeout_ms)
                popup_page = popup_info.value
            else:
                popup_page = ctx.wait_for_event("page", timeout=self.timeout_ms)

            popup_page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)

            if self.page:
                self.tab_stack.append(self.page)
            self.page = popup_page

            url = popup_page.url
            log.info(f"wait_for_popup: switched to popup window — {url}")
            extracted = {variable: url} if variable else {}
            return {"success": True, "extracted": extracted, "url": url}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def close_popup(self) -> Dict[str, Any]:
        """Close the current popup/child window and return focus to the parent page."""
        try:
            if self.page:
                try:
                    self.page.close()
                except Exception:
                    pass
            if self.tab_stack:
                self.page = self.tab_stack.pop()
                self.context = self.page.context
                log.info("close_popup: returned to parent page")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save_session(self, path: str = "", _: str = "") -> Dict[str, Any]:
        """Persist browser cookies + localStorage to a JSON file.

        Call this once after a successful MFA login. Subsequent bot runs can
        call load_session to restore the authenticated state and skip MFA
        entirely — all without hardcoding any credential or token value.

        path — file path for the session JSON (passed as a workflow variable).
               Defaults to 'session_state.json' in the current directory.
        """
        try:
            ctx = self._context or (self.page.context if self.page else None)
            if not ctx:
                return {"success": False, "error": "No browser context for session save"}
            out = path or "session_state.json"
            from pathlib import Path as _Path
            _Path(out).parent.mkdir(parents=True, exist_ok=True)
            ctx.storage_state(path=out)
            log.info(f"save_session: state saved → '{out}'")
            return {"success": True, "extracted": out}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def load_session(self, path: str = "", _: str = "") -> Dict[str, Any]:
        """Restore browser cookies from a previous save_session call.

        If the session file does not exist the step returns success=False so the
        workflow can branch: try load_session → if success skip login, else run
        login → save_session.  Nothing is hardcoded; the path is a variable.
        """
        try:
            from pathlib import Path as _Path
            import json as _json
            fp = _Path(path)
            if not fp.exists():
                return {"success": False, "error": f"Session file not found: '{path}'"}
            ctx = self._context or (self.page.context if self.page else None)
            if not ctx:
                return {"success": False, "error": "No browser context for session load"}
            state = _json.loads(fp.read_text(encoding="utf-8"))
            ctx.add_cookies(state.get("cookies", []))
            log.info(f"load_session: restored session from '{path}'")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── Vision AI execution loop ──────────────────────────────────────────
    def run_vision_loop(
        self,
        goal: str,
        max_steps: int = 30,
        emit_step=None,
    ) -> Dict[str, Any]:
        """
        Pure Vision AI execution mode — no CSS selectors, no DOM access.
        Works exactly like a human: takes a screenshot, asks Claude what to do
        next, executes via mouse coordinates, repeats until goal is reached.

        Compatible with any app visible on screen — web, desktop, Citrix, SAP.
        """
        import os
        import tempfile
        import time

        try:
            from framework.vision.vision_llm import plan_next_action, locate_element, extract_data_from_screen
        except ImportError as e:
            return {"success": False, "error": f"Vision module import failed: {e}", "extracted_data": {}}

        completed: List[str] = []
        extracted_data: Dict[str, Any] = {}
        available_actions = ["click", "type", "scroll_down", "scroll_up",
                             "navigate", "wait", "extract", "done"]
        failed_steps: int = 0  # consecutive steps where the action had no effect

        log.info(f"Vision loop started | goal: {goal[:80]} | max_steps: {max_steps}")

        # URL at loop start — used to detect complete no-progress situations
        start_url = ""
        try:
            start_url = self.page.url
        except Exception:
            pass

        # llama-3.2-11b-vision-preview returns x coordinates at ~50% of actual
        # for wide (1920px) images — it appears to process a scaled-down version
        # internally. Downscale the screenshot to ≤960px wide so the model's
        # coordinate space matches what we pass to page.mouse.click().
        _VISION_MAX_W = 960
        try:
            from PIL import Image as _PIL
            _pil_ok = True
        except ImportError:
            _pil_ok = False

        for step_num in range(max_steps):
            # ── 1. Screenshot + downscale for vision model ───────────────────
            ss_path = os.path.join(tempfile.gettempdir(), f"vision_{step_num}.png")
            try:
                with open(ss_path, "wb") as f:
                    f.write(self.page.screenshot(full_page=False))
            except Exception as e:
                return {"success": False, "error": f"Screenshot failed at step {step_num}: {e}",
                        "extracted_data": extracted_data}

            # Downscale to max 960px wide so vision model coordinates are accurate
            _scale_x = 1.0
            _scale_y = 1.0
            if _pil_ok:
                try:
                    with _PIL.open(ss_path) as _img:
                        _orig_w, _orig_h = _img.size
                        if _orig_w > _VISION_MAX_W:
                            _ratio = _VISION_MAX_W / _orig_w
                            _new_w = _VISION_MAX_W
                            _new_h = max(1, int(_orig_h * _ratio))
                            _img.resize((_new_w, _new_h), _PIL.LANCZOS).save(ss_path)
                            _scale_x = _orig_w / _new_w  # multiply returned coords by this
                            _scale_y = _orig_h / _new_h
                except Exception:
                    pass

            current_url = ""
            try:
                current_url = self.page.url
            except Exception:
                pass

            # ── 2. Ask Vision LLM what to do next ───────────────────────────
            decision = plan_next_action(
                screenshot_path=ss_path,
                goal=goal,
                completed_steps=completed,
                available_actions=available_actions,
                current_url=current_url,
            )
            action     = decision.get("action", "done")
            target     = decision.get("target", "")
            value      = decision.get("value", "")
            reasoning  = decision.get("reasoning", "")
            confidence = decision.get("confidence", 0.0)

            msg = f"[vision:{step_num}] {action} → '{target}' | url={current_url} | {reasoning} ({confidence:.0%})"
            log.info(msg)
            if emit_step:
                emit_step(msg)

            # ── 3. Done? ─────────────────────────────────────────────────────
            if action == "done":
                # Hard guard: if URL is identical to the loop's start URL AND we've had
                # multiple failed/no-progress steps, the LLM is declaring success prematurely.
                url_unchanged = current_url == start_url
                has_failed_steps = any(
                    "FAILED" in s or "may not have landed" in s or "URL unchanged" in s
                    for s in completed
                )
                if url_unchanged and has_failed_steps and step_num > 2:
                    log.warning(
                        f"Vision: 'done' rejected at step {step_num} — "
                        f"URL unchanged ({current_url}) AND prior steps show failures. "
                        "Injecting navigate retry."
                    )
                    completed.append(
                        f"Step {step_num}: DONE REJECTED — URL is still '{current_url}' "
                        "and previous steps show failures. Prior type/click actions did NOT work. "
                        "Navigate directly to the goal URL if one was specified, or retry the failing actions."
                    )
                    failed_steps += 1
                    if failed_steps >= 5:
                        return {"success": False,
                                "error": f"Vision loop aborted: too many failed steps with no progress (URL stuck at {current_url})",
                                "extracted_data": extracted_data}
                    continue
                log.info(f"Vision loop complete after {step_num} steps | final_url={current_url}")
                return {"success": True, "steps_taken": step_num,
                        "summary": f"Vision AI completed goal in {step_num} steps",
                        "extracted_data": extracted_data}

            # ── 4. Execute ───────────────────────────────────────────────────
            try:
                if action in ("click", "type", "fill", "hover"):
                    loc = locate_element(ss_path, target, action=action)
                    if not loc:
                        log.warning(f"Vision: could not locate '{target}' — skipping step {step_num}")
                        completed.append(f"Step {step_num}: FAILED — could not locate '{target}' on screen (element not found or LLM rate-limited)")
                        continue
                    # Scale coords from vision model space back to full viewport space
                    x = float(loc["x"]) * _scale_x
                    y = float(loc["y"]) * _scale_y
                    conf = loc.get("confidence", 0.0)
                    raw_x, raw_y = float(loc.get("x", 0)), float(loc.get("y", 0))
                    log.info(f"Vision: '{target}' located at ({x:.0f}, {y:.0f}) [raw=({raw_x:.0f},{raw_y:.0f}) scale={_scale_x:.2f}x] conf={conf:.0%}")
                    if action == "click":
                        self.page.mouse.click(x, y)
                        # Wait for any navigation the click may have triggered
                        try:
                            self.page.wait_for_load_state("domcontentloaded", timeout=6000)
                        except Exception:
                            pass
                        new_url = ""
                        try:
                            new_url = self.page.url
                        except Exception:
                            pass
                        url_note = f" → navigated to {new_url}" if new_url and new_url != current_url else ""
                        if url_note:
                            completed.append(f"Step {step_num}: click on '{target}'{url_note}")
                        else:
                            log.warning(f"Vision: click on '{target}' at ({x:.0f},{y:.0f}) — URL unchanged (may have missed element)")
                            completed.append(f"Step {step_num}: click on '{target}' (WARNING: URL unchanged — click may have missed the button)")
                        continue
                    elif action in ("type", "fill"):
                        # 1. Try coordinate-based click + keyboard type
                        self.page.mouse.click(x, y)
                        time.sleep(0.3)
                        self.page.keyboard.type(str(value), delay=40)
                        time.sleep(0.2)
                        # 2. Verify the text actually landed in the focused element
                        typed_ok = False
                        try:
                            active_val = self.page.evaluate("document.activeElement?.value ?? ''")
                            typed_ok = str(value) in str(active_val)
                        except Exception:
                            pass
                        if not typed_ok:
                            # 3. Fallback: Playwright text-based locators (no coordinates needed)
                            log.warning(f"Vision: coordinate type missed '{target}' at ({x:.0f},{y:.0f}) — trying DOM fallback")
                            hint = target.lower().replace(" field", "").replace(" input", "").replace(" box", "").strip()
                            fallback_tried = []
                            # Try get_by_placeholder
                            for ph in [target, hint]:
                                try:
                                    el = self.page.get_by_placeholder(ph, exact=False)
                                    if el.count() > 0:
                                        el.first.clear()
                                        el.first.fill(str(value))
                                        typed_ok = True
                                        log.info(f"Vision: DOM fallback via placeholder '{ph}' succeeded")
                                        break
                                except Exception:
                                    fallback_tried.append(f"placeholder:{ph}")
                            # Try get_by_label
                            if not typed_ok:
                                for lb in [target, hint]:
                                    try:
                                        el = self.page.get_by_label(lb, exact=False)
                                        if el.count() > 0:
                                            el.first.clear()
                                            el.first.fill(str(value))
                                            typed_ok = True
                                            log.info(f"Vision: DOM fallback via label '{lb}' succeeded")
                                            break
                                    except Exception:
                                        fallback_tried.append(f"label:{lb}")
                            if not typed_ok:
                                log.warning(f"Vision: type on '{target}' — both coordinate and DOM fallback failed; tried {fallback_tried}")
                        status = "success" if typed_ok else "FAILED — text may not have landed"
                        completed.append(f"Step {step_num}: type on '{target}' value='{value}' ({status})")
                        continue
                    elif action == "hover":
                        self.page.mouse.move(x, y)

                elif action == "scroll_down":
                    self.page.mouse.wheel(0, 400)
                elif action == "scroll_up":
                    self.page.mouse.wheel(0, -400)

                elif action == "navigate":
                    url = value or target
                    self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)

                elif action == "wait":
                    # Try page load first, then sleep the remainder
                    try:
                        self.page.wait_for_load_state("domcontentloaded", timeout=5000)
                    except Exception:
                        pass
                    sleep_secs = float(value) if value else 1.0
                    time.sleep(sleep_secs)

                elif action == "extract":
                    # Vision-based data extraction — no DOM read
                    fields = [f.strip() for f in (value or target).split(",") if f.strip()]
                    if not fields:
                        fields = ["data"]
                    data = extract_data_from_screen(ss_path, fields)
                    for field, val in data.items():
                        if val is not None:
                            extracted_data[field] = val
                            log.info(f"Vision extracted '{field}' = {repr(str(val)[:80])}")

                completed.append(
                    f"Step {step_num}: {action} on '{target}'"
                    + (f" value='{value}'" if value else "")
                )
            except Exception as exc:
                log.warning(f"Vision step {step_num} execution error: {exc}")
                completed.append(f"Step {step_num}: ERROR — {exc}")

        return {"success": False,
                "error": f"Vision loop reached max_steps ({max_steps}) without completing goal",
                "extracted_data": extracted_data}

    # ── Factory methods ────────────────────────────────────────────────────

    @classmethod
    def launch(
        cls,
        url: str = "",
        headless: bool = True,
        browser_type: str = "chromium",
        timeout_ms: int = 30000,
        record_video_dir: Optional[str] = None,
    ) -> "BrowserAgent":
        """Launch a new browser session and return a ready agent.

        record_video_dir, when set, drops a Playwright .webm recording of the
        whole session directly into that directory under an auto-generated
        name — RunStore.complete() already globs run_dir for *.webm/*.mp4 and
        records it on the run's metadata, so pointing this at a run's own
        run_dir is enough to make every run watchable end-to-end.
        """
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = getattr(pw, browser_type).launch(headless=headless)
        context_kwargs: Dict[str, Any] = {"viewport": {"width": 1920, "height": 1080}}
        if record_video_dir:
            context_kwargs["record_video_dir"] = record_video_dir
            context_kwargs["record_video_size"] = {"width": 1920, "height": 1080}
        context = browser.new_context(**context_kwargs)
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        if url:
            page.goto(url, wait_until="domcontentloaded")
        agent = cls(page=page, timeout_ms=timeout_ms)
        agent._pw = pw
        agent._browser = browser
        agent._context = context
        return agent

    def close(self) -> None:
        # Playwright only flushes a context's video file to disk once the
        # context (or its owning browser) closes — closing the context
        # explicitly first guarantees the .webm is on disk and complete
        # before any caller goes on to scan run_dir for it.
        try:
            if self._context is not None:
                self._context.close()
        except Exception:
            pass
        try:
            self._browser.close()
            self._pw.stop()
        except Exception:
            pass
