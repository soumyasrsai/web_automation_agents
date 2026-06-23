"""
agents/agentic/knowledge_graph.py — Application Knowledge Graph  [Phase 2 + 11]

Persistent memory of the application under test. Stored in SQLite as JSON,
loaded at the start of every session, updated after every page transition.

Graph model (NetworkX DiGraph):
  Nodes  — Pages:      {name, page_type, url, first_seen, visit_count}
  Edges  — Navigation: {trigger_label, trigger_selector, visit_count}

Learning stores (flat dicts persisted alongside the graph):
  locator_scores    — (label, strategy, selector) → {successes, failures}
                      Score = successes / (successes + failures + 1) * base_weight
                      Updated after every successful or failed element action.

  popup_patterns    — dismiss_selector → {popup_type, successes}
                      Learned from real popups encountered on this domain.

  page_fingerprints — page_type → {element_signatures: [...], first_seen}
                      Detect when the UI has changed between runs.

  timing_hints      — page_type → avg_load_ms
                      Drives smart-wait timeouts.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Dict, List, Optional, Tuple

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

try:
    import networkx as nx
    _HAS_NX = True
except ImportError:
    _HAS_NX = False

# Base weights by locator strategy — higher = try first
STRATEGY_BASE = {
    "data-testid":   95,
    "aria-role-name":90,
    "aria-label":    88,
    "id":            85,
    "name":          80,
    "label":         78,
    "placeholder":   72,
    "css":           65,
    "text-exact":    62,
    "text-partial":  55,
    "xpath":         50,
    "heuristic-css": 40,
    "vision":        35,
}


class ApplicationKnowledgeGraph:
    """
    Application-level persistent intelligence.

    Usage:
        kg = ApplicationKnowledgeGraph.load(app_domain)
        ...
        el, strategy = kg.best_locator("login_page", "username input")
        kg.record_success("login_page", "username input", strategy, selector)
        kg.save()
    """

    def __init__(self, app_domain: str):
        self.app_domain = app_domain
        self.graph = nx.DiGraph() if _HAS_NX else None
        self._pages: Dict[str, dict]     = {}   # name → meta
        self._edges: List[dict]          = []   # {from, to, trigger}
        self.locator_scores: Dict[str, dict]   = {}   # key → {successes,failures,strategy}
        self.popup_patterns: Dict[str, dict]   = {}   # selector → {type, successes}
        self.page_fingerprints: Dict[str, dict] = {}  # page_type → {sigs}
        self.timing_hints: Dict[str, float]    = {}   # page_type → avg_ms

    # ── Graph operations ───────────────────────────────────────────────────────

    def add_page(self, name: str, page_type: str, url: str) -> None:
        meta = self._pages.setdefault(name, {
            "page_type": page_type, "url": url,
            "first_seen": time.time(), "visit_count": 0,
        })
        meta["visit_count"] += 1
        meta["last_url"]     = url
        meta["page_type"]    = page_type
        if _HAS_NX and self.graph is not None:
            self.graph.add_node(name, **meta)

    def add_navigation(self, from_page: str, to_page: str, trigger: str) -> None:
        if _HAS_NX and self.graph is not None:
            if self.graph.has_edge(from_page, to_page):
                self.graph[from_page][to_page]["visit_count"] += 1
            else:
                self.graph.add_edge(from_page, to_page, trigger=trigger, visit_count=1)
        self._edges.append({"from": from_page, "to": to_page, "trigger": trigger,
                             "ts": time.time()})

    def find_path(self, from_page: str, to_page: str) -> List[str]:
        """Find navigation path between two pages using graph shortest-path."""
        if not _HAS_NX or self.graph is None:
            return []
        try:
            return list(nx.shortest_path(self.graph, from_page, to_page))
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return []

    def known_pages(self) -> List[str]:
        return list(self._pages.keys())

    def page_type_of(self, name: str) -> str:
        return self._pages.get(name, {}).get("page_type", "unknown")

    def find_page_by_type(self, page_type: str) -> Optional[str]:
        for name, meta in self._pages.items():
            if meta.get("page_type") == page_type:
                return name
        return None

    # ── Locator Scoring ────────────────────────────────────────────────────────

    @staticmethod
    def _loc_key(page_type: str, label: str, selector: str, strategy: str) -> str:
        return f"{page_type}|{label[:40]}|{strategy}|{selector[:60]}"

    def record_success(self, page_type: str, label: str,
                       selector: str, strategy: str) -> None:
        key = self._loc_key(page_type, label, selector, strategy)
        entry = self.locator_scores.setdefault(key, {
            "successes": 0, "failures": 0,
            "strategy": strategy, "selector": selector,
            "label": label, "page_type": page_type,
        })
        entry["successes"] += 1
        entry["last_success"] = time.time()

    def record_failure(self, page_type: str, label: str,
                       selector: str, strategy: str) -> None:
        key = self._loc_key(page_type, label, selector, strategy)
        entry = self.locator_scores.setdefault(key, {
            "successes": 0, "failures": 0,
            "strategy": strategy, "selector": selector,
            "label": label, "page_type": page_type,
        })
        entry["failures"] += 1

    def score_for(self, page_type: str, label: str,
                  selector: str, strategy: str) -> float:
        """
        Composite score = base_weight(strategy) × historical_rate
        historical_rate = successes / (successes + failures + 1)
        First use: returns base_weight (no history penalty).
        """
        base = STRATEGY_BASE.get(strategy, 40)
        key  = self._loc_key(page_type, label, selector, strategy)
        entry = self.locator_scores.get(key)
        if not entry:
            return float(base)
        s, f = entry.get("successes", 0), entry.get("failures", 0)
        rate = (s + 1) / (s + f + 2)   # Laplace smoothing
        return round(base * rate, 2)

    def best_selectors(self, page_type: str, label: str) -> List[Tuple[str, str, float]]:
        """
        Return all known (selector, strategy, score) for this label on this page type,
        sorted by score descending.
        """
        prefix = f"{page_type}|{label[:40]}|"
        results = []
        for key, entry in self.locator_scores.items():
            if key.startswith(prefix) or entry.get("label", "")[:40] == label[:40]:
                if entry.get("page_type") == page_type:
                    s = self.score_for(page_type, label,
                                       entry["selector"], entry["strategy"])
                    results.append((entry["selector"], entry["strategy"], s))
        return sorted(results, key=lambda x: -x[2])

    # ── Popup Patterns ─────────────────────────────────────────────────────────

    def record_popup_dismissed(self, popup_type: str, selector: str) -> None:
        entry = self.popup_patterns.setdefault(selector, {
            "popup_type": popup_type, "successes": 0, "last_seen": 0
        })
        entry["successes"] += 1
        entry["last_seen"] = time.time()

    def learned_popup_selectors(self) -> List[Tuple[str, str]]:
        """Return [(selector, popup_type)] sorted by most successful."""
        items = sorted(self.popup_patterns.items(),
                       key=lambda x: -x[1].get("successes", 0))
        return [(sel, meta["popup_type"]) for sel, meta in items if meta.get("successes", 0) > 0]

    # ── Page Fingerprints ──────────────────────────────────────────────────────

    def update_fingerprint(self, page_type: str, element_signatures: List[str]) -> bool:
        """
        Store fingerprint.  Returns True if changed from previous (UI changed).
        """
        new_sig = sorted(element_signatures)
        old     = self.page_fingerprints.get(page_type, {})
        changed = old.get("signatures") != new_sig
        self.page_fingerprints[page_type] = {
            "signatures": new_sig,
            "last_seen":  time.time(),
            "changed":    changed,
        }
        return changed

    def fingerprint_changed(self, page_type: str) -> bool:
        return self.page_fingerprints.get(page_type, {}).get("changed", False)

    # ── Timing Hints ──────────────────────────────────────────────────────────

    def record_load_time(self, page_type: str, elapsed_ms: float) -> None:
        old = self.timing_hints.get(page_type, elapsed_ms)
        self.timing_hints[page_type] = round(old * 0.7 + elapsed_ms * 0.3, 1)

    def expected_load_ms(self, page_type: str, default: float = 3000) -> float:
        return self.timing_hints.get(page_type, default) * 1.5   # 50% headroom

    # ── Persistence ───────────────────────────────────────────────────────────

    def save(self) -> None:
        """Persist graph to SQLite kg table."""
        try:
            import database as db
            payload = {
                "pages":             self._pages,
                "edges":             self._edges[-500:],  # keep last 500 navigations
                "locator_scores":    self.locator_scores,
                "popup_patterns":    self.popup_patterns,
                "page_fingerprints": self.page_fingerprints,
                "timing_hints":      self.timing_hints,
            }
            db.upsert_knowledge_graph(self.app_domain, payload)
        except Exception:
            pass

    @classmethod
    def load(cls, app_domain: str) -> "ApplicationKnowledgeGraph":
        """Load from SQLite, or return a fresh empty graph."""
        kg = cls(app_domain)
        try:
            import database as db
            row = db.get_knowledge_graph(app_domain)
            if row:
                data = json.loads(row) if isinstance(row, str) else row
                kg._pages             = data.get("pages", {})
                kg._edges             = data.get("edges", [])
                kg.locator_scores     = data.get("locator_scores", {})
                kg.popup_patterns     = data.get("popup_patterns", {})
                kg.page_fingerprints  = data.get("page_fingerprints", {})
                kg.timing_hints       = data.get("timing_hints", {})
                # Rebuild NetworkX graph
                if _HAS_NX:
                    for name, meta in kg._pages.items():
                        kg.graph.add_node(name, **meta)
                    for e in kg._edges:
                        kg.graph.add_edge(e["from"], e["to"],
                                          trigger=e.get("trigger", ""),
                                          visit_count=1)
        except Exception:
            pass
        return kg

    def summary(self) -> str:
        np = len(self._pages)
        ne = len(self._edges)
        nl = len(self.locator_scores)
        fp = len(self.page_fingerprints)
        return (f"KG[{self.app_domain}]: {np} pages, {ne} navigations, "
                f"{nl} locator scores, {fp} fingerprints")
