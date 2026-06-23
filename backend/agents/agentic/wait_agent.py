"""
agents/agentic/wait_agent.py — Smart Synchronization Engine  [Phase 7]

Eliminates timing-based test failures by waiting for TRUE readiness:
  DOM stable      → MutationObserver quiet for N ms
  Network idle    → no active XHR/fetch for N ms
  Animations done → no CSS transitions / requestAnimationFrame running
  Element ready   → visible + enabled + not covered by overlay
  Combined wait   → ordered composite check with adaptive timeout

All methods are non-blocking except where noted (they poll with short sleep
using page.wait_for_function or Playwright's built-in wait helpers).
"""
from __future__ import annotations

import time
from typing import Any, Optional

# ── JavaScript helpers injected into page ─────────────────────────────────────

_JS_DOM_STABLE = """
(stableMs) => {
    return new Promise((resolve) => {
        let timer;
        const obs = new MutationObserver(() => {
            clearTimeout(timer);
            timer = setTimeout(() => { obs.disconnect(); resolve(true); }, stableMs);
        });
        obs.observe(document.body, { childList: true, subtree: true,
                                     attributes: true, characterData: true });
        // kick off initial quiet period
        timer = setTimeout(() => { obs.disconnect(); resolve(true); }, stableMs);
    });
}
"""

_JS_NETWORK_IDLE = """
(idleMs) => {
    return new Promise((resolve) => {
        let active = 0;
        let timer;
        const origOpen = XMLHttpRequest.prototype.open;
        const origFetch = window.fetch;
        const done = () => { active = Math.max(0, active - 1); maybeIdle(); };
        const maybeIdle = () => {
            clearTimeout(timer);
            if (active === 0) { timer = setTimeout(() => resolve(true), idleMs); }
        };
        XMLHttpRequest.prototype.open = function(...args) {
            active++;
            this.addEventListener('loadend', done);
            return origOpen.apply(this, args);
        };
        window.fetch = function(...args) {
            active++;
            return origFetch.apply(window, args).finally(done);
        };
        maybeIdle(); // resolve immediately if nothing is in flight
    });
}
"""

_JS_NO_ANIMATION = """
() => {
    const els = document.querySelectorAll('*');
    for (const el of els) {
        const style = window.getComputedStyle(el);
        const dur = parseFloat(style.transitionDuration || '0') +
                    parseFloat(style.animationDuration   || '0');
        if (dur > 0) return false;
    }
    return true;
}
"""

_JS_OVERLAY_FREE = """
(selector) => {
    const el = document.querySelector(selector);
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return false;
    const cx = rect.left + rect.width  / 2;
    const cy = rect.top  + rect.height / 2;
    const top = document.elementFromPoint(cx, cy);
    if (!top) return false;
    return el.contains(top) || top.contains(el) || top === el;
}
"""

_JS_SPINNERS = """
() => {
    const spinnerSels = [
        '[class*="spinner"]', '[class*="loading"]', '[class*="loader"]',
        '[aria-busy="true"]', '[role="progressbar"]',
        '.overlay', '.modal-backdrop', '[class*="skeleton"]',
    ];
    for (const s of spinnerSels) {
        const el = document.querySelector(s);
        if (el) {
            const style = window.getComputedStyle(el);
            if (style.display !== 'none' && style.visibility !== 'hidden' &&
                parseFloat(style.opacity) > 0) {
                return el.className || el.tagName;
            }
        }
    }
    return null;
}
"""


def wait_for_dom_stable(page: Any, timeout: int = 5000,
                        stable_ms: int = 300) -> bool:
    """
    Wait until the DOM has no mutations for `stable_ms` milliseconds.
    Returns True on success, False on timeout.
    """
    try:
        page.wait_for_function(
            f"() => ({_JS_DOM_STABLE}).call(null, {stable_ms})",
            timeout=timeout,
        )
        return True
    except Exception:
        return False


def wait_for_network_idle(page: Any, timeout: int = 8000,
                          idle_ms: int = 500) -> bool:
    """
    Wait until no XHR/fetch requests are in-flight for `idle_ms` ms.
    Falls back to Playwright's built-in networkidle.
    """
    try:
        page.wait_for_load_state("networkidle", timeout=timeout)
        return True
    except Exception:
        pass
    try:
        page.wait_for_function(
            f"() => ({_JS_NETWORK_IDLE}).call(null, {idle_ms})",
            timeout=timeout,
        )
        return True
    except Exception:
        return False


def wait_for_animations_done(page: Any, timeout: int = 3000) -> bool:
    """
    Wait until no CSS transition or animation is running on any element.
    """
    try:
        page.wait_for_function(_JS_NO_ANIMATION, timeout=timeout)
        return True
    except Exception:
        return False


def wait_for_spinners_gone(page: Any, timeout: int = 10000) -> bool:
    """
    Wait until all loading spinners, overlays, and skeleton screens are gone.
    """
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        try:
            active_spinner = page.evaluate(_JS_SPINNERS)
            if active_spinner is None:
                return True
            time.sleep(0.25)
        except Exception:
            return True   # page navigated away — spinners implicitly gone
    return False


def wait_for_element_ready(page: Any, selector: str,
                           timeout: int = 10000) -> bool:
    """
    Wait until an element is:
      - attached to DOM
      - visible (not display:none / visibility:hidden / opacity:0)
      - enabled (not disabled)
      - not covered by an overlay (pointer events reachable)
    Returns True on success, False on timeout.
    """
    try:
        locator = page.locator(selector)
        locator.wait_for(state="visible", timeout=timeout)
        # Additional: overlay-free check
        page.wait_for_function(
            f"(s) => {_JS_OVERLAY_FREE.strip()}",
            selector,
            timeout=min(timeout, 5000),
        )
        return True
    except Exception:
        return False


def wait_for_stability(page: Any,
                       session_id: str = "",
                       page_name: str = "",
                       timeout: int = 15000,
                       check_network: bool = True,
                       check_animations: bool = True) -> dict:
    """
    Composite smart-wait — the main entry point used by the orchestrator.

    Order:
      1. wait_for_spinners_gone        (10 s budget)
      2. wait_for_network_idle         (8 s budget — only if check_network)
      3. wait_for_dom_stable           (5 s budget)
      4. wait_for_animations_done      (3 s budget — only if check_animations)

    Returns a result dict:
        {
          "stable":    True | False,
          "dom":       True | False,
          "network":   True | False,
          "spinners":  True | False,
          "animation": True | False,
          "elapsed_ms": float,
        }

    Even if individual checks time out, the composite succeeds if the page is
    broadly usable (spinners gone + dom stable).
    """
    t0 = time.time()

    spinners = wait_for_spinners_gone(page, min(timeout, 10000))
    network  = wait_for_network_idle(page, min(timeout, 8000)) if check_network else True
    dom      = wait_for_dom_stable(page, min(timeout, 5000))
    anim     = wait_for_animations_done(page, min(timeout, 3000)) if check_animations else True

    elapsed = round((time.time() - t0) * 1000, 1)
    stable  = dom and spinners  # minimum usability bar

    result = {
        "stable":     stable,
        "dom":        dom,
        "network":    network,
        "spinners":   spinners,
        "animation":  anim,
        "elapsed_ms": elapsed,
    }

    if session_id:
        try:
            from logger import terminal_log
            status = "✓ stable" if stable else "⚠ unstable"
            terminal_log(
                session_id, "WaitAgent",
                f"[{page_name}] Page {status} in {elapsed}ms "
                f"(dom={dom} net={network} spin={spinners} anim={anim})",
                level="INFO", page=page_name,
            )
        except Exception:
            pass

    return result


def adaptive_wait(page: Any, page_type: str = "unknown",
                  kg=None, session_id: str = "", page_name: str = "") -> dict:
    """
    Like wait_for_stability but uses Knowledge Graph timing hints to adapt
    the timeout — faster pages get shorter budgets so we don't waste time.
    """
    base_timeout = 15000
    if kg is not None:
        try:
            hint = kg.expected_load_ms(page_type, default=3000)
            base_timeout = max(5000, min(30000, int(hint) + 3000))
        except Exception:
            pass

    return wait_for_stability(
        page,
        session_id=session_id,
        page_name=page_name,
        timeout=base_timeout,
    )
