"""
agents/agentic/defect_intelligence.py — 10-Layer Agentic Defect Detection  [Phase 10]

Runs AFTER a step or page fails in the agentic pipeline.
Each layer adds evidence; the final output is a structured defect report
that is de-duplicated and assigned a severity + confidence score.

Layer 1  — Step Failure Classification (action type, error class, error message)
Layer 2  — Accessibility Evidence      (is element in A11y tree? state?)
Layer 3  — DOM Evidence                (present? visible? covered?)
Layer 4  — Network Evidence            (HTTP errors, CORS, slow responses)
Layer 5  — Visual Evidence             (screenshot: error banner? spinner?)
Layer 6  — Console Evidence            (JS errors, application warnings)
Layer 7  — Playwright Trace Evidence   (timeline of events before failure)
Layer 8  — Historical Pattern Match    (similar failure seen before? rate?)
Layer 9  — Business Requirement Check  (correct page? preconditions met?)
Layer 10 — Confidence + Auto Report    (weighted formula, threshold, de-dup)
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# ── Severity scale ────────────────────────────────────────────────────────────

SEVERITY_WEIGHTS = {
    "CRITICAL": 4,    # Pipeline completely blocked
    "HIGH":     3,    # Core workflow step failed
    "MEDIUM":   2,    # Partial failure, workaround exists
    "LOW":      1,    # Minor / cosmetic
    "INFO":     0,    # Observation only
}

# Confidence threshold to report a defect
_CONFIDENCE_THRESHOLD = 0.45


# ── Layer result containers ───────────────────────────────────────────────────

@dataclass
class LayerEvidence:
    layer:     int
    name:      str
    found:     bool
    data:      Dict = field(default_factory=dict)
    score:     float = 0.0    # 0-1 contribution to confidence
    notes:     List[str] = field(default_factory=list)


@dataclass
class AgenticDefect:
    defect_id:    str
    session_id:   str
    page_name:    str
    step:         str
    action:       str
    target:       str
    error_type:   str
    root_cause:   str
    severity:     str
    confidence:   float
    auto_report:  bool
    evidence:     List[Dict]
    heal_stages:  int           # how many heal stages were tried
    timestamp:    float = field(default_factory=time.time)
    fingerprint:  str = ""      # for de-duplication


# ── Layer 1: Step Failure Classification ──────────────────────────────────────

_ERROR_CLASS_MAP = {
    r"timeout":          ("TIMEOUT",   "Element or page did not respond in time"),
    r"not.*visible":     ("NOT_VISIBLE","Element exists but is not visible"),
    r"not.*found":       ("NOT_FOUND", "Element not present in DOM"),
    r"element.*inter":   ("INTERCEPTED","Click intercepted by overlay"),
    r"navigation":       ("NAV_ERROR", "Page navigation failed or redirected unexpectedly"),
    r"net::err":         ("NETWORK",   "Network-level failure (DNS, connection refused)"),
    r"403|401":          ("AUTH_ERROR","Authentication / authorization failure"),
    r"404":              ("NOT_FOUND_PAGE","Page returned 404 Not Found"),
    r"500|50\d":         ("SERVER_ERROR","Server-side error"),
    r"assertion":        ("ASSERTION", "Assertion / validation check failed"),
    r"locator":          ("LOCATOR",   "Locator strategy failed to match element"),
    r"stale":            ("STALE",     "Element reference became stale after DOM change"),
}


def _layer1_classify_step(step_result: dict) -> LayerEvidence:
    error_msg  = str(step_result.get("error", "")).lower()
    action     = step_result.get("action", "")
    error_type = "UNKNOWN"
    explanation = "Unclassified failure"

    for pattern, (etype, expl) in _ERROR_CLASS_MAP.items():
        if re.search(pattern, error_msg):
            error_type  = etype
            explanation = expl
            break

    score = 0.5   # base — we know SOMETHING went wrong
    notes = [f"action={action}", f"class={error_type}", explanation]
    return LayerEvidence(1, "step-classification", True,
                         {"error_type": error_type, "explanation": explanation},
                         score, notes)


# ── Layer 2: Accessibility Evidence ──────────────────────────────────────────

def _ax_find_node(snap: dict, target: str, depth: int = 0) -> Optional[dict]:
    if not snap or depth > 8:
        return None
    name = (snap.get("name") or "").lower()
    if target.lower()[:30] in name or name in target.lower()[:30]:
        return snap
    for child in snap.get("children", []):
        r = _ax_find_node(child, target, depth + 1)
        if r:
            return r
    return None


def _layer2_ax_evidence(ax_snapshot: Optional[dict], target: str) -> LayerEvidence:
    if not ax_snapshot:
        return LayerEvidence(2, "accessibility", False,
                             {"reason": "no-snapshot"}, 0.0,
                             ["No A11y snapshot available"])

    node   = _ax_find_node(ax_snapshot, target)
    notes  = []
    data   = {}
    score  = 0.0

    if node:
        role     = node.get("role", "")
        disabled = node.get("disabled", False)
        hidden   = node.get("hidden", False)
        focused  = node.get("focused", False)

        data = {"role": role, "disabled": disabled, "hidden": hidden}
        notes.append(f"Found in A11y tree: role={role} name='{node.get('name','')}'")

        if disabled:
            notes.append("Element is DISABLED in A11y tree")
            score = 0.85
        elif hidden:
            notes.append("Element is HIDDEN in A11y tree")
            score = 0.80
        else:
            notes.append("Element is accessible (not disabled/hidden)")
            score = 0.20   # element exists but action still failed
    else:
        notes.append(f"Target '{target[:40]}' NOT found in A11y tree")
        data  = {"found": False}
        score = 0.70   # strong evidence element is missing

    return LayerEvidence(2, "accessibility", bool(node), data, score, notes)


# ── Layer 3: DOM Evidence ─────────────────────────────────────────────────────

_JS_DOM_EVIDENCE = """
(target) => {
    const text = target.toLowerCase();
    // Try id, name, placeholder, aria-label, data-testid, text content
    const candidates = [
        ...document.querySelectorAll('[id], [name], [aria-label], [placeholder], [data-testid]'),
        ...document.querySelectorAll('button, a, input, select, textarea'),
    ];
    for (const el of candidates) {
        const id    = (el.id || '').toLowerCase();
        const name  = (el.name || '').toLowerCase();
        const label = (el.getAttribute('aria-label') || '').toLowerCase();
        const ph    = (el.placeholder || '').toLowerCase();
        const testid = (el.getAttribute('data-testid') || '').toLowerCase();
        const txt   = (el.textContent || '').trim().toLowerCase();
        if ([id, name, label, ph, testid, txt].some(v => v.includes(text) || text.includes(v.substring(0, 20)))) {
            const rect = el.getBoundingClientRect();
            const style = window.getComputedStyle(el);
            const cx = rect.left + rect.width  / 2;
            const cy = rect.top  + rect.height / 2;
            const topEl = document.elementFromPoint(cx, cy);
            const covered = topEl && !el.contains(topEl) && topEl !== el;
            return {
                found: true,
                tag: el.tagName,
                visible: style.display !== 'none' && style.visibility !== 'hidden' && parseFloat(style.opacity) > 0,
                disabled: el.disabled || false,
                covered: covered,
                coveredBy: covered ? (topEl.className || topEl.tagName) : null,
                rect: {w: rect.width, h: rect.height},
            };
        }
    }
    return { found: false };
}
"""


def _layer3_dom_evidence(page: Any, target: str) -> LayerEvidence:
    notes = []
    try:
        result = page.evaluate(_JS_DOM_EVIDENCE, target[:40])
        if not result.get("found"):
            notes.append(f"Element '{target[:40]}' not found in DOM")
            return LayerEvidence(3, "dom", False, {"found": False}, 0.75, notes)

        data   = result
        score  = 0.0
        notes.append(f"DOM: tag={result['tag']} visible={result['visible']} "
                     f"disabled={result['disabled']} covered={result['covered']}")

        if result.get("disabled"):
            score = 0.80
            notes.append("Element is disabled")
        elif result.get("covered"):
            score = 0.75
            notes.append(f"Element covered by: {result.get('coveredBy', '?')}")
        elif not result.get("visible"):
            score = 0.72
            notes.append("Element exists but not visible")
        else:
            score = 0.15   # DOM looks fine — issue might be elsewhere
            notes.append("Element is visible and enabled in DOM")

        return LayerEvidence(3, "dom", True, data, score, notes)

    except Exception as e:
        notes.append(f"DOM evidence error: {e}")
        return LayerEvidence(3, "dom", False, {}, 0.0, notes)


# ── Layer 4: Network Evidence ─────────────────────────────────────────────────

def _layer4_network_evidence(network_events: List[dict]) -> LayerEvidence:
    notes  = []
    data   = {}
    score  = 0.0
    errors = [e for e in network_events if e.get("status", 200) >= 400]
    slow   = [e for e in network_events if e.get("duration_ms", 0) > 5000]
    failed = [e for e in network_events if e.get("failed")]

    if errors:
        worst = max(e.get("status", 0) for e in errors)
        notes.append(f"HTTP errors: {[e.get('status') for e in errors[:3]]} — worst={worst}")
        data["http_errors"] = [{"url": e.get("url","")[:60], "status": e.get("status")}
                                for e in errors[:5]]
        score = 0.80 if worst >= 500 else 0.70
    if slow:
        notes.append(f"{len(slow)} slow responses (>5s): {[s.get('url','')[:40] for s in slow[:2]]}")
        data["slow_requests"] = len(slow)
        score = max(score, 0.50)
    if failed:
        notes.append(f"Network failures (connection): {len(failed)}")
        data["connection_failures"] = len(failed)
        score = max(score, 0.85)
    if not errors and not slow and not failed:
        notes.append("No network issues detected")
        score = 0.0

    return LayerEvidence(4, "network", bool(errors or slow or failed), data, score, notes)


# ── Layer 5: Visual Evidence ──────────────────────────────────────────────────

_VISUAL_ERROR_PATTERNS = [
    r"error", r"failed", r"invalid", r"not found", r"unauthorized",
    r"session.*expired", r"try again", r"something went wrong",
]

_SPINNER_PATTERNS = [
    r"loading", r"please wait", r"processing",
]


def _layer5_visual_evidence(page: Any) -> LayerEvidence:
    notes = []
    data  = {}
    score = 0.0
    try:
        dom_text = page.inner_text("body").lower()
        errors   = [p for p in _VISUAL_ERROR_PATTERNS if re.search(p, dom_text)]
        spinners = [p for p in _SPINNER_PATTERNS      if re.search(p, dom_text)]

        if errors:
            notes.append(f"Error text on page: {errors[:3]}")
            data["error_patterns"] = errors
            score = 0.80

        if spinners:
            notes.append(f"Loading indicator still visible: {spinners}")
            data["spinner_patterns"] = spinners
            score = max(score, 0.65)

        # Look for aria-alert nodes
        try:
            alert = page.locator('[role="alert"]')
            if alert.count() > 0:
                alert_text = alert.first.inner_text()[:100]
                notes.append(f"Alert role content: '{alert_text}'")
                data["alert_text"] = alert_text
                score = max(score, 0.85)
        except Exception:
            pass

        if not errors and not spinners and score == 0.0:
            notes.append("No obvious visual errors on page")

    except Exception as e:
        notes.append(f"Visual evidence error: {e}")

    return LayerEvidence(5, "visual", score > 0.3, data, score, notes)


# ── Layer 6: Console Evidence ─────────────────────────────────────────────────

def _layer6_console_evidence(console_messages: List[dict]) -> LayerEvidence:
    notes = []
    data  = {}
    score = 0.0

    js_errors = [m for m in console_messages if m.get("type") == "error"]
    warnings  = [m for m in console_messages if m.get("type") == "warning"]
    app_errors = [m for m in console_messages
                  if "error" in (m.get("text") or "").lower()]

    if js_errors:
        notes.append(f"{len(js_errors)} JavaScript error(s)")
        data["js_errors"] = [m.get("text", "")[:80] for m in js_errors[:3]]
        score = 0.70
    if warnings:
        notes.append(f"{len(warnings)} console warning(s)")
        data["warnings"] = len(warnings)
        score = max(score, 0.30)
    if app_errors:
        notes.append(f"{len(app_errors)} app-level error log(s)")
        data["app_errors"] = [m.get("text", "")[:80] for m in app_errors[:3]]
        score = max(score, 0.60)
    if not js_errors and not app_errors:
        notes.append("No console errors")

    return LayerEvidence(6, "console", bool(js_errors or app_errors), data, score, notes)


# ── Layer 7: Trace Evidence ───────────────────────────────────────────────────

def _layer7_trace_evidence(trace_path: Optional[str]) -> LayerEvidence:
    notes = []
    data  = {}
    if trace_path:
        notes.append(f"Playwright trace available: {trace_path}")
        data["trace_path"] = trace_path
        return LayerEvidence(7, "trace", True, data, 0.10, notes)
    notes.append("No Playwright trace captured for this step")
    return LayerEvidence(7, "trace", False, data, 0.0, notes)


# ── Layer 8: Historical Pattern Match ────────────────────────────────────────

def _layer8_historical(kg, page_name: str, target: str,
                        error_type: str) -> LayerEvidence:
    notes = []
    data  = {}
    score = 0.0

    if kg is None:
        notes.append("No knowledge graph — no historical data")
        return LayerEvidence(8, "historical", False, data, 0.0, notes)

    # Check if page fingerprint has changed
    changed = kg.fingerprint_changed(kg.page_type_of(page_name) or "unknown")
    if changed:
        notes.append(f"Page fingerprint CHANGED since last run — likely UI update")
        data["fingerprint_changed"] = True
        score = 0.60

    # Check locator historical success rate for this target
    best = kg.best_selectors(kg.page_type_of(page_name) or "unknown", target)
    if best:
        best_score = best[0][2]
        notes.append(f"Best historical locator score for '{target[:30]}': {best_score:.1f}")
        data["best_historical_score"] = best_score
        if best_score < 40:
            score = max(score, 0.50)
            notes.append("Historically low selector success rate")
    else:
        notes.append("No historical locator data for this element")
        data["no_history"] = True

    return LayerEvidence(8, "historical", bool(data), data, score, notes)


# ── Layer 9: Business Requirement Check ──────────────────────────────────────

def _layer9_requirements(bv, page_name: str,
                         step_result: dict) -> LayerEvidence:
    notes = []
    data  = {}
    score = 0.0

    if bv is None:
        notes.append("No BusinessValidator — requirement check skipped")
        return LayerEvidence(9, "requirements", False, data, 0.0, notes)

    page_result = bv._page_results.get(page_name)
    if page_result:
        if not page_result.must_pass:
            notes.append(f"Business page validation FAILED for {page_name}")
            notes.extend(page_result.violations[:3])
            data["page_violations"] = page_result.violations
            score = 0.65
        else:
            notes.append(f"Business page definition OK for {page_name}")
            score = 0.05

    req_summary = bv.req_graph.summary()
    failed_reqs = req_summary.get("FAIL", 0)
    if failed_reqs > 0:
        notes.append(f"{failed_reqs} requirement(s) FAILED")
        data["failed_requirements"] = failed_reqs
        score = max(score, 0.60)

    return LayerEvidence(9, "requirements", bool(data), data, score, notes)


# ── Layer 10: Confidence + Auto Bug Report ────────────────────────────────────

# Layer weights for confidence formula
_LAYER_WEIGHTS = {
    1:  0.10,   # classification — always there
    2:  0.18,   # accessibility
    3:  0.18,   # dom
    4:  0.14,   # network
    5:  0.14,   # visual
    6:  0.10,   # console
    7:  0.05,   # trace (confirms but rarely adds score)
    8:  0.07,   # historical
    9:  0.04,   # requirements
}


def _layer10_confidence(layers: List[LayerEvidence]) -> Tuple[float, bool, str]:
    """
    Weighted confidence + severity + auto-report decision.
    Returns (confidence, auto_report, severity).
    """
    weighted = 0.0
    for lev in layers:
        w = _LAYER_WEIGHTS.get(lev.layer, 0.05)
        weighted += lev.score * w

    # Normalize by actual sum of weights used
    total_w = sum(_LAYER_WEIGHTS.get(l.layer, 0.05) for l in layers)
    confidence = round(min(1.0, weighted / max(total_w, 0.01)), 3)

    # Severity: driven by error_type + confidence
    l1_data = next((l.data for l in layers if l.layer == 1), {})
    etype = l1_data.get("error_type", "UNKNOWN")

    if etype in ("SERVER_ERROR", "AUTH_ERROR") or confidence >= 0.85:
        severity = "CRITICAL"
    elif etype in ("NOT_FOUND", "TIMEOUT", "NETWORK") or confidence >= 0.70:
        severity = "HIGH"
    elif etype in ("NOT_VISIBLE", "STALE", "INTERCEPTED") or confidence >= 0.50:
        severity = "MEDIUM"
    else:
        severity = "LOW"

    auto_report = confidence >= _CONFIDENCE_THRESHOLD
    return confidence, auto_report, severity


def _fingerprint(page_name: str, target: str, error_type: str) -> str:
    """Short hash for de-duplication."""
    raw = f"{page_name}|{target[:40]}|{error_type}"
    return hashlib.md5(raw.encode()).hexdigest()[:10]


# ── Public API ────────────────────────────────────────────────────────────────

def analyze(
    session_id:    str,
    page_name:     str,
    step_result:   dict,
    page:          Any,
    ax_snapshot:   Optional[dict]   = None,
    network_events: List[dict]      = None,
    console_msgs:  List[dict]       = None,
    trace_path:    Optional[str]    = None,
    kg             = None,
    bv             = None,
    heal_stages:   int              = 0,
) -> AgenticDefect:
    """
    Run all 10 layers of agentic defect intelligence.
    Returns an AgenticDefect with full evidence and auto-report decision.
    """
    if network_events is None: network_events = []
    if console_msgs   is None: console_msgs   = []

    action = step_result.get("action", "")
    target = step_result.get("target", "")

    # Run all layers
    l1 = _layer1_classify_step(step_result)
    l2 = _layer2_ax_evidence(ax_snapshot, target)
    l3 = _layer3_dom_evidence(page, target)
    l4 = _layer4_network_evidence(network_events)
    l5 = _layer5_visual_evidence(page)
    l6 = _layer6_console_evidence(console_msgs)
    l7 = _layer7_trace_evidence(trace_path)
    l8 = _layer8_historical(kg, page_name, target, l1.data.get("error_type",""))
    l9 = _layer9_requirements(bv, page_name, step_result)

    layers = [l1, l2, l3, l4, l5, l6, l7, l8, l9]

    # Layer 10
    confidence, auto_report, severity = _layer10_confidence(layers)

    # Root cause from highest-scoring layer
    dominant = max(layers[1:], key=lambda l: l.score, default=l1)
    root_cause = f"{dominant.name}: {dominant.notes[0]}" if dominant.notes else l1.data.get("explanation", "Unknown")

    defect = AgenticDefect(
        defect_id   = f"DEF-{session_id[:8]}-{int(time.time()*100)%10000:04d}",
        session_id  = session_id,
        page_name   = page_name,
        step        = step_result.get("message", ""),
        action      = action,
        target      = target,
        error_type  = l1.data.get("error_type", "UNKNOWN"),
        root_cause  = root_cause,
        severity    = severity,
        confidence  = confidence,
        auto_report = auto_report,
        evidence    = [{"layer": l.layer, "name": l.name,
                        "score": l.score, "notes": l.notes, "data": l.data}
                       for l in layers],
        heal_stages = heal_stages,
        fingerprint = _fingerprint(page_name, target, l1.data.get("error_type","")),
    )

    _emit_defect(session_id, page_name, defect)
    return defect


def _emit_defect(session_id: str, page_name: str, defect: AgenticDefect) -> None:
    try:
        from logger import emit, terminal_log
        status = "🐛 AUTO-FILED" if defect.auto_report else "📋 observed"
        terminal_log(
            session_id, "DefectIntelligence",
            f"[{page_name}] {status} | {defect.severity} | "
            f"conf={defect.confidence:.2f} | {defect.error_type} | {defect.root_cause[:60]}",
            level="WARN" if defect.auto_report else "INFO",
            page=page_name,
        )
        emit(session_id, "defect_detected", {
            "agent":       "DefectIntelligence",
            "page":        page_name,
            "defect_id":   defect.defect_id,
            "severity":    defect.severity,
            "confidence":  defect.confidence,
            "auto_report": defect.auto_report,
            "error_type":  defect.error_type,
            "root_cause":  defect.root_cause,
            "action":      defect.action,
            "target":      defect.target,
            "layers":      len(defect.evidence),
        })
    except Exception:
        pass


def deduplicate(defects: List[AgenticDefect]) -> List[AgenticDefect]:
    """Remove duplicate defects (same page + target + error_type)."""
    seen: Dict[str, AgenticDefect] = {}
    for d in defects:
        if d.fingerprint not in seen or d.confidence > seen[d.fingerprint].confidence:
            seen[d.fingerprint] = d
    return list(seen.values())


def to_report_dict(defects: List[AgenticDefect]) -> List[dict]:
    """Convert defects to serializable dicts for the report agent."""
    return [
        {
            "defect_id":   d.defect_id,
            "page":        d.page_name,
            "step":        d.step,
            "action":      d.action,
            "target":      d.target,
            "error_type":  d.error_type,
            "root_cause":  d.root_cause,
            "severity":    d.severity,
            "confidence":  d.confidence,
            "auto_report": d.auto_report,
            "heal_stages": d.heal_stages,
            "timestamp":   d.timestamp,
            "evidence_summary": [
                {"layer": e["layer"], "name": e["name"],
                 "score": e["score"], "top_note": e["notes"][0] if e["notes"] else ""}
                for e in d.evidence
            ],
        }
        for d in defects
    ]
