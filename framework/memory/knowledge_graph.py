"""
Knowledge Graph — per-application learning memory.

Records which detection layer and selector succeeded/failed for each element
so that subsequent runs skip slow layers and go directly to what works.
"""
from __future__ import annotations
import json
import time
import threading
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field, asdict
from datetime import datetime


@dataclass
class StrategyRecord:
    """Outcome history for one detection strategy targeting one element."""
    layer: str           # uia | dom | sap_scripting | omniparser | vision_llm | ocr
    selector: str        # the actual selector / coordinate / SAP ID used
    wins: int = 0
    losses: int = 0
    last_win: str = ""   # ISO date string
    last_loss: str = ""

    @property
    def win_rate(self) -> float:
        total = self.wins + self.losses
        return self.wins / total if total > 0 else 0.0

    @property
    def is_reliable(self) -> bool:
        return self.win_rate >= 0.8 and self.wins >= 3


@dataclass
class ElementRecord:
    """All strategies ever tried for a single named element within an app page."""
    element_name: str
    best_layer: str = ""
    strategies: List[StrategyRecord] = field(default_factory=list)

    def best_strategy(self) -> Optional[StrategyRecord]:
        reliable = [s for s in self.strategies if s.is_reliable]
        if reliable:
            return max(reliable, key=lambda s: s.win_rate)
        return None

    def record_win(self, layer: str, selector: str) -> None:
        today = datetime.utcnow().date().isoformat()
        for s in self.strategies:
            if s.layer == layer and s.selector == selector:
                s.wins += 1
                s.last_win = today
                self.best_layer = layer
                return
        # New strategy
        self.strategies.append(StrategyRecord(layer=layer, selector=selector, wins=1, last_win=today))
        self.best_layer = layer

    def record_loss(self, layer: str, selector: str) -> None:
        today = datetime.utcnow().date().isoformat()
        for s in self.strategies:
            if s.layer == layer and s.selector == selector:
                s.losses += 1
                s.last_loss = today
                return
        self.strategies.append(StrategyRecord(layer=layer, selector=selector, losses=1, last_loss=today))


@dataclass
class PageRecord:
    """Knowledge about a specific page/screen within an app."""
    page_id: str          # URL, SAP t-code, window title hash, etc.
    page_type: str = ""
    avg_load_ms: float = 0.0
    elements: Dict[str, ElementRecord] = field(default_factory=dict)
    popups: List[Dict[str, Any]] = field(default_factory=list)
    error_patterns: List[Dict[str, str]] = field(default_factory=list)

    def get_element(self, name: str) -> Optional[ElementRecord]:
        return self.elements.get(name)

    def get_or_create_element(self, name: str) -> ElementRecord:
        if name not in self.elements:
            self.elements[name] = ElementRecord(element_name=name)
        return self.elements[name]


class KnowledgeGraph:
    """
    Per-application Knowledge Graph.

    Thread-safe; persists to a JSON file keyed by app_id.
    In multi-robot setups the file is on a shared NFS mount or Redis.
    """

    def __init__(self, app_id: str, storage_dir: Optional[Path] = None):
        self.app_id = app_id
        self.storage_dir = storage_dir or Path("knowledge_graphs")
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._path = self.storage_dir / f"{self._safe_filename(app_id)}.json"
        # RLock, not Lock: record_win/record_loss/record_page_load/record_popup/
        # record_error_pattern all hold this lock while calling _save(), which
        # calls export_snapshot(), which re-acquires it on the SAME thread. A
        # plain Lock deadlocks there forever (confirmed live via py-spy: every
        # run hung permanently the instant its first page finished and
        # kg_updater_node tried to persist the learned strategy).
        self._lock = threading.RLock()
        self._pages: Dict[str, PageRecord] = {}
        self._load()

    # ── Public API ─────────────────────────────────────────────────────────

    def best_strategy(self, page_id: str, element_name: str) -> Optional[StrategyRecord]:
        """Return the best known strategy, or None if no history exists."""
        with self._lock:
            page = self._pages.get(page_id)
            if not page:
                return None
            elem = page.get_element(element_name)
            if not elem:
                return None
            return elem.best_strategy()

    def record_win(self, page_id: str, element_name: str, layer: str, selector: str) -> None:
        with self._lock:
            self._get_or_create_page(page_id).get_or_create_element(element_name).record_win(layer, selector)
            self._save()

    def record_loss(self, page_id: str, element_name: str, layer: str, selector: str) -> None:
        with self._lock:
            self._get_or_create_page(page_id).get_or_create_element(element_name).record_loss(layer, selector)
            self._save()

    def record_page_load(self, page_id: str, load_ms: float, page_type: str = "") -> None:
        with self._lock:
            page = self._get_or_create_page(page_id)
            if page.avg_load_ms == 0:
                page.avg_load_ms = load_ms
            else:
                page.avg_load_ms = (page.avg_load_ms * 0.7) + (load_ms * 0.3)  # EWMA
            if page_type:
                page.page_type = page_type
            self._save()

    def record_popup(self, page_id: str, selector: str, popup_type: str) -> None:
        with self._lock:
            page = self._get_or_create_page(page_id)
            for popup in page.popups:
                if popup.get("selector") == selector:
                    popup["wins"] = popup.get("wins", 0) + 1
                    self._save()
                    return
            page.popups.append({"selector": selector, "popup_type": popup_type, "wins": 1})
            self._save()

    def record_error_pattern(self, page_id: str, error: str, meaning: str, fix: str) -> None:
        with self._lock:
            page = self._get_or_create_page(page_id)
            for ep in page.error_patterns:
                if ep.get("error") == error:
                    return  # already recorded
            page.error_patterns.append({"error": error, "meaning": meaning, "fix": fix})
            self._save()

    def get_known_popups(self, page_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            page = self._pages.get(page_id)
            return page.popups if page else []

    def get_error_patterns(self, page_id: str) -> List[Dict[str, str]]:
        with self._lock:
            page = self._pages.get(page_id)
            return page.error_patterns if page else []

    def export_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "app_id": self.app_id,
                "last_updated": datetime.utcnow().isoformat(),
                "pages": {pid: self._page_to_dict(p) for pid, p in self._pages.items()},
            }

    def import_snapshot(self, snapshot: Dict[str, Any]) -> None:
        with self._lock:
            for pid, pdata in snapshot.get("pages", {}).items():
                page = self._get_or_create_page(pid)
                page.page_type = pdata.get("page_type", "")
                page.avg_load_ms = pdata.get("avg_load_ms", 0.0)
                page.popups = pdata.get("popups", [])
                page.error_patterns = pdata.get("error_patterns", [])
                for ename, edata in pdata.get("elements", {}).items():
                    elem = page.get_or_create_element(ename)
                    elem.best_layer = edata.get("best_layer", "")
                    elem.strategies = [
                        StrategyRecord(**s) for s in edata.get("strategies", [])
                    ]
            self._save()

    # ── Internals ──────────────────────────────────────────────────────────

    def _get_or_create_page(self, page_id: str) -> PageRecord:
        if page_id not in self._pages:
            self._pages[page_id] = PageRecord(page_id=page_id)
        return self._pages[page_id]

    def _save(self) -> None:
        try:
            data = self.export_snapshot()
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self._path)
        except Exception:
            pass  # never crash the automation because of KG save failure

    def _load(self) -> None:
        if self._path.exists():
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self.import_snapshot(data)
            except Exception:
                pass  # corrupt file → start fresh

    @staticmethod
    def _safe_filename(app_id: str) -> str:
        return re.sub(r"[^\w\-]", "_", app_id)[:80] if app_id else "default"

    @staticmethod
    def _page_to_dict(page: PageRecord) -> Dict[str, Any]:
        return {
            "page_type": page.page_type,
            "avg_load_ms": page.avg_load_ms,
            "popups": page.popups,
            "error_patterns": page.error_patterns,
            "elements": {
                name: {
                    "best_layer": elem.best_layer,
                    "strategies": [asdict(s) for s in elem.strategies],
                }
                for name, elem in page.elements.items()
            },
        }


import re  # needed by _safe_filename


class KGRegistry:
    """Global registry of KnowledgeGraph instances (one per app_id)."""
    _graphs: Dict[str, KnowledgeGraph] = {}
    _lock = threading.Lock()

    @classmethod
    def get(cls, app_id: str, storage_dir: Optional[Path] = None) -> KnowledgeGraph:
        with cls._lock:
            if app_id not in cls._graphs:
                cls._graphs[app_id] = KnowledgeGraph(app_id, storage_dir)
            return cls._graphs[app_id]
