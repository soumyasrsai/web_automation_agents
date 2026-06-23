"""
agents/agentic/self_healer.py — 5-Stage Self-Healing Cascade  [Phase 5]

When the executor can't find an element, the healer runs through 5 escalating
recovery strategies before giving up:

  Stage 1 — Ranked alternative selectors (from KnowledgeGraph history)
  Stage 2 — Semantic A11y tree search (role + name similarity)
  Stage 3 — Knowledge Graph navigation (maybe we're on the wrong page)
  Stage 4 — Vision / OCR fallback (screenshot text matching)
  Stage 5 — LLM recovery (analyze DOM, suggest new selector)

Returns a HealResult with the recovered locator or failure reason.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ── Result type ───────────────────────────────────────────────────────────────

@dataclass
class HealResult:
    success:     bool
    stage:       int           # 1-5; 0 = did not attempt
    strategy:    str           # description of what worked
    locator:     Optional[Any] = None   # Playwright Locator if recovered
    selector:    str           = ""
    log:         List[str]     = field(default_factory=list)
    error:       str           = ""


# ── Stage 1: Ranked alternatives from Knowledge Graph ────────────────────────

def _stage1_ranked_alternatives(page: Any, target: str, page_type: str,
                                 kg, action: str) -> HealResult:
    """Try selectors that have historically worked for this label on this page type."""
    if kg is None:
        return HealResult(False, 1, "no-kg")

    candidates = kg.best_selectors(page_type, target)
    log = []
    for selector, strategy, score in candidates:
        try:
            loc = page.locator(selector)
            if loc.count() > 0 and loc.first.is_visible():
                log.append(f"  Stage1: hit '{selector}' via {strategy} (score={score:.1f})")
                return HealResult(True, 1, f"kg-history:{strategy}",
                                  locator=loc.first, selector=selector, log=log)
            log.append(f"  Stage1: miss '{selector[:40]}' (not visible)")
        except Exception as e:
            log.append(f"  Stage1: error '{selector[:40]}': {e}")
    return HealResult(False, 1, "no-match", log=log)


# ── Stage 2: Semantic Accessibility Tree search ───────────────────────────────

def _ax_nodes_flat(snapshot: dict, out: list) -> None:
    if not snapshot:
        return
    out.append(snapshot)
    for child in snapshot.get("children", []):
        _ax_nodes_flat(child, out)


def _stage2_ax_semantic(page: Any, target: str) -> HealResult:
    """
    Walk the A11y tree looking for a node whose name or role matches
    the target label with >= 60% similarity.
    """
    log = []
    try:
        snap = page.accessibility.snapshot()
        if not snap:
            return HealResult(False, 2, "no-ax-snap", log=["  Stage2: no A11y snapshot"])

        nodes = []
        _ax_nodes_flat(snap, nodes)

        target_lower = target.lower()
        best_score   = 0.0
        best_node    = None

        for node in nodes:
            name  = (node.get("name")  or "").lower()
            role  = (node.get("role")  or "").lower()
            label = (node.get("label") or "").lower()
            candidate = f"{name} {role} {label}"

            score = difflib.SequenceMatcher(None, target_lower, candidate).ratio()
            if score > best_score:
                best_score = score
                best_node  = node

        if best_node and best_score >= 0.6:
            node_name = best_node.get("name", "")
            node_role = best_node.get("role", "")
            log.append(f"  Stage2: A11y match '{node_name}' role={node_role} "
                       f"score={best_score:.2f}")
            try:
                loc = page.get_by_role(node_role, name=node_name)
                if loc.count() > 0:
                    return HealResult(True, 2, f"ax-semantic:{node_role}",
                                      locator=loc.first, selector=f"[role={node_role}]",
                                      log=log)
            except Exception as e:
                log.append(f"  Stage2: locator failed: {e}")

        log.append(f"  Stage2: best score={best_score:.2f} — below threshold")
    except Exception as e:
        log.append(f"  Stage2: error: {e}")

    return HealResult(False, 2, "ax-no-match", log=log)


# ── Stage 3: Knowledge Graph navigation (wrong page?) ────────────────────────

def _stage3_graph_navigation(page: Any, target: str, page_type: str,
                              kg, expected_page_type: str = "") -> HealResult:
    """
    If the current page_type doesn't match where we expect to find the element,
    navigate using the knowledge graph to find the right page.
    """
    log = []
    if kg is None:
        return HealResult(False, 3, "no-kg", log=log)
    if not expected_page_type or expected_page_type == page_type:
        return HealResult(False, 3, "same-page", log=log)

    path = kg.find_path(page_type, expected_page_type)
    if not path:
        log.append(f"  Stage3: no graph path {page_type} → {expected_page_type}")
        return HealResult(False, 3, "no-path", log=log)

    log.append(f"  Stage3: graph path found: {' → '.join(path)}")
    # Navigation is a hint — the orchestrator handles actual navigation.
    # Return success = False but attach path info so orchestrator can act on it.
    return HealResult(False, 3, f"navigate:{' → '.join(path)}", log=log,
                      error=f"need_navigation:{expected_page_type}")


# ── Stage 4: Vision / OCR fallback ───────────────────────────────────────────

def _stage4_vision_ocr(page: Any, target: str) -> HealResult:
    """
    Look for target text on the rendered page, but only succeed when the
    matched element is interactive (input/button/a/select/textarea).
    This prevents strict-mode violations from matching decorative labels or divs.
    """
    log = ["  Stage4: vision/OCR search"]
    target_words = [w for w in re.split(r'\W+', target.lower()) if len(w) > 2]
    if not target_words:
        return HealResult(False, 4, "no-keywords", log=log)

    for word in target_words:
        interactive_sels = [
            f'button:has-text("{word}")',
            f'[role="button"]:has-text("{word}")',
            f'a:has-text("{word}")',
            f'input[value*="{word}" i]',
            f'input[placeholder*="{word}" i]',
            f'select:has-text("{word}")',
            f'textarea:has-text("{word}")',
        ]
        for sel in interactive_sels:
            try:
                loc = page.locator(sel)
                if loc.count() > 0:
                    loc.first.wait_for(state="visible", timeout=2000)
                    log.append(f"  Stage4: found interactive element via '{sel}'")
                    return HealResult(True, 4, f"vision-text:{word}",
                                      locator=loc.first, selector=sel, log=log)
            except Exception:
                pass
        log.append(f"  Stage4: '{word}' — no interactive element matched")

    log.append(f"  Stage4: target words {target_words} — no interactive element found")
    return HealResult(False, 4, "not-visible", log=log)


# ── Stage 5: LLM recovery ─────────────────────────────────────────────────────

_LLM_HEAL_PROMPT = """\
You are a Playwright automation expert helping recover from a failed element lookup.

FAILED TO FIND: "{target}"
ACTION NEEDED: {action}
PAGE TYPE: {page_type}
CURRENT URL: {url}

DOM EXCERPT (first 3000 chars):
{dom}

Respond with a JSON object (no markdown):
{{
  "selector": "<CSS or text= selector that will locate the element>",
  "strategy": "<brief explanation>",
  "confidence": <0.0-1.0>
}}

Rules:
- Prefer data-testid, aria-label, id, then CSS attributes
- Do NOT use XPath
- If the element genuinely does not exist, set selector to "" and confidence to 0
"""


def _stage5_llm_recovery(page: Any, target: str, action: str,
                          page_type: str) -> HealResult:
    """Ask the LLM to suggest an alternative selector from the DOM."""
    log = ["  Stage5: LLM recovery"]
    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            return HealResult(False, 5, "no-llm", log=log)

        url = page.url
        dom = page.content()[:3000]

        prompt = _LLM_HEAL_PROMPT.format(
            target=target, action=action,
            page_type=page_type, url=url, dom=dom
        )

        raw = call_llm(prompt, temperature=0.2)
        if not raw:
            return HealResult(False, 5, "llm-empty", log=log)

        import json, re as _re
        m = _re.search(r'\{.*\}', raw, _re.DOTALL)
        if not m:
            log.append(f"  Stage5: LLM returned non-JSON: {raw[:100]}")
            return HealResult(False, 5, "llm-bad-json", log=log)

        data = json.loads(m.group())
        selector   = data.get("selector", "")
        confidence = float(data.get("confidence", 0))
        strategy   = data.get("strategy", "llm")

        if not selector or confidence < 0.3:
            log.append(f"  Stage5: LLM confidence too low ({confidence:.2f})")
            return HealResult(False, 5, "llm-low-conf", log=log)

        log.append(f"  Stage5: LLM suggests '{selector}' ({strategy}) conf={confidence:.2f}")
        try:
            loc = page.locator(selector)
            if loc.count() > 0:
                return HealResult(True, 5, f"llm:{strategy}",
                                  locator=loc.first, selector=selector, log=log)
            log.append(f"  Stage5: selector '{selector}' not found on page")
        except Exception as e:
            log.append(f"  Stage5: locator error: {e}")

    except Exception as e:
        log.append(f"  Stage5: error: {e}")

    return HealResult(False, 5, "llm-failed", log=log)


# ── Public API ────────────────────────────────────────────────────────────────

def heal(page: Any,
         target: str,
         action: str,
         page_type: str = "unknown",
         kg=None,
         expected_page_type: str = "",
         session_id: str = "",
         page_name: str = "") -> HealResult:
    """
    Run the 5-stage healing cascade.

    Returns the first HealResult with success=True, or the Stage 5 result
    (which will have success=False if all stages failed).
    """
    log_prefix = f"[{page_name}] heal('{target[:30]}', {action}): "
    all_log: List[str] = []

    # Stage 1
    r1 = _stage1_ranked_alternatives(page, target, page_type, kg, action)
    all_log.extend(r1.log)
    if r1.success:
        _emit_heal(session_id, page_name, 1, "kg-ranked-selectors", target, True, all_log)
        return r1

    # Stage 2
    r2 = _stage2_ax_semantic(page, target)
    all_log.extend(r2.log)
    if r2.success:
        _emit_heal(session_id, page_name, 2, "ax-semantic-search", target, True, all_log)
        return r2

    # Stage 3 — returns a navigation hint, not a locator
    r3 = _stage3_graph_navigation(page, target, page_type, kg, expected_page_type)
    all_log.extend(r3.log)
    if r3.error and r3.error.startswith("need_navigation:"):
        _emit_heal(session_id, page_name, 3, "graph-navigate", target, False, all_log)
        return r3   # caller must handle navigation

    # Stage 4
    r4 = _stage4_vision_ocr(page, target)
    all_log.extend(r4.log)
    if r4.success:
        _emit_heal(session_id, page_name, 4, "vision-ocr", target, True, all_log)
        return r4

    # Stage 5
    r5 = _stage5_llm_recovery(page, target, action, page_type)
    all_log.extend(r5.log)
    _emit_heal(session_id, page_name, 5, "llm-recovery", target, r5.success, all_log)
    r5.log = all_log
    return r5


def _emit_heal(session_id: str, page_name: str, stage: int,
               strategy: str, target: str, success: bool, log: list) -> None:
    if not session_id:
        return
    try:
        from logger import emit, terminal_log
        status = "✓ recovered" if success else "✗ failed"
        terminal_log(
            session_id, "SelfHealer",
            f"[{page_name}] Stage {stage} ({strategy}) {status} for '{target[:30]}'",
            level="INFO" if success else "WARN", page=page_name,
        )
        emit(session_id, "heal_attempt", {
            "agent": "SelfHealer",
            "page":  page_name,
            "stage": stage,
            "strategy": strategy,
            "target": target,
            "success": success,
            "log":   "\n".join(log[-5:]),
        })
    except Exception:
        pass
