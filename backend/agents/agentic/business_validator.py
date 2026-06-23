"""
agents/agentic/business_validator.py — Business + Requirement Validation  [Phase 8+9]

Phase 8 — Business Page Validation:
    Semantic definitions of what each page type MUST contain to be
    considered "working". Validates actual page state against those definitions.

Phase 9 — Requirement Graph:
    Tracks REQ-IDs → Pages → Elements → Validation Rules.
    After every step, marks requirements PASS / FAIL.
    Generates traceability matrix in the report.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# ── Phase 8: Business Page Definitions ───────────────────────────────────────

# Page archetypes and what they must contain to be "valid"
_PAGE_DEFINITIONS: Dict[str, dict] = {
    "login_page": {
        "must_have": ["password field", "submit button"],
        "should_have": ["username field", "forgot password link"],
        "forbidden": ["error message"],
        "aria_checks": [("textbox", None), ("button", None)],
    },
    "dashboard_page": {
        "must_have": ["navigation menu", "main content area"],
        "should_have": ["user greeting", "summary statistics"],
        "forbidden": ["login form"],
        "aria_checks": [("navigation", None), ("main", None)],
    },
    "register_page": {
        "must_have": ["email field", "password field", "submit button"],
        "should_have": ["confirm password", "username field"],
        "forbidden": ["error message"],
        "aria_checks": [("textbox", None), ("button", None)],
    },
    "checkout_page": {
        "must_have": ["payment section", "order summary"],
        "should_have": ["address form", "coupon field"],
        "forbidden": [],
        "aria_checks": [("form", None)],
    },
    "profile_page": {
        "must_have": ["name field", "save button"],
        "should_have": ["email field", "avatar"],
        "forbidden": [],
        "aria_checks": [("textbox", None)],
    },
    "search_results_page": {
        "must_have": ["search results"],
        "should_have": ["result count", "filter options"],
        "forbidden": ["no results message"],
        "aria_checks": [("list", None)],
    },
    "form_page": {
        "must_have": ["submit button"],
        "should_have": ["form field"],
        "forbidden": ["error message"],
        "aria_checks": [("form", None)],
    },
    "error_page": {
        "must_have": [],
        "should_have": [],
        "forbidden": [],
        "aria_checks": [("alert", None)],
    },
    "unknown": {
        "must_have": [],
        "should_have": [],
        "forbidden": [],
        "aria_checks": [],
    },
}

# Keywords that signal page content categories
_CONTENT_SIGNALS: Dict[str, List[str]] = {
    "error message":       ["error", "invalid", "failed", "incorrect", "try again", "denied"],
    "login form":          ["username", "password", "sign in", "log in"],
    "navigation menu":     ["home", "dashboard", "settings", "logout", "profile"],
    "main content area":   ["<main", 'role="main"'],
    "password field":      ['type="password"'],
    "email field":         ['type="email"', 'placeholder.*email'],
    "submit button":       ['type="submit"', "submit", "sign in", "log in", "register",
                            "save", "continue", "next", "confirm", "apply"],
    "search results":      ["result", "found", "item", "product", "match"],
    "payment section":     ["card", "payment", "checkout", "billing"],
    "order summary":       ["total", "subtotal", "order", "cart"],
    "username field":      ['type="text".*username', 'name="username"', 'placeholder.*username'],
    "user greeting":       ["welcome", "hello", "hi ", "good morning", "good evening"],
    "summary statistics":  ["total", "count", "revenue", "orders", "users", "metric"],
    "save button":         ['type="submit"', "save", "update", "apply"],
    "name field":          ['name="name"', 'placeholder.*name'],
    "filter options":      ["filter", "sort", "category", "price range"],
    "form field":          ['<input', '<textarea', '<select'],
}


def _page_has_signal(dom_html: str, signal: str) -> bool:
    """Check if DOM contains any keyword for a content signal."""
    dom_lower = dom_html.lower()
    for kw in _CONTENT_SIGNALS.get(signal, [signal]):
        pattern = kw.lower()
        if re.search(pattern, dom_lower):
            return True
    return False


def _ax_has_role(ax_snap: dict, role: str, name: Optional[str]) -> bool:
    """Recursively check if A11y snapshot contains a node with given role."""
    if not ax_snap:
        return False
    if ax_snap.get("role") == role:
        if name is None or name.lower() in (ax_snap.get("name") or "").lower():
            return True
    for child in ax_snap.get("children", []):
        if _ax_has_role(child, role, name):
            return True
    return False


@dataclass
class PageValidationResult:
    page_type:   str
    passed:      bool
    score:       float          # 0.0 – 1.0
    must_pass:   bool           # all must_have checks passed
    details:     List[str] = field(default_factory=list)
    violations:  List[str] = field(default_factory=list)


def validate_page(page_type: str, dom_html: str,
                  ax_snapshot: Optional[dict] = None) -> PageValidationResult:
    """
    Validate current page state against its business definition.
    Returns PageValidationResult.
    """
    defn = _PAGE_DEFINITIONS.get(page_type, _PAGE_DEFINITIONS["unknown"])
    details:    List[str] = []
    violations: List[str] = []

    must_checks  = defn.get("must_have",    [])
    should_checks = defn.get("should_have", [])
    forbidden    = defn.get("forbidden",    [])
    aria_checks  = defn.get("aria_checks",  [])

    # Page types with no checks defined (e.g. unknown) always pass
    if not must_checks and not should_checks and not forbidden:
        return PageValidationResult(
            page_type=page_type,
            passed=True,
            score=1.0,
            must_pass=True,
            details=["(no checks defined — page type passes by default)"],
            violations=[],
        )

    must_score   = 0
    should_score = 0
    forbidden_ok = True

    # Must-have checks
    for signal in must_checks:
        if _page_has_signal(dom_html, signal):
            must_score += 1
            details.append(f"✓ must: {signal}")
        else:
            violations.append(f"✗ must: {signal} — not found")

    # Should-have checks
    for signal in should_checks:
        if _page_has_signal(dom_html, signal):
            should_score += 1
            details.append(f"✓ should: {signal}")
        else:
            details.append(f"~ should: {signal} — missing (not critical)")

    # Forbidden content
    for signal in forbidden:
        if _page_has_signal(dom_html, signal):
            violations.append(f"✗ forbidden: {signal} — present on page")
            forbidden_ok = False
        else:
            details.append(f"✓ forbidden: {signal} — correctly absent")

    # Accessibility role checks
    if ax_snapshot:
        for role, name in aria_checks:
            if _ax_has_role(ax_snapshot, role, name):
                details.append(f"✓ aria: role={role}")
            else:
                details.append(f"~ aria: role={role} — not in A11y tree")

    # Score
    total_checks = max(1, len(must_checks) + len(should_checks))
    passed_count = must_score + should_score
    score        = round(passed_count / total_checks, 2)
    must_pass    = (must_score == len(must_checks)) and forbidden_ok
    passed       = must_pass and score >= 0.5

    return PageValidationResult(
        page_type=page_type,
        passed=passed,
        score=score,
        must_pass=must_pass,
        details=details,
        violations=violations,
    )


# ── Phase 9: Requirement Graph ────────────────────────────────────────────────

@dataclass
class Requirement:
    req_id:   str
    page:     str
    element:  str                        # element label to find
    rule:     str                        # what to validate (e.g., "visible", "text=Success")
    status:   str = "PENDING"           # PENDING | PASS | FAIL | SKIP
    evidence: str = ""
    ts:       float = field(default_factory=time.time)


class RequirementGraph:
    """
    Lightweight in-memory requirement tracker.
    Requirements are injected from the config's steps or goal.
    """

    def __init__(self):
        self._reqs: Dict[str, Requirement] = {}

    def add(self, req_id: str, page: str, element: str, rule: str) -> None:
        self._reqs[req_id] = Requirement(req_id=req_id, page=page,
                                          element=element, rule=rule)

    def mark_pass(self, req_id: str, evidence: str = "") -> None:
        if req_id in self._reqs:
            self._reqs[req_id].status   = "PASS"
            self._reqs[req_id].evidence = evidence
            self._reqs[req_id].ts       = time.time()

    def mark_fail(self, req_id: str, evidence: str = "") -> None:
        if req_id in self._reqs:
            self._reqs[req_id].status   = "FAIL"
            self._reqs[req_id].evidence = evidence
            self._reqs[req_id].ts       = time.time()

    def mark_skip(self, req_id: str, reason: str = "") -> None:
        if req_id in self._reqs:
            self._reqs[req_id].status   = "SKIP"
            self._reqs[req_id].evidence = reason

    def validate_step(self, page: Any, req_id: str) -> bool:
        """
        Run the validation rule for a requirement against the live page.
        Returns True if passed.
        """
        req = self._reqs.get(req_id)
        if not req:
            return False
        rule = req.rule.strip().lower()
        try:
            if rule == "visible":
                loc = page.get_by_text(req.element, exact=False)
                ok  = loc.count() > 0 and loc.first.is_visible()
            elif rule.startswith("text="):
                expected = rule[5:]
                content  = page.content().lower()
                ok       = expected.lower() in content
            elif rule == "url_contains":
                ok = req.element.lower() in page.url.lower()
            elif rule == "no_error":
                dom = page.content().lower()
                ok  = not any(kw in dom for kw in
                              ["error", "exception", "500", "403", "404"])
            elif rule == "element_enabled":
                loc = page.locator(req.element)
                ok  = loc.count() > 0 and loc.first.is_enabled()
            else:
                ok = False

            if ok:
                self.mark_pass(req_id, f"rule={rule}")
            else:
                self.mark_fail(req_id, f"rule={rule} — check failed")
            return ok
        except Exception as e:
            self.mark_fail(req_id, str(e))
            return False

    def summary(self) -> Dict[str, int]:
        counts = {"PASS": 0, "FAIL": 0, "SKIP": 0, "PENDING": 0}
        for r in self._reqs.values():
            counts[r.status] = counts.get(r.status, 0) + 1
        return counts

    def to_list(self) -> List[Dict]:
        return [
            {
                "req_id": r.req_id, "page": r.page,
                "element": r.element, "rule": r.rule,
                "status": r.status, "evidence": r.evidence,
            }
            for r in self._reqs.values()
        ]

    def infer_from_steps(self, page_name: str, steps: List[str]) -> None:
        """
        Auto-create requirements from step descriptions.
        Rules are heuristic: verify/check → visible, click → element_enabled.
        """
        for i, step in enumerate(steps):
            s    = step.lower()
            rid  = f"REQ-{page_name}-{i+1:02d}"
            if any(kw in s for kw in ["verify", "check", "assert", "confirm", "ensure"]):
                self.add(rid, page_name, step, "visible")
            elif any(kw in s for kw in ["click", "press", "tap", "submit"]):
                # Extract likely element name after click/press
                m = re.search(r"(?:click|press|tap|submit)\s+(.+)", s)
                el = m.group(1) if m else step
                self.add(rid, page_name, el, "element_enabled")
            elif "navigate" in s or "go to" in s:
                self.add(rid, page_name, page_name, "url_contains")
            else:
                self.add(rid, page_name, step, "no_error")


# ── Convenience wrapper used by orchestrator ──────────────────────────────────

class BusinessValidator:
    """
    One instance per session.
    Holds the requirement graph + knows about page definitions.
    """

    def __init__(self, session_id: str):
        self.session_id   = session_id
        self.req_graph    = RequirementGraph()
        self._page_results: Dict[str, PageValidationResult] = {}

    def register_steps(self, page_name: str, steps: List[str]) -> None:
        self.req_graph.infer_from_steps(page_name, steps)

    def validate_page_state(self, page: Any, page_type: str,
                            page_name: str) -> PageValidationResult:
        dom_html    = page.content()
        ax_snapshot = None
        try:
            ax_snapshot = page.accessibility.snapshot()
        except Exception:
            pass

        result = validate_page(page_type, dom_html, ax_snapshot)
        self._page_results[page_name] = result

        self._emit(page_name, result)
        return result

    def validate_step_requirements(self, page: Any, page_name: str) -> Dict[str, bool]:
        reqs = [r for r in self.req_graph._reqs.values()
                if r.page == page_name and r.status == "PENDING"]
        results = {}
        for r in reqs:
            results[r.req_id] = self.req_graph.validate_step(page, r.req_id)
        return results

    def requirement_summary(self) -> Dict:
        return {
            "counts":       self.req_graph.summary(),
            "requirements": self.req_graph.to_list(),
            "page_validations": {
                pn: {
                    "passed": r.passed, "score": r.score,
                    "violations": r.violations,
                }
                for pn, r in self._page_results.items()
            },
        }

    def _emit(self, page_name: str, result: PageValidationResult) -> None:
        try:
            from logger import emit, terminal_log
            status = "✓ VALID" if result.passed else "✗ INVALID"
            terminal_log(
                self.session_id, "BusinessValidator",
                f"[{page_name}] {status} ({result.page_type}) "
                f"score={result.score:.2f} violations={len(result.violations)}",
                level="INFO" if result.passed else "WARN",
                page=page_name,
            )
            emit(self.session_id, "business_validation", {
                "agent":      "BusinessValidator",
                "page":       page_name,
                "page_type":  result.page_type,
                "passed":     result.passed,
                "score":      result.score,
                "violations": result.violations,
                "details":    result.details[:6],
            })
        except Exception:
            pass
