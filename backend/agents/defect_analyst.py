"""
agents/defect_analyst.py — 10-Layer Enterprise Defect Detection & Analysis Engine

Layer 1 : Failure Detection          — structured capture from pytest output
Layer 2 : Multi-Source Evidence      — DOM + Accessibility + Visual + Network
Layer 3 : Root Cause Engine          — FailurePatternClassifier (multi-signal voting,
                                       not keyword lists) resolves TimeoutError ambiguity
Layer 4 : Semantic Page Validation   — SemanticPageValidator with page-archetype graphs
Layer 5 : Historical Learning        — defect_history hit-count weighting
Layer 6 : Defect Confidence Engine   — weighted formula, accessibility as first-class signal
Layer 7 : Defect Severity Engine     — Critical / High / Medium / Low
Layer 8 : Requirement Validation     — SemanticPageValidator (structural, not word presence)
Layer 9 : False Positive Filter      — second lightweight browser check
Layer 10: Auto Bug Report            — structured evidence-backed defect dict

Priority upgrades in this version:
  P1 — FailureSnapshotManager : reads DOM/A11y/screenshot captured at exact failure moment
  P2 — Playwright Trace        : trace.zip path attached to bug report (captured by conftest)
  P3 — Accessibility First-Class : ax signals drive root-cause patterns, not just confidence weight

Entry point:
    classify_and_report(session_id, page_name, base_url,
                        pytest_output, config, attempt) -> list[dict]
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log

try:
    import networkx as nx
    _HAS_NX = True
except ImportError:
    _HAS_NX = False

import concurrent.futures as _futures


def _run_sync_playwright_in_thread(fn, *args, timeout_s: int = 60):
    """Run a callable that uses sync_playwright in a dedicated thread.

    Playwright's sync API cannot be used inside an asyncio event loop.
    Wrapping in a ThreadPoolExecutor gives it a fresh OS thread with its
    own event loop so it works regardless of the calling context.
    """
    with _futures.ThreadPoolExecutor(max_workers=1) as _exe:
        future = _exe.submit(fn, *args)
        return future.result(timeout=timeout_s)

# ── Severity Classification Rules ─────────────────────────────────────────────

_CRITICAL_KEYWORDS = [
    "login", "logout", "authentication", "auth", "register", "signup",
    "payment", "checkout", "cart", "purchase", "order", "password",
    "account", "security", "crash", "500", "503", "internal server error",
]
_HIGH_KEYWORDS = [
    "submit", "save", "create", "update", "delete", "dashboard",
    "profile", "settings", "search", "filter", "navigation",
]
_LOW_KEYWORDS = [
    "tooltip", "hover", "animation", "color", "font", "style",
    "alignment", "margin", "padding", "placeholder",
]

_ROOT_CAUSE_SEVERITY_FLOOR = {
    "backend_defect":    "High",
    "ui_defect":         "Medium",
    "performance_defect":"Medium",
    "automation_failure":"Low",
    "data_defect":       "Low",
    "environment_defect":"Medium",
    "flaky_test":        "Low",
}
_ROOT_CAUSE_LABELS = {
    "automation_failure": "Automation Failure",
    "ui_defect":          "UI Defect",
    "backend_defect":     "Backend Defect",
    "performance_defect": "Performance Defect",
    "data_defect":        "Data / Validation Defect",
    "environment_defect": "Environment / Network Issue",
    "flaky_test":         "Flaky / Non-Deterministic Test",
}
_SEV_ORDER = {"Critical": 4, "High": 3, "Medium": 2, "Low": 1}


# ═════════════════════════════════════════════════════════════════════════════
# PRIORITY 1 — Failure Snapshot Manager
# ═════════════════════════════════════════════════════════════════════════════

class FailureSnapshotManager:
    """
    Reads failure-moment evidence captured by conftest.py's pytest_runtest_makereport hook.

    Files written at the EXACT moment of test failure (not post-hoc):
      snapshots/{test_name}_manifest_{ts}.json   — url, title, error, metadata
      snapshots/{test_name}_dom_{ts}.html         — full page HTML
      snapshots/{test_name}_ax_{ts}.json          — Playwright accessibility tree
      snapshots/{test_name}_shot_{ts}.png         — screenshot
      traces/{test_name}_trace.zip                — Playwright trace (if --tracing used)
    """

    def __init__(self, session_id: str, page_name: str):
        base = Path(_BACKEND) / f"output/{session_id}/{page_name}"
        self.snap_dir  = base / "snapshots"
        self.trace_dir = base / "traces"
        self._session_id = session_id
        self._page_name  = page_name

    def get(self, test_name: str) -> Dict:
        """Return failure-moment snapshot for a test function, or {} if not captured."""
        if not self.snap_dir.exists():
            return {}

        clean = re.sub(r"[^\w]", "_", test_name)[:60]

        # Find latest manifest for this test
        manifests = sorted(self.snap_dir.glob(f"{clean}_manifest_*.json"))
        if not manifests:
            manifests = sorted(self.snap_dir.glob("*_manifest_*.json"))
        if not manifests:
            return {}

        latest = manifests[-1]
        ts_m   = re.search(r"_(\d+)\.json$", latest.name)
        ts     = ts_m.group(1) if ts_m else ""

        snap: Dict = {}

        # Manifest
        try:
            snap["manifest"] = json.loads(latest.read_text(encoding="utf-8"))
        except Exception:
            snap["manifest"] = {}

        # DOM text (strip HTML tags for signal extraction)
        dom_path = self.snap_dir / f"{clean}_dom_{ts}.html"
        if dom_path.exists():
            try:
                raw  = dom_path.read_text(encoding="utf-8", errors="replace")[:80000]
                text = re.sub(r"<[^>]+>", " ", raw)
                snap["dom_text"]     = " ".join(text.split())[:3000]
                snap["dom_html_path"] = str(dom_path)
            except Exception:
                pass

        # Accessibility snapshot JSON
        ax_path = self.snap_dir / f"{clean}_ax_{ts}.json"
        if ax_path.exists():
            try:
                snap["ax_snapshot"] = json.loads(ax_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        # Screenshot
        shot_path = self.snap_dir / f"{clean}_shot_{ts}.png"
        if shot_path.exists():
            snap["screenshot_path"] = str(shot_path)

        # Playwright trace
        trace_candidates = [
            self.trace_dir / f"{clean}_trace.zip",
            self.trace_dir / "trace.zip",
        ]
        for tc in trace_candidates:
            if tc.exists():
                snap["trace_path"] = str(tc)
                break
        if "trace_path" not in snap:
            # pytest-playwright --tracing output
            for zf in (Path(_BACKEND) / f"output/{self._session_id}").rglob("trace.zip"):
                snap["trace_path"] = str(zf)
                break

        return snap


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 3 — Failure Pattern Classifier  (replaces keyword lists)
# ═════════════════════════════════════════════════════════════════════════════

class FailurePatternClassifier:
    """
    Multi-signal root-cause voting system.

    Each pattern examines a combination of:
      DOM state + Accessibility tree + Network responses + Failure info + Snapshot

    A TimeoutError, for example, produces DIFFERENT root causes depending on context:
      - Element keywords visible in DOM  → automation_failure  (locator strategy wrong)
      - aria-modal / dialog present      → automation_failure  (popup was blocking)
      - aria-busy=true                   → automation_failure  (page not stable)
      - HTTP 5xx in network log          → backend_defect      (server crashed)
      - All requests took >5s            → performance_defect  (slow backend)
      - No DOM elements loaded           → environment_defect  (page never loaded)
      - Element absent everywhere        → ui_defect           (UI was removed)

    Multiple patterns vote; winners accumulate confidence.
    Final winner = root_cause with highest aggregate confidence.
    Count bonus: 0.05 per additional agreeing pattern (max +0.10).
    """

    def classify(
        self,
        failure: dict,
        evidence: dict,
        network_responses: List[dict],
        snapshot: dict = None,
    ) -> Tuple[str, str, Dict[str, float]]:
        """
        Returns (root_cause_key, explanation, scores_dict).
        scores_dict maps each root_cause → aggregate confidence.
        """
        dom = evidence.get("dom", {})
        acc = evidence.get("accessibility", {})
        snap = snapshot or {}

        votes: Dict[str, List[Tuple[float, str]]] = {}
        for rc, conf, expl in self._run_patterns(failure, dom, acc, network_responses, snap):
            votes.setdefault(rc, []).append((conf, expl))

        if not votes:
            return ("automation_failure",
                    "No pattern matched — defaulting to automation failure review",
                    {"automation_failure": 0.40})

        # Aggregate: max_conf per RC + count bonus
        scores: Dict[str, float] = {}
        for rc, vs in votes.items():
            max_c  = max(v[0] for v in vs)
            bonus  = min(0.05 * (len(vs) - 1), 0.10)
            scores[rc] = round(min(1.0, max_c + bonus), 3)

        best_rc   = max(scores, key=scores.__getitem__)
        best_expl = max(votes[best_rc], key=lambda x: x[0])[1]
        return best_rc, best_expl, scores

    # ── Internal pattern runner ────────────────────────────────────────────

    def _run_patterns(
        self, failure: dict, dom: dict, acc: dict,
        net: List[dict], snap: dict
    ) -> Iterator[Tuple[str, float, str]]:
        yield from self._p_backend_http(net)
        yield from self._p_performance_timeout(failure, net)
        yield from self._p_modal_blocking(failure, dom, acc)
        yield from self._p_loading_overlay(failure, dom, acc)
        yield from self._p_element_absent(failure, dom)
        yield from self._p_element_present_wrong_locator(failure, dom)
        yield from self._p_page_not_loaded(dom, net)
        yield from self._p_ax_validation_error(failure, acc)
        yield from self._p_assertion_wrong_state(failure, dom, acc)
        yield from self._p_network_failure(failure)
        yield from self._p_wrong_page(failure, dom)
        yield from self._p_snapshot_drift(snap, dom)

    # ── Pattern 1: Backend HTTP errors ────────────────────────────────────

    def _p_backend_http(self, net: List[dict]) -> Iterator[Tuple[str, float, str]]:
        s5xx = [r for r in net if r.get("status", 0) >= 500]
        s4xx = [r for r in net if 400 <= r.get("status", 0) < 500]
        if s5xx:
            r = s5xx[0]
            yield ("backend_defect", 0.95,
                   f"HTTP {r['status']} server error on {r['url'][:70]}")
        if s4xx:
            r = s4xx[0]
            rc = "backend_defect"
            conf = 0.82
            if r.get("status") == 404:
                rc = "ui_defect"
                conf = 0.72
            yield (rc, conf, f"HTTP {r['status']} on {r['url'][:70]}")

    # ── Pattern 2: Performance timeout ────────────────────────────────────

    def _p_performance_timeout(
        self, failure: dict, net: List[dict]
    ) -> Iterator[Tuple[str, float, str]]:
        is_timeout = "timeout" in (failure.get("error_msg") or "").lower()
        slow  = [r for r in net if r.get("duration_ms", 0) > 5000]
        vslow = [r for r in net if r.get("duration_ms", 0) > 10000]
        if vslow and is_timeout:
            r = vslow[0]
            yield ("performance_defect", 0.92,
                   f"Request took {r['duration_ms']}ms (>10 s) — Playwright timed out waiting for slow response")
        elif slow and is_timeout:
            r = slow[0]
            yield ("performance_defect", 0.79,
                   f"Request took {r['duration_ms']}ms (>5 s) on {r['url'][:60]}")

    # ── Pattern 3: Modal / dialog blocking ────────────────────────────────

    def _p_modal_blocking(
        self, failure: dict, dom: dict, acc: dict
    ) -> Iterator[Tuple[str, float, str]]:
        is_timeout = "timeout" in (failure.get("error_msg") or "").lower()
        vt = (dom.get("visible_text") or "").lower()

        ax_alerts  = [str(a).lower() for a in acc.get("alerts", [])]
        ax_dismiss = any(k in " ".join(ax_alerts) for k in ("close", "dismiss", "accept", "cookie", "consent"))

        modal_in_dom = any(k in vt for k in ("aria-modal", "[role=dialog]", "modal-overlay"))
        modal_msgs   = any("modal" in m.lower() or "dialog" in m.lower()
                           for m in dom.get("messages", []))

        if is_timeout and (modal_in_dom or modal_msgs or ax_dismiss):
            yield ("automation_failure", 0.87,
                   "Modal/dialog detected during test — UI interrupt was blocking element interaction. "
                   "Ensure popup_manager handles this overlay type")

    # ── Pattern 4: Loading overlay / aria-busy ────────────────────────────

    def _p_loading_overlay(
        self, failure: dict, dom: dict, acc: dict
    ) -> Iterator[Tuple[str, float, str]]:
        is_timeout = "timeout" in (failure.get("error_msg") or "").lower()
        vt = (dom.get("visible_text") or "").lower()

        has_loading  = any(k in vt for k in ("loading...", "please wait", "spinner", "aria-busy"))
        focusable    = acc.get("focusable_elements", -1)
        overlay_lock = focusable == 0 and dom.get("element_count", 0) > 20

        if is_timeout and (has_loading or overlay_lock):
            yield ("automation_failure", 0.83,
                   "Loading overlay or aria-busy detected — page was not fully stable. "
                   "Increase smart_wait stable_ms or add explicit wait_for_element_ready()")
        elif has_loading or overlay_lock:
            yield ("performance_defect", 0.68,
                   "Loading indicator still visible — page taking too long to stabilise")

    # ── Pattern 5: Element semantically absent from DOM ───────────────────

    def _p_element_absent(
        self, failure: dict, dom: dict
    ) -> Iterator[Tuple[str, float, str]]:
        sel = failure.get("failed_selector") or ""
        if not sel:
            return

        words = [w.lower() for w in re.sub(r"['\"\[\]()=*#.>~+@]", " ", sel).split()
                 if len(w) > 2 and w not in (
                     "css", "xpath", "class", "data", "type", "role", "id",
                     "testid", "aria", "label", "name", "placeholder")]
        if not words:
            return

        vt        = (dom.get("visible_text") or "").lower()
        btn_text  = " ".join(b.get("text", "").lower() for b in dom.get("buttons", []))
        inp_names = " ".join(i.get("name", "").lower() for i in dom.get("inputs", []))
        all_text  = vt + " " + btn_text + " " + inp_names

        ratio = sum(1 for w in words if w in all_text) / len(words)
        ec    = dom.get("element_count", 0)

        if ratio < 0.25 and ec > 15:
            yield ("ui_defect", 0.87,
                   f"Selector '{sel[:60]}' content absent from loaded DOM "
                   f"({int(ratio*100)}% word match) — element likely removed or renamed")
        elif ratio < 0.25 and 0 < ec <= 15:
            yield ("environment_defect", 0.72,
                   f"Page barely loaded ({ec} elements) and target element absent — possible load failure")

    # ── Pattern 6: Element present but locator fails ───────────────────────

    def _p_element_present_wrong_locator(
        self, failure: dict, dom: dict
    ) -> Iterator[Tuple[str, float, str]]:
        sel = failure.get("failed_selector") or ""
        if not sel:
            return

        words = [w.lower() for w in re.sub(r"['\"\[\]()=*#.>~+@]", " ", sel).split()
                 if len(w) > 2 and w not in (
                     "css", "xpath", "class", "data", "type", "role", "id",
                     "testid", "aria", "label", "name")]
        if not words:
            return

        is_timeout = "timeout" in (failure.get("error_msg") or "").lower()
        vt        = (dom.get("visible_text") or "").lower()
        btn_text  = " ".join(b.get("text", "").lower() for b in dom.get("buttons", []))
        ratio = sum(1 for w in words if w in vt + " " + btn_text) / len(words)

        if ratio >= 0.5 and is_timeout and dom.get("element_count", 0) > 15:
            yield ("automation_failure", 0.88,
                   f"Content of selector '{sel[:60]}' IS visible ({int(ratio*100)}% match) "
                   f"but Playwright timed out — CSS attribute / ID changed, update locator strategy")

    # ── Pattern 7: Page did not load ─────────────────────────────────────

    def _p_page_not_loaded(
        self, dom: dict, net: List[dict]
    ) -> Iterator[Tuple[str, float, str]]:
        ec = dom.get("element_count", -1)
        if ec == 0 and not net:
            yield ("environment_defect", 0.92,
                   "Page is completely empty and zero network requests — browser failed to reach server")
        elif 0 < ec <= 5:
            yield ("environment_defect", 0.74,
                   f"Page barely loaded ({ec} DOM elements) — probable network or environment failure")

    # ── Pattern 8 (PRIORITY 3): Accessibility tree validation errors ───────
    # Accessibility is now a first-class signal, not just a confidence weight.

    def _p_ax_validation_error(
        self, failure: dict, acc: dict
    ) -> Iterator[Tuple[str, float, str]]:
        """
        accessibility.snapshot() reveals validation / data state that raw DOM misses.
        aria-invalid, aria-errormessage, role=alert with error text → data_defect.
        """
        acc_errors = acc.get("errors", [])
        acc_alerts = acc.get("alerts", [])
        all_ax     = " ".join(acc_errors + acc_alerts).lower()

        val_signals = ["required", "invalid", "format", "must be", "please enter",
                       "cannot be", "already exists", "too short", "too long",
                       "enter a valid", "field is required"]
        matches = [k for k in val_signals if k in all_ax]

        is_assertion = "assertion" in (failure.get("error_type") or "").lower()

        if matches and is_assertion:
            yield ("data_defect", 0.88,
                   f"Accessibility validation signals: {matches[:3]} — "
                   f"page shows validation errors: {acc_errors[:2] or acc_alerts[:2]}")
        elif matches:
            yield ("data_defect", 0.75,
                   f"Accessibility validation signals without assertion: {matches[:3]}")

        # role=alert is the A11y gold standard for "something went wrong"
        alert_texts = [str(a) for a in acc_alerts if len(str(a)) > 3]
        if alert_texts and not matches:
            # Alert present but not specifically validation → UI defect
            yield ("ui_defect", 0.72,
                   f"role=alert active with: '{alert_texts[0][:80]}' — page reporting an error state")

    # ── Pattern 9: AssertionError on loaded page ──────────────────────────

    def _p_assertion_wrong_state(
        self, failure: dict, dom: dict, acc: dict
    ) -> Iterator[Tuple[str, float, str]]:
        if "assertion" not in (failure.get("error_type") or "").lower():
            return
        if dom.get("element_count", 0) < 10:
            return

        acc_alerts  = acc.get("alerts", [])
        dom_msgs    = dom.get("messages", [])
        first_alert = (acc_alerts[:1] or dom_msgs[:1] or ["unknown state"])[0]

        if acc_alerts or dom_msgs:
            yield ("ui_defect", 0.84,
                   f"Assertion failed on loaded page. "
                   f"Page reports: '{str(first_alert)[:80]}'")
        else:
            yield ("ui_defect", 0.74,
                   "Assertion failed on loaded page — application in unexpected state")

    # ── Pattern 10: Network / DNS failure ────────────────────────────────

    def _p_network_failure(
        self, failure: dict
    ) -> Iterator[Tuple[str, float, str]]:
        err = (failure.get("error_msg") or "").lower()
        dns_signals = ["connection refused", "net::err", "enetunreach",
                       "getaddrinfo", "econnrefused", "dns", "enotfound",
                       "network error", "failed to fetch", "err_name_not_resolved"]
        if any(k in err for k in dns_signals):
            yield ("environment_defect", 0.93,
                   "Network / DNS failure — application server unreachable, not an app defect")

    # ── Pattern 11: Wrong page loaded ────────────────────────────────────

    def _p_wrong_page(
        self, failure: dict, dom: dict
    ) -> Iterator[Tuple[str, float, str]]:
        if "assertion" not in (failure.get("error_type") or "").lower():
            return

        hdgs  = [h.lower() for h in dom.get("headings", [])]
        title = dom.get("title", "").lower()
        wrong = ["login", "sign in", "404", "not found", "access denied", "forbidden",
                 "permission", "unauthorized", "error", "403", "401"]

        is_wrong = any(k in title or any(k in h for h in hdgs) for k in wrong)
        if is_wrong:
            label = title or (hdgs[0] if hdgs else "?")
            yield ("ui_defect", 0.82,
                   f"Wrong page loaded: '{label[:60]}' — navigation failure or auth redirect")

    # ── Pattern 12: Failure-moment snapshot drift ─────────────────────────

    def _p_snapshot_drift(
        self, snap: dict, live_dom: dict
    ) -> Iterator[Tuple[str, float, str]]:
        """
        Compare failure-moment DOM (from conftest hook) with live re-navigation.
        Significant drift → flaky test (state changed between runs).
        """
        snap_text = (snap.get("dom_text") or "").lower()
        live_text = (live_dom.get("visible_text") or "").lower()
        if not snap_text or not live_text or len(snap_text) < 50:
            return

        snap_words = set(snap_text.split())
        live_words = set(live_text.split())
        union = snap_words | live_words
        if not union:
            return

        overlap = len(snap_words & live_words) / len(union)
        if overlap < 0.25:
            yield ("flaky_test", 0.72,
                   f"Failure-moment DOM significantly differs from live page "
                   f"(Jaccard overlap {int(overlap*100)}%) — non-deterministic state or race condition")


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 4/8 — Semantic Page Validator  (replaces word-presence matching)
# ═════════════════════════════════════════════════════════════════════════════

class SemanticPageValidator:
    """
    Validates page STRUCTURE against known page-type archetypes,
    not just keyword presence.

    Archetype checks run on the NetworkX graph + DOM/accessibility evidence:
      - Heading keywords for this page type
      - Required input types (password input → login page)
      - Minimum interactive elements (dashboard has many, login few)
      - Landmark roles (main, navigation → content page)
      - Link density (navigation-heavy → dashboard / content, not form page)

    This catches cases like:
      - "dashboard" not present in text BUT page has nav + multiple sections → dashboard confirmed
      - "dashboard" in URL BUT page only shows login form → navigation failure
    """

    _ARCHETYPES: Dict[str, dict] = {
        "dashboard": {
            "triggers":     ["dashboard", "overview", "summary", "home", "welcome back"],
            "heading_contains": ["dashboard", "overview", "summary", "welcome", "home"],
            "min_links":    3,
            "min_headings": 1,
            "min_interactive": 2,
            "landmarks":    ["navigation", "main"],
        },
        "login": {
            "triggers":     ["login", "sign in", "sign-in", "log in", "authenticate"],
            "heading_contains": ["login", "sign in", "welcome", "enter"],
            "has_password": True,
            "min_inputs":   2,
            "max_inputs":   4,
            "min_buttons":  1,
        },
        "register": {
            "triggers":     ["register", "signup", "sign up", "create account", "join"],
            "heading_contains": ["register", "sign up", "create", "join"],
            "min_inputs":   3,
            "min_buttons":  1,
        },
        "profile": {
            "triggers":     ["profile", "account", "my account", "settings", "preferences"],
            "heading_contains": ["profile", "account", "settings", "my account"],
            "min_inputs":   1,
        },
        "checkout": {
            "triggers":     ["checkout", "payment", "billing", "order"],
            "heading_contains": ["checkout", "payment", "billing", "order"],
            "min_inputs":   3,
        },
        "form": {
            "triggers":     ["form", "submit", "fill in"],
            "min_inputs":   2,
            "min_buttons":  1,
        },
        "error_page": {
            "triggers":     ["error", "not found", "403", "404", "500", "forbidden", "unauthorized"],
            "heading_contains": ["error", "not found", "forbidden", "oops", "sorry", "wrong"],
        },
    }

    def detect_intent(self, text: str) -> str:
        """Identify which page archetype the requirement is describing."""
        lower = text.lower()
        for archetype, cfg in self._ARCHETYPES.items():
            if any(t in lower for t in cfg["triggers"]):
                return archetype
        return "unknown"

    def validate(
        self,
        graph: Any,
        dom_ev: dict,
        acc_ev: dict,
        requirement: str,
    ) -> Tuple[Optional[bool], float, str]:
        """
        Returns (matches: True/False/None, confidence: 0.0-1.0, explanation).
        None = no archetype recognised; fall back to word presence.
        """
        intent = self.detect_intent(requirement)
        if intent == "unknown":
            return self._word_fallback(requirement, dom_ev)
        arch = self._ARCHETYPES[intent]
        return self._check_archetype(arch, intent, graph, dom_ev, acc_ev)

    def _check_archetype(
        self, arch: dict, intent: str,
        graph: Any, dom_ev: dict, acc_ev: dict
    ) -> Tuple[Optional[bool], float, str]:
        passed = 0
        total  = 0
        notes: List[str] = []

        hdgs  = [h.lower() for h in dom_ev.get("headings", [])]
        title = dom_ev.get("title", "").lower()

        # ── Heading / title keywords ───────────────────────────────────────
        hkws = arch.get("heading_contains", [])
        if hkws:
            total += 1
            hits = [k for k in hkws if any(k in h for h in hdgs) or k in title]
            if hits:
                passed += 1
                notes.append(f"heading/title matches {intent}: '{hits[0]}'")
            else:
                notes.append(f"no heading matches for {intent}")

        # ── Password input (login-specific) ────────────────────────────────
        if arch.get("has_password"):
            total += 1
            has_pwd = any(i.get("type") == "password" for i in dom_ev.get("inputs", []))
            if has_pwd:
                passed += 1
                notes.append("password input confirmed")
            else:
                notes.append("no password input (not a login page?)")

        # ── Input count ────────────────────────────────────────────────────
        n_inputs = len(dom_ev.get("inputs", []))
        if "min_inputs" in arch:
            total += 1
            if n_inputs >= arch["min_inputs"]:
                passed += 1
                notes.append(f"{n_inputs} inputs (≥{arch['min_inputs']} OK)")
            else:
                notes.append(f"only {n_inputs} inputs (need ≥{arch['min_inputs']})")
        if "max_inputs" in arch:
            total += 1
            if n_inputs <= arch["max_inputs"]:
                passed += 1

        # ── Button count ───────────────────────────────────────────────────
        n_btns = len(dom_ev.get("buttons", []))
        if "min_buttons" in arch:
            total += 1
            if n_btns >= arch["min_buttons"]:
                passed += 1

        # ── Link density ───────────────────────────────────────────────────
        n_links = len(dom_ev.get("links", []))
        if "min_links" in arch:
            total += 1
            if n_links >= arch["min_links"]:
                passed += 1
                notes.append(f"{n_links} navigation links")
            else:
                notes.append(f"only {n_links} links (need ≥{arch['min_links']})")

        # ── ARIA landmark roles ────────────────────────────────────────────
        required_landmarks = arch.get("landmarks", [])
        if required_landmarks and acc_ev.get("landmarks"):
            total += 1
            actual = [l.lower() for l in acc_ev.get("landmarks", [])]
            found  = [l for l in required_landmarks if l in actual]
            if len(found) == len(required_landmarks):
                passed += 1
                notes.append(f"landmarks present: {found}")
            else:
                missing = [l for l in required_landmarks if l not in actual]
                notes.append(f"missing landmarks: {missing}")

        # ── Minimum interactive elements ───────────────────────────────────
        min_ia = arch.get("min_interactive")
        if min_ia is not None:
            total += 1
            if acc_ev.get("focusable_elements", 0) >= min_ia:
                passed += 1

        # ── NetworkX graph structural check ───────────────────────────────
        if _HAS_NX and isinstance(graph, nx.DiGraph) and graph.number_of_nodes() > 1:
            total += 1
            node_types = [graph.nodes[n].get("type", "") for n in graph.nodes]
            has_interactive = any(t in ("button", "input") for t in node_types)
            if intent in ("dashboard", "profile"):
                has_content = sum(1 for t in node_types if t == "heading") >= 1
                if has_content:
                    passed += 1
            elif has_interactive:
                passed += 1

        if total == 0:
            return None, 0.5, "No structural checks applicable for this archetype"

        ratio = passed / total
        conf  = round(0.40 + ratio * 0.55, 3)
        summary = f"Archetype '{intent}': {passed}/{total} checks passed — " + "; ".join(notes[:3])

        if ratio >= 0.55:
            return True, conf, summary
        else:
            return False, round(1.0 - conf + 0.08, 3), f"Page does NOT match '{intent}' — {summary}"

    def _word_fallback(
        self, requirement: str, dom_ev: dict
    ) -> Tuple[Optional[bool], float, str]:
        """Word presence fallback for unrecognised requirements."""
        stop = {"page", "that", "this", "with", "from", "should", "must",
                "user", "into", "when", "then", "after", "have", "been"}
        words = [w for w in re.findall(r"\b[a-z]{4,}\b", requirement.lower()) if w not in stop]
        if not words:
            return None, 0.5, "Requirement too vague to validate automatically"

        all_text = (dom_ev.get("visible_text", "") + " " +
                    " ".join(dom_ev.get("headings", []))).lower()
        matched = [w for w in words if w in all_text]
        ratio   = len(matched) / len(words)

        if ratio >= 0.5:
            return True, round(0.45 + ratio * 0.30, 3), f"Keywords found: {matched[:3]}"
        missing = [w for w in words if w not in all_text]
        return False, round(0.35 + (1 - ratio) * 0.25, 3), f"Keywords missing: {missing[:4]}"


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 1 — Failure Detection
# ═════════════════════════════════════════════════════════════════════════════

def parse_pytest_failures(output: str) -> List[Dict]:
    """Parse pytest -v --tb=long output into structured FailureInfo list."""
    failures = []
    lines = output.split("\n")
    current_test: Optional[Dict] = None
    current_block: List[str] = []
    test_durations: Dict[str, float] = {}

    for line in lines:
        dm = re.search(r"(PASSED|FAILED|ERROR)\s+[\w./]+::([\w]+)\s.*?([\d.]+)s", line)
        if dm:
            test_durations[dm.group(2)] = float(dm.group(3))

        fm = re.match(r"FAILED\s+([\w./]+)::([\w]+)\s*[-–]?\s*(.*)", line)
        if fm:
            if current_test and current_block:
                failures.append(_build_failure(current_test, current_block, test_durations))
            current_test = {"file": fm.group(1), "name": fm.group(2), "inline": fm.group(3)}
            current_block = [line]
            continue

        em = re.match(r"ERROR\s+([\w./]+)::([\w]+)", line)
        if em:
            if current_test and current_block:
                failures.append(_build_failure(current_test, current_block, test_durations))
            current_test = {"file": em.group(1), "name": em.group(2), "inline": "ERROR"}
            current_block = [line]
            continue

        if current_test:
            current_block.append(line)

    if current_test and current_block:
        failures.append(_build_failure(current_test, current_block, test_durations))

    seen: set = set()
    unique = []
    for f in failures:
        if f["test_name"] not in seen:
            seen.add(f["test_name"])
            unique.append(f)
    return unique


def _build_failure(meta: dict, block: List[str], durations: dict) -> dict:
    text = "\n".join(block)

    error_type = "UnknownError"
    for et in ["TimeoutError", "AssertionError", "AttributeError",
               "ImportError", "SyntaxError", "ValueError", "RuntimeError",
               "PlaywrightTimeoutError", "LocatorError"]:
        if et.lower() in text.lower():
            error_type = et
            break

    sel_m = re.search(
        r'(?:waiting for selector|locator|selector)\s+["\']([^"\']{3,80})["\']',
        text, re.I)
    sel2  = re.search(r'selector=\s*["\']([^"\']{3,80})["\']', text, re.I)
    failed_selector = (sel_m.group(1) if sel_m else
                       sel2.group(1) if sel2 else None)

    e_lines   = [l.lstrip("E ").strip() for l in block if l.strip().startswith("E ")]
    error_msg = " | ".join(e_lines[:6]) or meta.get("inline", "")

    return {
        "test_name":       f"{meta['file']}::{meta['name']}",
        "function_name":   meta["name"],
        "error_type":      error_type,
        "error_msg":       error_msg[:500],
        "failed_selector": failed_selector,
        "step_hint":       meta["name"].replace("test_", "").replace("_", " "),
        "duration_s":      durations.get(meta["name"], 0.0),
        "raw_block":       "\n".join(block[:30]),
    }


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 2 — Multi-Source Evidence Collection
# ═════════════════════════════════════════════════════════════════════════════

_DOM_EVIDENCE_JS = """() => {
    const visible = el => {
        const r = el.getBoundingClientRect();
        const s = window.getComputedStyle(el);
        return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'&&parseFloat(s.opacity)>0.05;
    };
    const text = el => (el.textContent||'').trim().replace(/\\s+/g,' ').slice(0,80);
    return {
        title:      document.title,
        url:        location.href,
        buttons:    [...document.querySelectorAll('button,[role=button],[type=submit],[type=button]')]
                        .slice(0,30).map(el=>({text:text(el),visible:visible(el),
                            disabled:el.disabled||el.getAttribute('aria-disabled')==='true'})),
        inputs:     [...document.querySelectorAll('input,textarea,select')]
                        .slice(0,20).map(el=>({name:el.name||el.id||el.placeholder||'',
                            type:el.type||el.tagName.toLowerCase(),visible:visible(el),required:el.required,
                            value:el.type==='password'?'[hidden]':el.value.slice(0,30)})),
        headings:   [...document.querySelectorAll('h1,h2,h3,[role=heading]')]
                        .slice(0,10).map(el=>text(el)).filter(Boolean),
        messages:   [...document.querySelectorAll('[role=alert],[class*=error],[class*=message],[class*=notification],[class*=toast],[class*=banner]')]
                        .slice(0,10).map(el=>text(el)).filter(Boolean),
        links:      [...document.querySelectorAll('a[href]')].slice(0,20).map(el=>({text:text(el),href:el.href.slice(0,80)})),
        forms:      [...document.querySelectorAll('form')].length,
        element_count: document.querySelectorAll('*').length,
        visible_text: (document.body.innerText||'').replace(/\\s+/g,' ').slice(0,800),
    };
}"""

_ACCESSIBILITY_JS = """() => {
    const alerts = [...document.querySelectorAll('[role=alert],[role=status],[aria-live]')]
        .map(el=>(el.textContent||'').trim()).filter(Boolean).slice(0,10);
    const landmarks = [...document.querySelectorAll('[role=main],[role=navigation],[role=banner],[role=contentinfo],[role=complementary]')]
        .map(el=>el.getAttribute('role')).filter(Boolean);
    const errors = [...document.querySelectorAll('[aria-invalid=true],[class*=error],[id*=error]')]
        .map(el=>(el.textContent||el.getAttribute('aria-errormessage')||'').trim())
        .filter(Boolean).slice(0,8);
    const ariabusy = [...document.querySelectorAll('[aria-busy=true]')].length;
    const focusable = [...document.querySelectorAll('button:not([disabled]),input:not([disabled]),[tabindex]:not([tabindex="-1"])')].length;
    return { alerts, landmarks, errors, focusable_elements:focusable, aria_busy_count:ariabusy };
}"""


def _collect_dom_evidence(page: Any) -> Dict:
    try:
        return page.evaluate(_DOM_EVIDENCE_JS)
    except Exception as e:
        return {"title": "", "buttons": [], "inputs": [], "headings": [],
                "messages": [], "links": [], "forms": 0, "element_count": 0,
                "visible_text": "", "url": "", "error": str(e)}


def _collect_accessibility_evidence(page: Any) -> Dict:
    js_ev: Dict = {}
    try:
        js_ev = page.evaluate(_ACCESSIBILITY_JS)
    except Exception:
        pass

    ax: Dict = {}
    try:
        ax = page.accessibility.snapshot() or {}
    except Exception:
        pass

    return {
        "alerts":            js_ev.get("alerts", []),
        "landmarks":         js_ev.get("landmarks", []),
        "errors":            js_ev.get("errors", []),
        "focusable_elements":js_ev.get("focusable_elements", 0),
        "aria_busy_count":   js_ev.get("aria_busy_count", 0),
        "ax_root_role":      ax.get("role", ""),
        "ax_root_name":      ax.get("name", ""),
        "ax_children_count": len(ax.get("children", [])),
    }


def _collect_visual_evidence(page: Any, session_id: str,
                              page_name: str, attempt: int) -> Dict:
    out_dir = (Path(_BACKEND) / f"output/{session_id}/{page_name}/screenshots").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    screenshot_path = ""
    try:
        sp = str(out_dir / f"defect_evidence_attempt_{attempt}.png")
        page.screenshot(path=sp, full_page=True)
        screenshot_path = sp
    except Exception:
        pass

    dom_text = ""
    try:
        dom_text = " ".join((page.evaluate("() => document.body.innerText || ''")).split())[:1000]
    except Exception:
        pass

    ocr_text = dom_text
    if screenshot_path:
        try:
            import pytesseract
            from PIL import Image
            ocr_text = pytesseract.image_to_string(Image.open(screenshot_path))[:500]
        except ImportError:
            pass
        except Exception:
            pass

    return {
        "screenshot_path": screenshot_path,
        "extracted_text":  ocr_text or dom_text,
        "page_title_visual": "",
    }


def _setup_network_capture(page: Any) -> Tuple[List, Dict]:
    responses: List[Dict] = []
    timings: Dict[str, float] = {}

    def _on_request(req):
        timings[req.url] = time.time()

    def _on_response(resp):
        start       = timings.get(resp.request.url, time.time())
        duration_ms = round((time.time() - start) * 1000, 1)
        responses.append({
            "url":         resp.url[:120],
            "status":      resp.status,
            "method":      resp.request.method,
            "duration_ms": duration_ms,
            "is_error":    resp.status >= 400,
        })

    try:
        page.on("request",  _on_request)
        page.on("response", _on_response)
    except Exception:
        pass
    return responses, timings


def collect_all_evidence(page: Any, session_id: str,
                         page_name: str, attempt: int) -> Dict:
    return {
        "dom":           _collect_dom_evidence(page),
        "accessibility": _collect_accessibility_evidence(page),
        "visual":        _collect_visual_evidence(page, session_id, page_name, attempt),
    }


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 4 — Semantic Graph Builder  (used by SemanticPageValidator)
# ═════════════════════════════════════════════════════════════════════════════

def build_semantic_graph(dom_ev: dict) -> Any:
    if _HAS_NX:
        G = nx.DiGraph()
        G.add_node("page", type="root", title=dom_ev.get("title", ""))
        for h in dom_ev.get("headings", []):
            nid = f"heading:{h[:40]}"
            G.add_node(nid, type="heading", text=h)
            G.add_edge("page", nid)
        for btn in dom_ev.get("buttons", []):
            nid = f"button:{btn.get('text','')[:30]}"
            G.add_node(nid, type="button", visible=btn.get("visible", True),
                       disabled=btn.get("disabled", False))
            G.add_edge("page", nid)
        for inp in dom_ev.get("inputs", []):
            nid = f"input:{inp.get('name', inp.get('type',''))[:30]}"
            G.add_node(nid, type="input", input_type=inp.get("type", ""),
                       visible=inp.get("visible", True))
            G.add_edge("page", nid)
        for msg in dom_ev.get("messages", []):
            nid = f"message:{msg[:30]}"
            G.add_node(nid, type="message", text=msg)
            G.add_edge("page", nid)
        return G
    else:
        nodes = {"page": {"type": "root", "title": dom_ev.get("title", "")}}
        for h in dom_ev.get("headings", []):
            nodes[f"heading:{h[:40]}"] = {"type": "heading", "text": h}
        for btn in dom_ev.get("buttons", []):
            nodes[f"button:{btn.get('text','')[:30]}"] = {"type": "button"}
        for inp in dom_ev.get("inputs", []):
            nodes[f"input:{inp.get('name','')[:30]}"] = {"type": "input"}
        return {"nodes": nodes, "_has_nx": False}


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 5 — Historical Learning
# ═════════════════════════════════════════════════════════════════════════════

def _bug_signature(page_name: str, failure: dict, root_cause: str) -> str:
    sel = (failure.get("failed_selector") or "")[:40]
    return f"{page_name}|{root_cause}|{failure['error_type']}|{sel}"


def get_historical_score(page_name: str, failure: dict, root_cause: str) -> Tuple[float, int]:
    sig = _bug_signature(page_name, failure, root_cause)
    try:
        import database as db
        count = db.get_defect_history_count(sig)
        if count == 0:
            return 0.5, 0
        return min(1.0, 0.5 + (count / 20) * 0.5), count
    except Exception:
        return 0.5, 0


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 6 — Defect Confidence Engine  (accessibility as first-class signal)
# ═════════════════════════════════════════════════════════════════════════════

def compute_confidence(
    evidence: dict,
    root_cause: str,
    network_responses: List[Dict],
    historical_score: float,
    false_positive_cleared: bool,
    classifier_scores: Dict[str, float] = None,
) -> Tuple[float, Dict]:
    """
    Weighted formula:  dom×0.25 + accessibility×0.25 + visual×0.20 + network×0.15 + historical×0.15

    Key upgrade (PRIORITY 3):
    Accessibility signals now DRIVE the score, not just contribute to it:
    - role=alert with error text   → acc_score → 1.0  (definitive UI defect proof)
    - aria-invalid present         → acc_score → 0.9  (definitive data defect proof)
    - aria-busy count > 0          → acc_score → 0.85 (overlay proof)
    - focusable=0 on loaded page   → acc_score → 0.80 (overlay / crash proof)
    - no alerts, healthy A11y      → acc_score → 0.35 (neutral — app is OK)
    """
    dom_ev = evidence.get("dom", {})
    acc_ev = evidence.get("accessibility", {})
    vis_ev = evidence.get("visual", {})

    # ── DOM Score ────────────────────────────────────────────────────────
    ec = dom_ev.get("element_count", 0)
    dom_score = 0.0
    if ec > 0:
        dom_score = 0.3
        dom_score += 0.3 if dom_ev.get("messages") else 0.0
        dom_score += 0.2 if dom_ev.get("headings") else 0.0
        dom_score += 0.2 if dom_ev.get("visible_text") else 0.0
    dom_score = min(1.0, dom_score)
    if root_cause == "automation_failure":
        dom_score *= 0.35   # page is fine, test is the problem

    # ── Accessibility Score  (first-class) ───────────────────────────────
    acc_alerts   = acc_ev.get("alerts", [])
    acc_errors   = acc_ev.get("errors", [])
    aria_busy    = acc_ev.get("aria_busy_count", 0)
    focusable    = acc_ev.get("focusable_elements", -1)
    acc_children = acc_ev.get("ax_children_count", 0)

    acc_score = 0.0

    if acc_errors:
        # aria-invalid / aria-errormessage — definitively confirms a form error state
        acc_score = max(acc_score, 0.90)
    if acc_alerts:
        # role=alert is the A11y standard for "application reported an error"
        error_text = " ".join(acc_alerts).lower()
        if any(k in error_text for k in ("error", "failed", "invalid", "denied", "wrong")):
            acc_score = max(acc_score, 0.95)
        else:
            acc_score = max(acc_score, 0.70)
    if aria_busy > 0:
        # aria-busy=true proves a loading overlay is present
        acc_score = max(acc_score, 0.85)
    if focusable == 0 and ec > 20:
        # Page loaded (many elements) but nothing interactive → overlay covering everything
        acc_score = max(acc_score, 0.80)
    if acc_children > 5 and not acc_alerts and not acc_errors:
        # Rich A11y tree, no errors → app healthy; this failure is automation-side
        acc_score = max(acc_score, 0.35)
    if acc_score == 0.0:
        acc_score = 0.25   # no accessibility data — uncertain

    # ── Visual Score ─────────────────────────────────────────────────────
    vis_score = 0.20
    if vis_ev.get("screenshot_path"):
        vis_score = 0.65
        extracted = (vis_ev.get("extracted_text") or "").lower()
        if any(k in extracted for k in ["error", "invalid", "failed", "wrong", "denied"]):
            vis_score = 1.0

    # ── Network Score ────────────────────────────────────────────────────
    net_score = 0.50   # neutral baseline
    if root_cause == "backend_defect":
        has_5xx = any(r.get("status", 0) >= 500 for r in network_responses)
        net_score = 1.0 if has_5xx else 0.78
    elif root_cause == "performance_defect":
        has_slow = any(r.get("duration_ms", 0) > 3000 for r in network_responses)
        net_score = 1.0 if has_slow else 0.65
    elif root_cause == "environment_defect":
        net_score = 0.90
    elif root_cause == "automation_failure":
        net_score = 0.20   # automation bug: network is irrelevant

    # ── Historical Score ─────────────────────────────────────────────────
    hist_score = historical_score

    # ── Classifier agreement bonus ────────────────────────────────────────
    # If multiple patterns agreed on this root_cause, reward it
    class_bonus = 0.0
    if classifier_scores:
        best_score = classifier_scores.get(root_cause, 0.0)
        if best_score > 0.85:
            class_bonus = 0.03
        elif best_score > 0.70:
            class_bonus = 0.01

    raw = (dom_score  * 0.25 +
           acc_score  * 0.25 +
           vis_score  * 0.20 +
           net_score  * 0.15 +
           hist_score * 0.15 +
           class_bonus)

    if false_positive_cleared:
        raw = min(1.0, raw + 0.05)

    confidence = round(min(1.0, raw), 3)
    return confidence, {
        "dom":          round(dom_score,  3),
        "accessibility":round(acc_score,  3),
        "visual":       round(vis_score,  3),
        "network":      round(net_score,  3),
        "historical":   round(hist_score, 3),
        "class_bonus":  round(class_bonus, 3),
        "final":        confidence,
    }


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 7 — Defect Severity Engine
# ═════════════════════════════════════════════════════════════════════════════

def determine_severity(root_cause: str, page_name: str,
                        failure: dict, evidence: dict) -> str:
    context = (
        page_name.lower() + " " +
        failure.get("step_hint", "").lower() + " " +
        failure.get("error_msg", "").lower() + " " +
        " ".join(evidence.get("dom", {}).get("messages", [])).lower()
    )
    kw_sev = "Low"
    if any(k in context for k in _CRITICAL_KEYWORDS):
        kw_sev = "Critical"
    elif any(k in context for k in _HIGH_KEYWORDS):
        kw_sev = "High"
    elif not any(k in context for k in _LOW_KEYWORDS):
        kw_sev = "Medium"

    floor = _ROOT_CAUSE_SEVERITY_FLOOR.get(root_cause, "Medium")
    return kw_sev if _SEV_ORDER[kw_sev] >= _SEV_ORDER[floor] else floor


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 9 — False Positive Filter
# ═════════════════════════════════════════════════════════════════════════════

def _fp_check_in_thread(base_url: str) -> dict:
    """Collect DOM evidence in a fresh browser (runs in a dedicated thread)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page    = browser.new_page(viewport={"width": 1280, "height": 900})
        try:
            page.goto(base_url, wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(1500)
            return _collect_dom_evidence(page)
        finally:
            browser.close()


def run_false_positive_check(base_url: str, first_dom_ev: dict) -> Tuple[bool, str]:
    try:
        second_dom = _run_sync_playwright_in_thread(_fp_check_in_thread, base_url, timeout_s=45)

        first_msgs = set(first_dom_ev.get("messages", []))
        second_msgs = set(second_dom.get("messages", []))
        first_btns  = {b["text"] for b in first_dom_ev.get("buttons", [])}
        second_btns = {b["text"] for b in second_dom.get("buttons", [])}
        overlap_msgs = len(first_msgs & second_msgs)
        ec_diff      = abs(first_dom_ev.get("element_count", 0) -
                           second_dom.get("element_count", 0))

        if overlap_msgs > 0:
            return True, f"Second session confirms defect — {overlap_msgs} matching error messages"
        if first_btns == second_btns and ec_diff < 30:
            return True, "Second session shows identical page structure — defect reproducible"
        if ec_diff > 60:
            return False, f"Second session shows different structure (Δ{ec_diff} elements) — possibly flaky"
        return True, "Second session consistent with first — defect confirmed"
    except Exception as e:
        return True, f"False positive check inconclusive ({e}) — treating as real defect"


# ═════════════════════════════════════════════════════════════════════════════
# LAYER 10 — Auto Bug Report
# ═════════════════════════════════════════════════════════════════════════════

def _generate_bug_id(session_id: str, index: int) -> str:
    return f"BUG-{session_id[:6].upper().replace('-','')}-{index:03d}"


def _generate_title(failure: dict, root_cause: str, evidence: dict,
                     snapshot: dict) -> str:
    # Prefer failure-moment messages from snapshot manifest
    snap_manifest = (snapshot or {}).get("manifest", {})
    if snap_manifest.get("error"):
        first_line = snap_manifest["error"].split("\n")[0].strip()[:80]
        if first_line and len(first_line) > 5:
            return first_line

    page_msgs = evidence.get("dom", {}).get("messages", [])
    acc_errs  = evidence.get("accessibility", {}).get("errors", [])
    if page_msgs:
        return page_msgs[0][:80]
    if acc_errs:
        return acc_errs[0][:80]

    sel  = failure.get("failed_selector", "")
    step = failure.get("step_hint", "unknown step").title()
    err  = failure.get("error_type", "Error")

    prefix = {
        "backend_defect":    "Backend error during",
        "ui_defect":         "UI element missing/incorrect:",
        "automation_failure":"Locator failure:",
        "performance_defect":"Performance timeout during",
        "data_defect":       "Validation failure during",
        "environment_defect":"Environment/network failure during",
        "flaky_test":        "Flaky failure during",
    }.get(root_cause, f"{err} during")

    return f"{prefix} {sel or step}"


def build_defect_report(
    session_id: str, page_name: str, index: int,
    failure: dict, evidence: dict, network_responses: List[Dict],
    root_cause: str, root_cause_explanation: str,
    confidence: float, confidence_breakdown: dict,
    severity: str, historical_count: int,
    false_positive_result: Tuple[bool, str],
    req_validation: Tuple[Optional[bool], float, str],
    semantic_graph_info: dict,
    classifier_scores: Dict[str, float],
    snapshot: dict,
) -> dict:
    bug_id = _generate_bug_id(session_id, index)
    title  = _generate_title(failure, root_cause, evidence, snapshot)
    is_real, fp_note = false_positive_result
    req_match, _, req_note = req_validation

    errors_first = sorted(network_responses, key=lambda r: -int(r.get("is_error", False)))

    ev = evidence
    dom_ev = ev.get("dom", {})
    acc_ev = ev.get("accessibility", {})
    vis_ev = ev.get("visual", {})

    # Prefer failure-moment screenshot over re-navigation screenshot
    best_screenshot = (snapshot.get("screenshot_path") or
                       vis_ev.get("screenshot_path") or "")
    trace_path = snapshot.get("trace_path", "")

    return {
        "bug_id":             bug_id,
        "title":              title,
        "severity":           severity,
        "root_cause":         root_cause,
        "root_cause_label":   _ROOT_CAUSE_LABELS.get(root_cause, root_cause),
        "root_cause_explanation": root_cause_explanation,
        "classifier_votes":   classifier_scores,
        "confidence":         confidence,
        "confidence_pct":     f"{int(confidence * 100)}%",
        "confidence_breakdown": confidence_breakdown,
        "auto_report":        confidence >= 0.75,
        "is_real_defect":     is_real,
        "false_positive_note":fp_note,
        "historical_occurrences": historical_count,
        "is_new_defect":      historical_count == 0,
        "requirements_match": req_match,
        "requirements_note":  req_note,
        "test_name":          failure.get("test_name", ""),
        "function_name":      failure.get("function_name", ""),
        "step_hint":          failure.get("step_hint", ""),
        "error_type":         failure.get("error_type", ""),
        "error_message":      failure.get("error_msg", ""),
        "failed_selector":    failure.get("failed_selector", ""),
        "duration_s":         failure.get("duration_s", 0),
        "snapshot": {
            "captured_at_failure": bool(snapshot),
            "dom_html_path":       snapshot.get("dom_html_path", ""),
            "screenshot_path":     snapshot.get("screenshot_path", ""),
            "trace_path":          trace_path,
            "failure_url":         snapshot.get("manifest", {}).get("url", ""),
            "failure_title":       snapshot.get("manifest", {}).get("title", ""),
        },
        "evidence": {
            "dom": {
                "title":          dom_ev.get("title", ""),
                "url":            dom_ev.get("url", ""),
                "element_count":  dom_ev.get("element_count", 0),
                "buttons_found":  len(dom_ev.get("buttons", [])),
                "inputs_found":   len(dom_ev.get("inputs", [])),
                "headings":       dom_ev.get("headings", [])[:5],
                "error_messages": dom_ev.get("messages", [])[:5],
                "visible_text_sample": (dom_ev.get("visible_text") or "")[:300],
            },
            "accessibility": {
                "alerts":          acc_ev.get("alerts", [])[:5],
                "errors":          acc_ev.get("errors", [])[:5],
                "landmarks":       acc_ev.get("landmarks", []),
                "focusable":       acc_ev.get("focusable_elements", 0),
                "aria_busy_count": acc_ev.get("aria_busy_count", 0),
                "ax_root_role":    acc_ev.get("ax_root_role", ""),
            },
            "visual": {
                "screenshot_path": best_screenshot,
                "extracted_text":  (vis_ev.get("extracted_text") or "")[:300],
            },
            "network": {
                "total_requests":  len(network_responses),
                "error_responses": [r for r in errors_first if r.get("is_error")][:5],
                "slow_requests":   [r for r in network_responses if r.get("duration_ms", 0) > 2000][:3],
                "response_summary":errors_first[:8],
            },
        },
        "semantic_graph": semantic_graph_info,
        "created_at":  time.strftime("%Y-%m-%dT%H:%M:%S"),
        "session_id":  session_id,
        "page_name":   page_name,
    }


# ═════════════════════════════════════════════════════════════════════════════
# Main Entry Point
# ═════════════════════════════════════════════════════════════════════════════

# Singletons (stateless — safe to reuse)
_classifier = FailurePatternClassifier()
_validator  = SemanticPageValidator()


def classify_and_report(
    session_id: str,
    page_name: str,
    base_url: str,
    pytest_output: str,
    config: dict,
    attempt: int,
) -> List[Dict]:
    """
    Full 10-layer + 3 priority-upgrade defect analysis pipeline.
    Returns list of defect report dicts. Empty list if no failures.
    """
    terminal_log(session_id, "DefectAnalyst",
                 f"► DefectAnalyst: 10-layer analysis + P1/P2/P3 upgrades (attempt #{attempt})…",
                 level="INFO", page=page_name)

    # Layer 1
    failures = parse_pytest_failures(pytest_output)
    if not failures:
        return []

    terminal_log(session_id, "DefectAnalyst",
                 f"  L1: {len(failures)} failure(s) parsed", level="INFO", page=page_name)

    pages    = config.get("pages", [])
    page_cfg = next((p for p in pages if p.get("name") == page_name), {})

    # P1: Snapshot manager reads failure-moment evidence
    snap_mgr = FailureSnapshotManager(session_id, page_name)

    defect_reports: List[Dict] = []

    _EMPTY_EVIDENCE = {
        "dom":           {"title":"","buttons":[],"inputs":[],"headings":[],
                          "messages":[],"links":[],"forms":0,"element_count":0,"visible_text":""},
        "accessibility": {"alerts":[],"errors":[],"landmarks":[],"focusable_elements":0,
                          "aria_busy_count":0,"ax_root_role":"","ax_root_name":"","ax_children_count":0},
        "visual":        {"screenshot_path":"","extracted_text":""},
    }

    # Layer 2: fresh browser for live evidence
    # Run sync_playwright in a dedicated thread to avoid asyncio-loop conflicts
    # (the pipeline runs inside Flask/asyncio; sync_playwright cannot be called
    # directly from an active asyncio event loop).
    def _collect_l2_evidence(url: str) -> tuple:
        """Collect DOM/A11y/visual evidence in a thread-safe browser session."""
        from playwright.sync_api import sync_playwright
        _net: list = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            pg      = browser.new_page(viewport={"width": 1280, "height": 900})
            _net_responses, _ = _setup_network_capture(pg)
            try:
                pg.goto(url, wait_until="domcontentloaded", timeout=30000)
                pg.wait_for_timeout(2000)
                ev = collect_all_evidence(pg, session_id, page_name, attempt)
            except Exception as _nav_err:
                ev = dict(_EMPTY_EVIDENCE)
                ev["_nav_error"] = str(_nav_err)
            finally:
                browser.close()
        return ev, _net_responses

    try:
        evidence, net_responses = _run_sync_playwright_in_thread(
            _collect_l2_evidence, base_url, timeout_s=60
        )
        if evidence.get("_nav_error"):
            terminal_log(session_id, "DefectAnalyst",
                         f"  L2 nav failed: {evidence['_nav_error']}", level="WARN", page=page_name)
        else:
            terminal_log(session_id, "DefectAnalyst",
                         f"  L2: DOM={evidence['dom'].get('element_count',0)}el "
                         f"A11y-alerts={len(evidence['accessibility'].get('alerts',[]))} "
                         f"aria-busy={evidence['accessibility'].get('aria_busy_count',0)} "
                         f"net={len(net_responses)} requests",
                         level="INFO", page=page_name)
    except Exception as e:
        evidence     = dict(_EMPTY_EVIDENCE)
        net_responses = []
        terminal_log(session_id, "DefectAnalyst",
                     f"  L2 browser failed: {e}", level="WARN", page=page_name)

    # Layer 4: semantic graph (once, shared by all failures)
    sem_graph = build_semantic_graph(evidence.get("dom", {}))
    node_count = (sem_graph.number_of_nodes()
                  if _HAS_NX and isinstance(sem_graph, nx.DiGraph)
                  else len(sem_graph.get("nodes", {})))

    for idx, failure in enumerate(failures):
        fn = failure["function_name"]
        terminal_log(session_id, "DefectAnalyst",
                     f"  Failure {idx+1}/{len(failures)}: {fn}", level="INFO", page=page_name)

        # P1: Load failure-moment snapshot
        snapshot = snap_mgr.get(fn)
        has_snap = bool(snapshot)
        if has_snap:
            terminal_log(session_id, "DefectAnalyst",
                         f"    P1 Snapshot: captured at failure moment "
                         f"({'trace ✓' if snapshot.get('trace_path') else 'no trace'})",
                         level="INFO", page=page_name)
            # If snapshot has a screenshot, prefer it for visual evidence
            if snapshot.get("screenshot_path"):
                evidence["visual"]["screenshot_path"] = snapshot["screenshot_path"]

        # Layer 3: FailurePatternClassifier (multi-signal, not keywords)
        root_cause, rc_expl, scores = _classifier.classify(
            failure, evidence, net_responses, snapshot)
        terminal_log(session_id, "DefectAnalyst",
                     f"    L3 Classifier: [{root_cause}] {rc_expl[:80]}  "
                     f"votes={{{', '.join(f'{k}:{v:.2f}' for k,v in list(scores.items())[:3])}}}",
                     level="INFO", page=page_name)

        # Layer 5: Historical
        hist_score, hist_count = get_historical_score(page_name, failure, root_cause)

        # Layer 4+8: Semantic validator for requirements
        req_text = page_cfg.get("expected_after", "")
        if req_text:
            req_match, req_conf, req_note = _validator.validate(
                sem_graph, evidence.get("dom", {}), evidence.get("accessibility", {}), req_text)
            req_result = (req_match, req_conf, req_note)
        else:
            req_result = (None, 0.5, "No expected_after requirement defined")

        sem_info = {
            "node_count":     node_count,
            "library":        "networkx" if _HAS_NX else "builtin",
            "detected_intent":_validator.detect_intent(req_text) if req_text else "—",
        }

        # Layer 9: False positive filter
        if root_cause not in ("automation_failure", "flaky_test"):
            fp_result = run_false_positive_check(
                base_url, evidence.get("dom", {}))
        else:
            fp_result = (True, "FP check skipped for automation/flaky root cause")
        terminal_log(session_id, "DefectAnalyst",
                     f"    L9 FP: confirmed={fp_result[0]} — {fp_result[1][:60]}",
                     level="INFO", page=page_name)

        # Layer 6: Confidence (accessibility first-class)
        confidence, breakdown = compute_confidence(
            evidence, root_cause, net_responses,
            hist_score, fp_result[0], scores)
        terminal_log(session_id, "DefectAnalyst",
                     f"    L6 Confidence: {int(confidence*100)}%  "
                     f"dom:{int(breakdown['dom']*100)} "
                     f"ax:{int(breakdown['accessibility']*100)} "
                     f"vis:{int(breakdown['visual']*100)} "
                     f"net:{int(breakdown['network']*100)}",
                     level="INFO", page=page_name)

        # Layer 7: Severity
        severity = determine_severity(root_cause, page_name, failure, evidence)
        terminal_log(session_id, "DefectAnalyst",
                     f"    L7 Severity: {severity}", level="INFO", page=page_name)

        # Layer 10: Build report
        report = build_defect_report(
            session_id=session_id, page_name=page_name, index=idx + 1,
            failure=failure, evidence=evidence, network_responses=net_responses,
            root_cause=root_cause, root_cause_explanation=rc_expl,
            confidence=confidence, confidence_breakdown=breakdown,
            severity=severity, historical_count=hist_count,
            false_positive_result=fp_result, req_validation=req_result,
            semantic_graph_info=sem_info, classifier_scores=scores,
            snapshot=snapshot,
        )
        defect_reports.append(report)

        try:
            import database as db
            db.save_defect(session_id, page_name, report)
            db.increment_defect_history(
                _bug_signature(page_name, failure, root_cause),
                report["bug_id"], severity)
        except Exception as db_err:
            terminal_log(session_id, "DefectAnalyst",
                         f"    DB error: {db_err}", level="WARN", page=page_name)

        emit(session_id, "defect_found", {
            "agent":       "DefectAnalyst",
            "page":        page_name,
            "bug_id":      report["bug_id"],
            "title":       report["title"],
            "severity":    severity,
            "root_cause":  root_cause,
            "confidence":  report["confidence_pct"],
            "has_snapshot":has_snap,
            "has_trace":   bool(snapshot.get("trace_path")),
            "msg":         (f"  🐛 [{severity}] {report['bug_id']}: {report['title'][:60]} "
                            f"— {report['confidence_pct']} conf ({root_cause})"),
            "screenshot":  report["evidence"]["visual"]["screenshot_path"],
        }, log_level="ERROR" if severity == "Critical" else "WARN")

    terminal_log(session_id, "DefectAnalyst",
                 f"  ✓ {len(defect_reports)} defect(s) classified and saved",
                 level="SUCCESS", page=page_name)
    return defect_reports


# ═════════════════════════════════════════════════════════════════════════════
# Scenario Result Parser
# ═════════════════════════════════════════════════════════════════════════════

def parse_scenario_results(pytest_output: str, test_data_rows: list) -> List[Dict]:
    results = []
    td_map: Dict[str, dict] = {}
    for row in (test_data_rows or []):
        scenario = row.get("scenario", "")
        try:
            data = (json.loads(row["data_json"]) if isinstance(row.get("data_json"), str)
                    else row.get("data_json", {}))
        except Exception:
            data = {}
        td_map[scenario] = data

    failure_blocks: Dict[str, str] = {}
    cur_fn: Optional[str] = None
    cur_lines: List[str] = []
    for line in pytest_output.split("\n"):
        fm = re.match(r"FAILED\s+[\w./]+::(test_\w+)", line)
        if fm:
            if cur_fn:
                failure_blocks[cur_fn] = "\n".join(cur_lines[-10:])
            cur_fn, cur_lines = fm.group(1), [line]
        elif cur_fn:
            cur_lines.append(line)
    if cur_fn:
        failure_blocks[cur_fn] = "\n".join(cur_lines[-10:])

    seen: set = set()
    pat = re.compile(r"([\w./]+)::(test_\w+)\s+(PASSED|FAILED|ERROR|SKIPPED).*?([\d.]+s)?", re.I)
    for m in pat.finditer(pytest_output):
        fn_name = m.group(2)
        if fn_name in seen:
            continue
        seen.add(fn_name)
        result   = m.group(3).upper()
        dur_str  = m.group(4) or "0s"
        duration = float(dur_str.rstrip("s"))
        scenario = fn_name.replace("test_", "").replace("_", " ")
        test_data: dict = {}
        for k, v in td_map.items():
            if k.replace("_"," ").replace("-"," ") in scenario or scenario in k.replace("_"," "):
                test_data = v
                break

        error_detail = ""
        if result in ("FAILED", "ERROR"):
            block = failure_blocks.get(fn_name, "")
            e_lines = [l.lstrip("E ").strip() for l in block.split("\n") if l.strip().startswith("E ")]
            error_detail = " | ".join(e_lines[:3])[:200]

        results.append({
            "test_name":   fn_name,
            "scenario":    scenario,
            "result":      result,
            "duration_s":  round(duration, 2),
            "test_data":   test_data,
            "error_detail":error_detail,
        })
    return results
