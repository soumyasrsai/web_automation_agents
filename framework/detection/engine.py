"""
7-Layer Element Detection Engine.

Tries each layer in order from fastest/most reliable to slowest/most capable.
Records wins/losses in the Knowledge Graph so subsequent runs skip failed layers.
"""
from __future__ import annotations
import time
from typing import Optional

from framework.core.element import Element, DetectionLayer
from framework.core.context import AppContext, AppType
from framework.core.exceptions import ElementNotFoundError
from framework.memory.knowledge_graph import KGRegistry, StrategyRecord
from framework.utils.logger import get_logger

log = get_logger("agentui.detection")


class ElementDetectionEngine:
    """
    Orchestrates all 7 detection layers.

    Usage:
        engine = ElementDetectionEngine()
        element = engine.find("Submit button", "click", context)
    """

    def __init__(self):
        from framework.detection.layer_uia import UIALayer
        from framework.detection.layer_dom import DOMLayer
        from framework.detection.layer_native import NativeAPILayer
        from framework.detection.layer_omniparser import OmniParserLayer
        from framework.detection.layer_vision import VisionLLMLayer
        from framework.detection.layer_ocr import OCRLayer

        self.layers = {
            DetectionLayer.UIA:         UIALayer(),
            DetectionLayer.DOM:         DOMLayer(),
            DetectionLayer.NATIVE_API:  NativeAPILayer(),
            DetectionLayer.OMNIPARSER:  OmniParserLayer(),
            DetectionLayer.VISION_LLM:  VisionLLMLayer(),
            DetectionLayer.OCR:         OCRLayer(),
        }

    def find(self, target: str, action: str, context: AppContext) -> Element:
        """
        Find target element using the 7-layer cascade.

        Layer order:
          1. KG Cache (uses best known strategy instantly)
          2. UIA (Windows accessibility)
          3. DOM (Playwright browser)
          4. Native API (SAP COM / Office COM)
          5. OmniParser V2 (screenshot → elements)
          6. Vision LLM (Claude vision → coordinate)
          7. OCR (Tesseract → label → adjacent click)

        Returns the found Element or raises ElementNotFoundError.
        """
        kg = KGRegistry.get(context.app_name or context.app_type.value)
        page_id = self._page_id(context)
        layers_tried = 0

        # ── Layer 1: KG Cache ──────────────────────────────────────────────
        cached_strategy = kg.best_strategy(page_id, target)
        if cached_strategy:
            log.debug(f"KG cache hit for '{target}' — trying {cached_strategy.layer}")
            el = self._try_layer(cached_strategy.layer, target, action, context)
            if el:
                el.detection_layer = DetectionLayer.KG_CACHE
                kg.record_win(page_id, target, cached_strategy.layer, cached_strategy.selector)
                return el
            # Cache miss — recorded as loss, fall through to full cascade
            kg.record_loss(page_id, target, cached_strategy.layer, cached_strategy.selector)

        # ── Layers 2–7: Full cascade ───────────────────────────────────────
        ordered_layers = self._get_layer_order(context)

        for layer_enum in ordered_layers:
            layers_tried += 1
            t0 = time.perf_counter()
            el = self._try_layer(layer_enum.value, target, action, context)
            elapsed = int((time.perf_counter() - t0) * 1000)

            if el:
                log.debug(f"Layer {layer_enum.value} found '{target}' in {elapsed}ms")
                selector = self._element_selector(el)
                kg.record_win(page_id, target, layer_enum.value, selector)
                return el
            else:
                log.debug(f"Layer {layer_enum.value} missed '{target}'")
                kg.record_loss(page_id, target, layer_enum.value, "")

        raise ElementNotFoundError(target, context.app_name, layers_tried)

    def find_all(self, context: AppContext) -> list:
        """Return all elements visible on the current screen via OmniParser."""
        op_layer = self.layers.get(DetectionLayer.OMNIPARSER)
        if op_layer:
            return op_layer.find_all(context)
        return []

    # ── Internals ──────────────────────────────────────────────────────────

    def _try_layer(self, layer_name: str, target: str, action: str, context: AppContext) -> Optional[Element]:
        layer_enum = DetectionLayer(layer_name) if layer_name in DetectionLayer._value2member_map_ else None
        if not layer_enum:
            return None
        layer = self.layers.get(layer_enum)
        if not layer:
            return None
        try:
            return layer.find(target, action, context)
        except Exception as e:
            log.debug(f"Layer {layer_name} threw: {type(e).__name__}: {e}")
            return None

    def _get_layer_order(self, context: AppContext) -> list:
        """Return the ordered list of layers to try based on app type."""
        if context.is_browser:
            # Browser has direct, lossless DOM access via Playwright — OCR
            # (Tesseract on a screenshot) is almost never useful here and
            # costs 20-30s per attempt. UIA (Windows Accessibility API) adds
            # ~5s with marginal benefit since DOM already covers everything
            # in the accessibility tree. Remove both from the browser cascade;
            # only re-add them if a non-DOM element is genuinely needed (e.g.
            # a Canvas-based UI) by configuring the context explicitly.
            return [
                DetectionLayer.DOM,
                DetectionLayer.OMNIPARSER,
                DetectionLayer.VISION_LLM,
            ]
        if context.is_sap:
            return [
                DetectionLayer.NATIVE_API,
                DetectionLayer.UIA,
                DetectionLayer.OMNIPARSER,
                DetectionLayer.VISION_LLM,
                DetectionLayer.OCR,
            ]
        if context.is_office:
            return [
                DetectionLayer.NATIVE_API,
                DetectionLayer.UIA,
                DetectionLayer.OMNIPARSER,
                DetectionLayer.VISION_LLM,
                DetectionLayer.OCR,
            ]
        if context.is_citrix:
            return [
                DetectionLayer.OMNIPARSER,
                DetectionLayer.VISION_LLM,
                DetectionLayer.OCR,
            ]
        # Default: desktop apps
        return [
            DetectionLayer.UIA,
            DetectionLayer.OMNIPARSER,
            DetectionLayer.VISION_LLM,
            DetectionLayer.OCR,
        ]

    @staticmethod
    def _page_id(context: AppContext) -> str:
        if context.browser and context.browser.url:
            # Strip query params for page identity
            url = context.browser.url.split("?")[0]
            return url
        if context.sap and context.sap.transaction:
            return context.sap.transaction
        if context.window and context.window.title:
            return context.window.title[:80]
        return context.app_name or "default"

    @staticmethod
    def _element_selector(el: Element) -> str:
        if el.automation_id:
            return f"uia:{el.automation_id}"
        if el.css_selector:
            return el.css_selector
        if el.sap_id:
            return el.sap_id
        if el.bbox:
            x, y = el.bbox.center
            return f"coord:{x},{y}"
        return el.name
