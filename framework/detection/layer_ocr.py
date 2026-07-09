"""Layer 7: OCR + coordinate matching — Tesseract reads all text, finds target label."""
from __future__ import annotations
import tempfile
from typing import Optional, List, Dict, Any
from framework.core.element import Element, BoundingBox, ControlType, DetectionLayer
from framework.core.context import AppContext
from framework.utils.logger import get_logger

log = get_logger("agentui.layer.ocr")


class OCRLayer:
    def find(self, target: str, action: str, context: AppContext) -> Optional[Element]:
        image_bytes = self._capture(context)
        if not image_bytes:
            return None
        words = self._ocr(image_bytes)
        return self._match(words, target, image_bytes)

    @staticmethod
    def _capture(context: AppContext) -> Optional[bytes]:
        try:
            # For browser contexts use the Playwright page's own screenshot so
            # the returned pixel coordinates are viewport-relative (matching
            # page.mouse.click(x,y)).  The previous full-screen grab returned
            # physical monitor coordinates, which map to a completely different
            # (x,y) space — clicks aimed at OCR-detected positions would land
            # at wrong locations or nowhere at all in the browser viewport.
            if context.is_browser and context.browser and context.browser.page_object:
                return context.browser.page_object.screenshot()
            from framework.vision.screen_capture import capture_full_screen, capture_window
            if context.window and context.window.handle:
                return capture_window(context.window.handle)
            return capture_full_screen(monitor=context.monitor_index or 1)
        except Exception:
            return None

    @staticmethod
    def _ocr(image_bytes: bytes) -> List[Dict[str, Any]]:
        try:
            import pytesseract
            from PIL import Image
            import io

            img = Image.open(io.BytesIO(image_bytes))
            data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
            words = []
            for i, text in enumerate(data["text"]):
                if not text.strip():
                    continue
                conf = int(data["conf"][i])
                if conf < 40:
                    continue
                words.append({
                    "text": text.strip(),
                    "x": data["left"][i],
                    "y": data["top"][i],
                    "w": data["width"][i],
                    "h": data["height"][i],
                    "conf": conf,
                })
            return words
        except ImportError:
            log.debug("pytesseract not installed — OCR layer unavailable")
            return []
        except Exception as e:
            log.debug(f"OCR failed: {e}")
            return []

    @staticmethod
    def _match(words: List[Dict[str, Any]], target: str, image_bytes: bytes) -> Optional[Element]:
        """Find the word(s) matching target and return an element at an adjacent clickable area."""
        target_lower = target.lower()
        best = None
        best_score = 0

        for word in words:
            score = 0
            wt = word["text"].lower()
            if wt == target_lower:
                score = 100
            elif target_lower in wt:
                score = 80
            elif wt in target_lower:
                score = 60
            if score > best_score:
                best_score = score
                best = word

        if not best:
            return None

        # If the matched word is a label, look for an input/button to the right or below
        bbox = BoundingBox(
            best["x"], best["y"],
            best["w"] or 40, best["h"] or 20
        )

        return Element(
            name=target,
            detection_layer=DetectionLayer.OCR,
            control_type=ControlType.UNKNOWN,
            bbox=bbox,
            ocr_text=best["text"],
            confidence=best["conf"] / 100.0,
            raw=best,
        )
