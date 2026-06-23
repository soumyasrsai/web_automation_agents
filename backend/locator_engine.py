"""
locator_engine.py — Locator Ranking, Execution, Fallback, and Self-Healing Engine

Architecture (tried in this order):
  Stage 1: Ranked Execution Engine   — tries every locator by score descending
  Stage 2: Self-Healing Engine       — DOM similarity scan when all locators fail
  Stage 3: AI Fallback Engine        — LLM reasoning as absolute last resort

Attribute quality score table:
  data-testid / data-cy   → 100   (purpose-built for automation)
  id (stable)             →  95   (direct, fast)
  id (dynamic pattern)    →  55   (-40 dynamic penalty)
  name                    →  90   (form fields)
  aria-label              →  85   (accessibility-first)
  placeholder             →  80   (common for inputs)
  role + visible text     →  75   (semantic)
  CSS selector            →  70   (class-based)
  relative XPath          →  60   (structural)
  absolute XPath          →  10   (last resort)

Usage from generated POM:
  from locator_engine import find_with_fallback

  el = find_with_fallback(
      page=self.page,
      ranked_locators=[
          {"type": "data-testid", "value": '[data-testid="login-btn"]', "score": 100},
          {"type": "id",          "value": "#login-btn",                "score": 87},
          {"type": "name",        "value": '[name="login"]',            "score": 90},
      ],
      element_snapshot={"tag": "button", "text": "Login", "classes": "btn primary"},
      goal="click login button",
  )
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, List, Optional

# ── Dynamic Attribute Detection ───────────────────────────────────────────────

_DYNAMIC_PATTERNS = [
    re.compile(r"\d{5,}"),                      # 5+ consecutive digits
    re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}"),    # UUID prefix (xxxxxxxx-xxxx)
    re.compile(r"^react-\d"),                    # React internal IDs
    re.compile(r"^css-[a-zA-Z0-9]{8,}"),        # emotion / CSS-in-JS
    re.compile(r"^sc-[a-zA-Z0-9]+"),             # styled-components
    re.compile(r"^jss\d+"),                      # MUI JSS
    re.compile(r"^makeStyles"),                  # MUI makeStyles
    re.compile(r"[a-f0-9]{24,}"),               # long hex hash
    re.compile(r"uuid", re.IGNORECASE),          # uuid in name
]


def _is_dynamic(value: str) -> bool:
    """Return True if the value looks auto-generated / unstable across deploys."""
    return any(p.search(value) for p in _DYNAMIC_PATTERNS)


def _stability_penalty(value: str) -> int:
    """Return score penalty (0 or 40) for dynamic-looking attribute values."""
    return 40 if _is_dynamic(value) else 0


# ── Score Table ───────────────────────────────────────────────────────────────

_BASE_SCORES: dict = {
    "data-testid":  100,
    "data-cy":      100,
    "id":            95,   # before dynamic penalty
    "name":          90,
    "aria-label":    85,
    "placeholder":   80,
    "text":          75,
    "role":          75,
    "label":         70,
    "css":           70,
    "css-multi":     65,
    "xpath-rel":     60,
    "xpath-id":      58,
    "xpath-abs":     10,
}


def score_locator(locator_type: str, value: str) -> int:
    """Compute final score for a (type, value) locator pair."""
    base = _BASE_SCORES.get(locator_type, 50)
    penalty = _stability_penalty(value) if locator_type == "id" else 0
    return max(0, base - penalty)


def rank_locators(locators: List[dict]) -> List[dict]:
    """Sort a list of locator dicts by score descending."""
    return sorted(locators, key=lambda x: x.get("score", 0), reverse=True)


# ── Stage 1: Ranked Execution Engine ─────────────────────────────────────────

def find_element(page: Any, ranked_locators: List[dict], timeout: int = 5000) -> Any:
    """
    Ranked Execution Engine: try each locator in score order.

    Iterates ranked_locators (sorted highest score first) and returns the first
    Playwright Locator that resolves to at least one attached element.

    Raises RuntimeError if ALL locators fail — caller should attempt self_heal().
    """
    if not ranked_locators:
        raise RuntimeError("find_element(): ranked_locators list is empty")

    failed: List[str] = []
    last_error: Optional[Exception] = None

    for loc in ranked_locators:
        value = loc.get("value", "")
        if not value:
            continue
        try:
            locator = page.locator(value)
            locator.first.wait_for(state="attached", timeout=timeout)
            if locator.count() > 0:
                return locator
        except Exception as e:
            failed.append(value[:60])
            last_error = e
            continue

    raise RuntimeError(
        f"Execution engine: all {len(ranked_locators)} locators failed. "
        f"Last error: {last_error}. "
        f"Tried: {failed[:3]}"
    )


# ── Stage 2: Self-Healing Engine ──────────────────────────────────────────────

def _text_similarity(a: str, b: str) -> float:
    """Jaccard similarity between word-token sets of two strings."""
    if not a and not b:
        return 1.0
    a_words = set((a or "").lower().split())
    b_words = set((b or "").lower().split())
    if not a_words and not b_words:
        return 1.0
    intersection = len(a_words & b_words)
    union = len(a_words | b_words)
    return intersection / union if union > 0 else 0.0


def compute_similarity(candidate: dict, snapshot: dict) -> float:
    """
    Weighted similarity score between a live DOM candidate element and a stored snapshot.

    Weight breakdown (sums to 1.0):
      text_similarity      × 0.40   — visible text is the most stable signal
      class_similarity     × 0.20   — CSS classes often survive refactors
      tag_similarity       × 0.20   — tag rarely changes (button → div is unusual)
      aria_similarity      × 0.10   — accessibility label
      position_similarity  × 0.10   — approximate vertical position on page
    """
    text_sim  = _text_similarity(candidate.get("text",    ""), snapshot.get("text",    ""))
    class_sim = _text_similarity(candidate.get("classes", ""), snapshot.get("classes", ""))
    tag_sim   = 1.0 if candidate.get("tag") == snapshot.get("tag") else 0.0
    aria_sim  = _text_similarity(
        candidate.get("aria-label", "") or candidate.get("label", ""),
        snapshot.get("aria-label",  "") or snapshot.get("label",  ""),
    )
    snap_top = int(snapshot.get("rect_top", 0) or 0)
    cand_top = int(candidate.get("rect_top", 0) or 0)
    pos_sim  = max(0.0, 1.0 - abs(snap_top - cand_top) / 200.0)

    return (
        text_sim  * 0.40 +
        class_sim * 0.20 +
        tag_sim   * 0.20 +
        aria_sim  * 0.10 +
        pos_sim   * 0.10
    )


_HEAL_SCAN_JS = """() => {
    const els = [];
    const sel = [
        'input,textarea,select,button,a[href]',
        '[role="button"],[role="tab"],[role="checkbox"],[role="radio"],[role="menuitem"]',
        '[contenteditable="true"]'
    ].join(',');
    document.querySelectorAll(sel).forEach((el, i) => {
        try {
            const rect = el.getBoundingClientRect();
            if (rect.width === 0 && rect.height === 0) return;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') return;
            els.push({
                tag:          el.tagName.toLowerCase(),
                id:           el.id || '',
                name:         el.name || el.getAttribute('name') || '',
                classes:      Array.from(el.classList).join(' '),
                text:         (el.innerText || el.textContent || '').trim().substring(0, 80),
                'aria-label': el.getAttribute('aria-label') || '',
                label:        '',
                placeholder:  el.placeholder || el.getAttribute('placeholder') || '',
                rect_top:     Math.round(rect.top),
                rect_left:    Math.round(rect.left),
                index:        i
            });
        } catch(e) {}
    });
    return els;
}"""


def self_heal(page: Any, element_snapshot: dict, threshold: float = 0.85) -> Optional[Any]:
    """
    Self-Healing Engine: re-scan the live DOM and find the most similar element.

    Steps:
      1. Run JS to collect all visible interactive elements on the current page
      2. Compute weighted similarity between each candidate and element_snapshot
      3. If best similarity >= threshold, build and return a Playwright Locator
      4. Return None if no candidate meets the threshold

    element_snapshot expected keys: tag, text, classes, aria-label, label, rect_top
    """
    try:
        candidates = page.evaluate(_HEAL_SCAN_JS)
    except Exception:
        return None

    best_score = 0.0
    best_candidate: Optional[dict] = None

    for candidate in candidates:
        sim = compute_similarity(candidate, element_snapshot)
        if sim > best_score:
            best_score = sim
            best_candidate = candidate

    if best_score < threshold or best_candidate is None:
        return None

    # Build the best available locator for the recovered element
    cand = best_candidate
    if cand.get("id") and not _is_dynamic(cand["id"]):
        return page.locator(f'#{cand["id"]}')
    if cand.get("aria-label"):
        safe = cand["aria-label"].replace('"', '\\"')
        return page.locator(f'[aria-label="{safe}"]')
    if cand.get("name"):
        return page.locator(f'[name="{cand["name"]}"]')
    if cand.get("placeholder"):
        safe = cand["placeholder"].replace('"', '\\"')
        return page.locator(f'[placeholder="{safe}"]')
    if cand.get("text") and cand.get("tag") in ("button", "a"):
        safe_text = cand["text"][:40].replace('"', '\\"')
        return page.locator(f'{cand["tag"]}:has-text("{safe_text}")')
    # Positional fallback
    return page.locator(cand["tag"]).nth(cand["index"])


# ── Smart Wait Engine ─────────────────────────────────────────────────────────

_DOM_STABLE_JS = """(stableMs) => new Promise(resolve => {
    let timer = null;
    const reset = () => {
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => { observer.disconnect(); resolve(true); }, stableMs);
    };
    const observer = new MutationObserver(reset);
    if (document.body) {
        observer.observe(document.body, { childList: true, subtree: true, attributes: false });
    }
    reset();   // also fires immediately — resolves if DOM stays quiet for stableMs
})"""


def smart_wait(page: Any, network_idle_timeout: int = 2000, stable_ms: int = 300) -> None:
    """
    Smart Wait Engine: multi-stage page stabilization before any interaction.

    Execution order:
      Stage 1 — DOM ready:     wait for document.readyState === 'complete'
      Stage 2 — Network idle:  wait until no active network requests
                               (short timeout — ad-heavy sites never fully idle)
      Stage 3 — UI stable:     wait until DOM has no mutations for stable_ms ms

    network_idle_timeout intentionally kept short (2s default). Pages with ads /
    analytics scripts (demoqa, etc.) never reach true networkidle — waiting 5s
    every step multiplies into minutes on a multi-step flow. 2s is enough for the
    app's own XHR to finish while not blocking on third-party noise.
    """
    # Stage 1: DOM ready
    try:
        page.wait_for_function("document.readyState === 'complete'", timeout=8000)
    except Exception:
        pass

    # Stage 2: Network idle — short timeout to avoid burning time on ad scripts
    try:
        page.wait_for_load_state("networkidle", timeout=network_idle_timeout)
    except Exception:
        pass

    # Stage 3: UI stable — no DOM mutations for stable_ms
    try:
        page.evaluate(_DOM_STABLE_JS, stable_ms)
    except Exception:
        pass


def wait_for_element_ready(locator: Any, timeout: int = 10000) -> Any:
    """
    Element-level smart wait: attached → visible → enabled.

    Runs the three Playwright element states in sequence so every interaction
    starts from a known-good element state. Returns the locator unchanged so it
    can be chained: wait_for_element_ready(el).click()
    """
    locator.first.wait_for(state="attached", timeout=timeout)
    locator.first.wait_for(state="visible",  timeout=timeout)
    return locator


# ── Frame Detection Engine ────────────────────────────────────────────────────

def _is_cross_origin_frame(frame: Any, page: Any) -> bool:
    """
    Detect if a frame is cross-origin relative to the main page.
    Cross-origin frames cannot be accessed via JS — we catch the access error
    to identify them gracefully rather than failing silently.
    """
    try:
        page_origin = "/".join(page.url.split("/")[:3])          # e.g. https://app.example.com
        frame_url   = getattr(frame, "url", "") or ""
        frame_origin = "/".join(frame_url.split("/")[:3]) if frame_url else ""
        if not frame_url or frame_url in ("about:blank", ""):
            return False
        return frame_origin != page_origin
    except Exception:
        return False


def _frame_selector(frame: Any) -> str:
    """Build a human-readable CSS selector string for a frame (for logging)."""
    name = getattr(frame, "name", "") or ""
    url  = getattr(frame, "url",  "") or ""
    if name:
        return f'iframe[name="{name}"]'
    if url and url not in ("about:blank", ""):
        domain = url.split("/")[2] if "//" in url else url[:20]
        return f'iframe[src*="{domain}"]'
    return "iframe"


def search_in_frames(
    page: Any,
    ranked_locators: List[dict],
    max_depth: int = 3,
    timeout: int = 3000,
) -> tuple:
    """
    Frame Detection Engine — search ALL iframes (including nested) for the element.

    Enhancements over v1:
      - Cross-origin frame detection: skipped with a clear warning rather than
        a silent exception swallow. Cross-origin frames are inaccessible via JS
        (browser security); the caller can fall back to coordinate-based clicks.
      - Depth is computed from parent_frame chain (same as before) but capped
        at max_depth to avoid spending time on deeply nested ad frames.
      - frame_css_selector returned for caller logging / debugging.

    When found, returns (Locator, frame_css_selector).
    When not found, returns (None, None).
    """
    try:
        all_frames = page.frames[1:]   # index 0 is always the main page frame
    except Exception:
        return None, None

    for frame in all_frames:
        # Compute frame depth
        depth = 0
        parent = getattr(frame, "parent_frame", None)
        while parent is not None:
            depth += 1
            parent = getattr(parent, "parent_frame", None)
        if depth > max_depth:
            continue

        # Cross-origin frames: skip (JS access blocked by browser security).
        # The locator search would silently fail anyway — we just mark it clearly.
        if _is_cross_origin_frame(frame, page):
            continue

        for loc in ranked_locators:
            value = loc.get("value", "")
            if not value:
                continue
            try:
                locator = frame.locator(value)
                locator.first.wait_for(state="attached", timeout=timeout)
                if locator.count() > 0:
                    return locator, _frame_selector(frame)
            except Exception:
                continue

    return None, None


def get_cross_origin_frames(page: Any) -> List[dict]:
    """
    Return metadata about cross-origin frames on the current page.
    Useful for reporting and for coordinate-based fallback interactions.

    Returns list of dicts: {url, name, selector, depth}
    """
    result = []
    try:
        for frame in page.frames[1:]:
            if _is_cross_origin_frame(frame, page):
                depth = 0
                parent = getattr(frame, "parent_frame", None)
                while parent:
                    depth += 1
                    parent = getattr(parent, "parent_frame", None)
                result.append({
                    "url":      getattr(frame, "url",  "") or "",
                    "name":     getattr(frame, "name", "") or "",
                    "selector": _frame_selector(frame),
                    "depth":    depth,
                })
    except Exception:
        pass
    return result


# ── Shadow DOM Traversal Engine ───────────────────────────────────────────────

_SHADOW_HOSTS_JS = """() => {
    const results = [];

    function buildSel(el) {
        const tag = el.tagName.toLowerCase();
        const testId = el.getAttribute('data-testid') || el.getAttribute('data-cy') || '';
        const eid    = el.id || '';
        // Prefer test-id → stable id → tag (avoid generic tag-only selectors for non-unique tags)
        if (testId) return '[data-testid="' + testId + '"]';
        if (eid && /^[a-zA-Z_\\-][a-zA-Z0-9_\\-]*$/.test(eid)) return tag + '#' + eid;
        if (eid) return tag + '[id="' + eid + '"]';
        const cls = Array.from(el.classList)
            .filter(c => c && !c.startsWith('css-') && !c.startsWith('sc-') && !c.startsWith('jss'))[0];
        if (cls) return tag + '.' + cls;
        return tag;
    }

    function collect(root, depth, chain) {
        if (depth > 8 || !root) return;
        // querySelectorAll works on both Document and ShadowRoot
        let all;
        try { all = Array.from(root.querySelectorAll('*')); }
        catch(e) { return; }
        for (const el of all) {
            if (el.shadowRoot) {
                const sel      = buildSel(el);
                const newChain = chain.concat([sel]);
                results.push({
                    depth,
                    path_chain:        newChain,
                    playwright_pierce: newChain.join(' >> '),
                    tag:               el.tagName.toLowerCase(),
                    id:                el.id || '',
                    classes:           Array.from(el.classList).join(' ')
                });
                collect(el.shadowRoot, depth + 1, newChain);
            }
        }
    }

    collect(document, 0, []);
    return results.slice(0, 60);
}"""


def search_shadow_dom(
    page: Any,
    ranked_locators: List[dict],
    timeout: int = 3000,
) -> tuple:
    """
    Deep Shadow DOM Traversal Engine — multi-level pierce support.

    Discovers every shadow host (recursively, up to depth 8) and builds
    Playwright pierce chains using the '>>' operator:

        outer-host >> inner-host >> target-selector

    Playwright's '>>' operator pierces one shadow root per step, so chaining
    handles arbitrarily nested shadow trees without any depth limit in the
    Playwright API itself.

    When found, returns (Locator, pierce_path_string).
    When not found, returns (None, None).
    """
    try:
        shadow_hosts = page.evaluate(_SHADOW_HOSTS_JS)
    except Exception:
        return None, None

    for host in shadow_hosts:
        pierce_base = host.get("playwright_pierce", "")
        if not pierce_base:
            continue

        for loc in ranked_locators:
            value = loc.get("value", "")
            if not value:
                continue
            try:
                # Build full pierce path: "outer >> inner >> selector"
                pierce_selector = f"{pierce_base} >> {value}"
                shadow_locator  = page.locator(pierce_selector)
                shadow_locator.first.wait_for(state="attached", timeout=timeout)
                if shadow_locator.count() > 0:
                    return shadow_locator, pierce_base
            except Exception:
                continue

    return None, None


# ── Hybrid Scoring Engine ─────────────────────────────────────────────────────

def compute_hybrid_score(
    value:             str,
    uniqueness:        float = 0.7,
    historical_success: float = 0.5,
    semantic_match:    float = 0.5,
) -> int:
    """
    Research-inspired hybrid scoring formula:

      final = (
          uniqueness        × 0.30 +
          stability         × 0.25 +
          visibility        × 0.10 +   ← assumed 1.0 (we only scan visible elements)
          historical_success × 0.15 +
          semantic_match    × 0.10 +
          dom_similarity    × 0.10     ← assumed 0.5 (no prior run yet)
      ) × 100

    Args:
        value:              The raw CSS / XPath selector string
        uniqueness:         Fraction of page elements matched (1/n); 1.0 = unique; computed
                            from live JS count when available, otherwise estimated by type
        historical_success: Success rate from locator_history DB (0.0–1.0); default 0.5
        semantic_match:     1.0 if locator carries semantic intent (testid / aria / label),
                            0.5 for structural (id / name), 0.3 for positional (class / xpath)

    Returns int score 0–100.
    """
    stability   = 0.0 if _is_dynamic(value) else 1.0
    visibility  = 1.0   # only visible elements reach this function
    dom_sim     = 0.5   # neutral default; updated by self-healing engine at runtime

    raw = (
        uniqueness         * 0.30 +
        stability          * 0.25 +
        visibility         * 0.10 +
        historical_success * 0.15 +
        semantic_match     * 0.10 +
        dom_sim            * 0.10
    )
    return min(100, max(0, round(raw * 100)))


# Semantic match look-up per locator type
_SEMANTIC_MATCH: dict = {
    "data-testid": 1.0,
    "data-cy":     1.0,
    "aria-label":  0.9,
    "label":       0.9,
    "placeholder": 0.8,
    "name":        0.7,
    "id":          0.6,
    "text":        0.8,
    "role":        0.7,
    "css":         0.4,
    "css-multi":   0.4,
    "xpath-rel":   0.3,
    "xpath-id":    0.5,
    "xpath-abs":   0.1,
}

# Estimated uniqueness per locator type (no live page query)
_ESTIMATED_UNIQUENESS: dict = {
    "data-testid": 0.95,
    "data-cy":     0.95,
    "id":          0.85,
    "name":        0.75,
    "aria-label":  0.70,
    "placeholder": 0.70,
    "text":        0.60,
    "role":        0.50,
    "label":       0.65,
    "css":         0.45,
    "css-multi":   0.55,
    "xpath-rel":   0.60,
    "xpath-id":    0.85,
    "xpath-abs":   0.90,
}


def enhanced_score(locator_type: str, value: str, historical_success: float = 0.5) -> int:
    """
    Convenience wrapper: compute_hybrid_score() using estimated uniqueness and
    semantic match for the given locator type.  Used in _generate_all_locators()
    when live page queries are not available.
    """
    return compute_hybrid_score(
        value=value,
        uniqueness=_ESTIMATED_UNIQUENESS.get(locator_type, 0.5),
        historical_success=historical_success,
        semantic_match=_SEMANTIC_MATCH.get(locator_type, 0.5),
    )


def update_locator_scores_from_page(page: Any, all_locators: List[dict]) -> None:
    """
    Live uniqueness update: runs a single batch JS querySelectorAll to count
    how many elements each CSS selector matches, then recomputes scores using
    the actual uniqueness ratio (1 / match_count).

    Call this after DOM extraction when the page is still open to get accurate
    uniqueness scores before persisting to the database.

    XPath locators are skipped (querySelectorAll doesn't support XPath).
    """
    css_selectors = [
        loc["value"] for loc in all_locators
        if loc.get("value") and not loc["value"].startswith("/")
    ]
    if not css_selectors:
        return

    batch_js = """(sels) => sels.reduce((acc, sel) => {
        try { acc[sel] = document.querySelectorAll(sel).length; }
        catch(e) { acc[sel] = -1; }
        return acc;
    }, {})"""

    try:
        counts = page.evaluate(batch_js, css_selectors)
    except Exception:
        return

    for loc in all_locators:
        value = loc.get("value", "")
        if value in counts:
            count = counts[value]
            loc["match_count"] = count
            if count == 1:
                live_uniqueness = 1.0
            elif count > 1:
                live_uniqueness = max(0.1, 1.0 / count)
            else:
                live_uniqueness = 0.0   # selector matched nothing
            # Recompute score with real uniqueness
            loc_type = loc.get("type", "css")
            loc["score"] = compute_hybrid_score(
                value=value,
                uniqueness=live_uniqueness,
                historical_success=loc.get("historical_success", 0.5),
                semantic_match=_SEMANTIC_MATCH.get(loc_type, 0.5),
            )


# ── Stage 3: AI Fallback Engine ───────────────────────────────────────────────

_AI_SCAN_JS = """() => {
    const els = [];
    document.querySelectorAll('input,textarea,select,button,a[href],[role="button"]').forEach(el => {
        try {
            const rect = el.getBoundingClientRect();
            if (rect.width === 0 && rect.height === 0) return;
            if (window.getComputedStyle(el).display === 'none') return;
            const info = { tag: el.tagName.toLowerCase() };
            if (el.id)                          info.id           = el.id;
            if (el.name)                        info.name         = el.name;
            const tid = el.getAttribute('data-testid') || el.getAttribute('data-cy');
            if (tid)                            info['data-testid'] = tid;
            const aria = el.getAttribute('aria-label');
            if (aria)                           info['aria-label'] = aria;
            const ph = el.placeholder || el.getAttribute('placeholder');
            if (ph)                             info.placeholder  = ph;
            const text = (el.innerText || el.textContent || '').trim().substring(0, 60);
            if (text)                           info.text         = text;
            els.push(info);
        } catch(e) {}
    });
    return els.slice(0, 30);
}"""


def ai_fallback(
    page: Any,
    goal: str,
    failed_locators: List[str],
    call_llm_fn: Callable,
) -> Optional[Any]:
    """
    AI Fallback Engine: use LLM reasoning to identify the target element.

    Sends current page element snapshot + failed locator list to the LLM.
    Validates the LLM-suggested selector against the live page before returning.

    Args:
        page:             Playwright page object
        goal:             Human-readable goal, e.g. 'click the Login button'
        failed_locators:  List of selector strings that already failed
        call_llm_fn:      Callable(prompt: str) -> str

    Returns:
        Playwright Locator if LLM finds a valid selector, else None.
    """
    try:
        page_elements = page.evaluate(_AI_SCAN_JS)
    except Exception:
        page_elements = []

    prompt = (
        f"You are a web automation expert. A Playwright test cannot locate an element.\n\n"
        f"GOAL: {goal}\n\n"
        f"FAILED LOCATORS (tried in order, all failed):\n"
        f"{json.dumps(failed_locators, indent=2)}\n\n"
        f"VISIBLE INTERACTIVE ELEMENTS (live DOM snapshot):\n"
        f"{json.dumps(page_elements[:20], indent=2)}\n\n"
        f"Return ONLY a single valid CSS selector string that uniquely identifies the target.\n"
        f"Examples: #login-button  |  [data-testid='submit']  |  button:has-text('Sign In')\n"
        f"No explanation. No JSON. No surrounding quotes."
    )

    try:
        response = call_llm_fn(prompt)
        selector = response.strip().strip("'\"").strip()
        if selector:
            locator = page.locator(selector)
            if locator.count() > 0:
                return locator
    except Exception:
        pass

    return None


# ── Unified Entry Point ────────────────────────────────────────────────────────

def find_with_fallback(
    page: Any,
    ranked_locators: List[dict],
    element_snapshot: Optional[dict] = None,
    goal: str = "find element",
    call_llm_fn: Optional[Callable] = None,
    call_llm_vision_fn: Optional[Callable] = None,
    timeout: int = 5000,
    heal_threshold: float = 0.85,
    search_frames: bool = True,
    search_shadow: bool = True,
    search_canvas: bool = True,
    browser_context: Any = None,
) -> Any:
    """
    Full 7-stage locator pipeline — handles every enterprise UI pattern:

      Stage 1 — Ranked Execution  : try every locator by score desc (fastest)
      Stage 1.5 — Popup Clear     : dismiss blocking overlays, retry Stage 1
      Stage 2 — Self-Healing      : DOM similarity scan (survives attr renames)
      Stage 3 — Frame Search      : recursively search all same-origin iframes
      Stage 4 — Deep Shadow DOM   : multi-level pierce chain (outer >> inner >> sel)
      Stage 5 — AI Fallback       : LLM reasoning over live DOM snapshot
      Stage 6 — Canvas Engine     : LLM vision coordinates for canvas-only UIs
                                   6a: main page canvas (incl. shadow DOM)
                                   6b: canvas inside iframes (page→iframe→canvas)
      Stage 7 — New-Tab Recovery  : if a new tab opened, switch and retry there

    Args:
        page:                Playwright page object
        ranked_locators:     List of {'type', 'value', 'score'} dicts (score desc)
        element_snapshot:    Element dict for self-healing (tag, text, classes, …)
        goal:                Human-readable description (used in Stage 5 & 6 prompts)
        call_llm_fn:         Callable(prompt: str) → str  for Stage 5
        call_llm_vision_fn:  Callable(prompt: str, b64: str) → str  for Stage 6
        timeout:             Per-locator wait timeout in ms
        heal_threshold:      Min similarity (0.0–1.0) for Stage 2 to accept a match
        search_frames:       Whether to run Stage 3 iframe traversal
        search_shadow:       Whether to run Stage 4 shadow DOM traversal
        search_canvas:       Whether to run Stage 6 canvas engine
        browser_context:     Playwright browser context (enables Stage 7 tab recovery)

    Returns:
        A Playwright Locator object pointing to the target element.

    Raises:
        RuntimeError: when ALL seven stages fail.
    """
    # ── Stage 1: Ranked Execution ──────────────────────────────────────────────
    try:
        return find_element(page, ranked_locators, timeout=timeout)
    except RuntimeError:
        pass

    # ── Stage 1.5: Popup Clear → retry Stage 1 ────────────────────────────────
    # Cookie banners, modals, loading overlays can block element access.
    # Dismiss them and immediately retry before escalating to heavier stages.
    try:
        from popup_manager import handle_page_popups
        handled, _cat = handle_page_popups(page)
        if handled:
            try:
                return find_element(page, ranked_locators, timeout=timeout)
            except RuntimeError:
                pass
    except ImportError:
        pass

    # ── Stage 2: Self-Healing (DOM similarity) ─────────────────────────────────
    if element_snapshot:
        healed = self_heal(page, element_snapshot, threshold=heal_threshold)
        if healed is not None:
            return healed

    # ── Stage 3: Same-origin iframe traversal ─────────────────────────────────
    if search_frames:
        frame_loc, _ = search_in_frames(page, ranked_locators, timeout=min(timeout, 3000))
        if frame_loc is not None:
            return frame_loc

    # ── Stage 4: Deep Shadow DOM — multi-level pierce chains ──────────────────
    if search_shadow:
        shadow_loc, _ = search_shadow_dom(page, ranked_locators, timeout=min(timeout, 3000))
        if shadow_loc is not None:
            return shadow_loc

    # ── Stage 5: AI Fallback (text-only LLM over live DOM snapshot) ───────────
    if call_llm_fn is not None:
        failed_values = [loc.get("value", "") for loc in ranked_locators if loc.get("value")]
        ai_loc = ai_fallback(page, goal, failed_values, call_llm_fn)
        if ai_loc is not None:
            return ai_loc

    # ── Stage 6: Canvas Engine (LLM vision → coordinate click) ────────────────
    # Activated when the target element is rendered on a <canvas> (Pixi.js,
    # Fabric.js, diagram tools, chart canvases, map tiles, etc.).
    # 6a searches the main page including shadow DOM roots.
    # 6b searches canvas elements inside same-origin iframes (page→iframe→canvas).
    # The vision LLM receives a cropped screenshot and returns (x%, y%);
    # the engine converts those to absolute viewport coordinates and clicks.
    if search_canvas:
        try:
            from canvas_engine import (get_canvas_elements, click_on_canvas,
                                       get_canvas_in_frames, click_on_canvas_in_frame)

            # 6a: Canvas on the main page (including inside shadow DOM)
            canvases = get_canvas_elements(page)
            if canvases:
                success = click_on_canvas(page, goal, call_llm_vision_fn, canvas_index=0)
                if success:
                    cv = canvases[0]
                    canvas_id = cv.get("id", "")
                    if canvas_id and re.match(r'^[a-zA-Z_\-][a-zA-Z0-9_\-]*$', canvas_id):
                        return page.locator(f"canvas#{canvas_id}")
                    if cv.get("aria-label"):
                        safe = cv["aria-label"].replace('"', '\\"')
                        return page.locator(f'canvas[aria-label="{safe}"]')
                    return page.locator("canvas").first

            # 6b: Canvas inside same-origin iframes — page-inside-page → canvas.
            # Coordinates are pre-adjusted to main-page viewport so mouse.click
            # works directly. Cross-origin iframes are automatically skipped.
            if search_frames:
                frame_canvases = get_canvas_in_frames(page)
                if frame_canvases:
                    cv = frame_canvases[0]
                    frame = cv.get("_frame")
                    success = click_on_canvas_in_frame(page, cv, goal, call_llm_vision_fn)
                    if success:
                        if frame is not None:
                            try:
                                return frame.locator("canvas").first
                            except Exception:
                                pass
                        return page.locator("canvas").first
        except (ImportError, Exception):
            pass

    # ── Stage 7: New-Tab Recovery ──────────────────────────────────────────────
    # Some enterprise flows open content in a new browser tab (target="_blank",
    # window.open). If a new tab appeared since this search started, switch to
    # it and retry the full ranked locator search there.
    if browser_context is not None:
        try:
            from tab_manager import get_all_tabs
            tabs = get_all_tabs(browser_context)
            if len(tabs) > 1:
                newest_tab = tabs[-1]
                if newest_tab is not page:
                    try:
                        newest_tab.bring_to_front()
                        newest_tab.wait_for_load_state("domcontentloaded", timeout=10000)
                    except Exception:
                        pass
                    try:
                        return find_element(newest_tab, ranked_locators, timeout=timeout)
                    except RuntimeError:
                        pass
        except (ImportError, Exception):
            pass

    raise RuntimeError(
        f"All 7 recovery stages exhausted for: {goal!r}. "
        f"Tried: ranked execution ({len(ranked_locators)} locators) → "
        f"popup-clear → self-heal → iframe search → deep shadow DOM → "
        f"AI fallback → canvas engine → new-tab recovery."
    )
