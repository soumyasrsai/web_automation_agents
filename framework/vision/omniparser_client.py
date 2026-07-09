"""OmniParser V2 client — converts screenshots to structured element lists."""
from __future__ import annotations
import base64
import hashlib
import json
import os
import time
from typing import List, Dict, Any, Optional

from framework.core.element import Element, BoundingBox, ControlType, DetectionLayer
from framework.utils.logger import get_logger

log = get_logger("agentui.omniparser")


def _b64(image_bytes: bytes) -> str:
    return base64.b64encode(image_bytes).decode()


def _map_type(label: str) -> ControlType:
    label_lower = label.lower()
    mapping = {
        "button": ControlType.BUTTON,
        "input": ControlType.INPUT,
        "text field": ControlType.INPUT,
        "checkbox": ControlType.CHECKBOX,
        "radio": ControlType.RADIO,
        "dropdown": ControlType.DROPDOWN,
        "select": ControlType.DROPDOWN,
        "link": ControlType.LINK,
        "table": ControlType.TABLE,
        "tab": ControlType.TAB,
        "menu": ControlType.MENU,
        "image": ControlType.IMAGE,
        "icon": ControlType.IMAGE,
        "text": ControlType.TEXT,
        "label": ControlType.TEXT,
    }
    for key, ct in mapping.items():
        if key in label_lower:
            return ct
    return ControlType.UNKNOWN


class OmniParserClient:
    """
    Wraps the OmniParser V2 HTTP API (hosted locally or in the cloud).
    Also supports direct model calls if the library is installed locally.

    Cache: identical screenshot hashes are not re-parsed within ttl_s seconds.
    """

    def __init__(self, api_url: Optional[str] = None, confidence_threshold: float = 0.7, ttl_s: int = 30):
        # All 5 call sites across the codebase construct this with no args,
        # relying on the default to match wherever OmniParser is actually
        # hosted. It previously hardcoded localhost:8000, silently ignoring
        # .env's OMNIPARSER_URL (e.g. localhost:7861) — every call hit the
        # wrong port unless a caller explicitly passed api_url (none did).
        self.api_url = (api_url or os.getenv("OMNIPARSER_URL") or "http://localhost:8000").rstrip("/")
        self.confidence_threshold = confidence_threshold
        self.ttl_s = ttl_s
        self._cache: Dict[str, Dict[str, Any]] = {}  # hash → {ts, elements}

    def parse(self, image_bytes: bytes) -> List[Element]:
        """
        Parse a screenshot and return a list of detected UI elements.
        Caches results by image hash to avoid redundant API calls.
        """
        img_hash = hashlib.md5(image_bytes).hexdigest()

        # Cache hit
        cached = self._cache.get(img_hash)
        if cached and (time.time() - cached["ts"]) < self.ttl_s:
            return cached["elements"]

        elements = self._call_api(image_bytes, img_hash)

        # Update cache
        self._cache[img_hash] = {"ts": time.time(), "elements": elements}
        # Keep cache small
        if len(self._cache) > 100:
            oldest = min(self._cache, key=lambda k: self._cache[k]["ts"])
            del self._cache[oldest]

        return elements

    def _call_api(self, image_bytes: bytes, img_hash: str) -> List[Element]:
        try:
            import httpx
            resp = httpx.post(
                f"{self.api_url}/parse",
                json={"image": _b64(image_bytes)},
                timeout=30,
            )
            resp.raise_for_status()
            raw = resp.json()
            return self._parse_response(raw)
        except Exception as e:
            log.warning(f"OmniParser API unavailable ({e}) — trying local model")
            return self._local_parse(image_bytes)

    def _local_parse(self, image_bytes: bytes) -> List[Element]:
        """Fall back to running OmniParser directly if installed locally."""
        try:
            from PIL import Image
            import io

            # Try to import OmniParser model (must be installed separately)
            from util.utils import check_ocr_box, get_caption_model_processor, get_som_labeled_img

            img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            # This is a simplified call — actual OmniParser usage is more complex
            # For now return an empty list if local model not fully configured
            log.warning("Local OmniParser model not fully configured — returning empty elements")
            return []
        except ImportError:
            log.warning("OmniParser not installed locally — skipping element parsing")
            return []

    def _parse_response(self, raw: Any) -> List[Element]:
        """Convert raw OmniParser JSON response into Element objects."""
        elements: List[Element] = []

        items = raw if isinstance(raw, list) else raw.get("elements", raw.get("boxes", []))
        for item in items:
            confidence = float(item.get("confidence", item.get("score", 1.0)))
            if confidence < self.confidence_threshold:
                continue

            label = str(item.get("label", item.get("text", item.get("content", ""))))

            # BoundingBox — handle multiple formats
            bbox = None
            if "bbox" in item:
                b = item["bbox"]
                if isinstance(b, (list, tuple)) and len(b) == 4:
                    bbox = BoundingBox.from_xyxy(int(b[0]), int(b[1]), int(b[2]), int(b[3]))
                elif isinstance(b, dict):
                    bbox = BoundingBox.from_dict(b)
            elif "x" in item:
                bbox = BoundingBox(
                    int(item.get("x", 0)), int(item.get("y", 0)),
                    int(item.get("w", item.get("width", 0))),
                    int(item.get("h", item.get("height", 0))),
                )

            elem = Element(
                name=label,
                detection_layer=DetectionLayer.OMNIPARSER,
                control_type=_map_type(label),
                bbox=bbox,
                confidence=confidence,
                visual_label=label,
                raw=item,
            )
            elements.append(elem)

        return elements

    def find_element(self, elements: List[Element], target: str, action: str = "") -> Optional[Element]:
        """
        Use LLM to semantically match target description to one of the parsed elements.
        Returns the best matching Element or None.
        """
        if not elements:
            return None

        try:
            from framework.utils.llm import call_llm
            candidates = [
                {"index": i, "label": el.name, "type": el.control_type.value, "bbox": el.bbox.to_dict() if el.bbox else {}}
                for i, el in enumerate(elements)
            ]
            system = "You are a UI element matcher. Return the index (integer) of the element that best matches the target. Respond with JSON: {\"index\": N, \"confidence\": 0.0-1.0, \"reason\": \"...\"}"
            user = f"Target: {target}\nAction: {action}\nElements: {json.dumps(candidates)}"
            raw = call_llm(system=system, user=user, json_response=True, max_tokens=256)
            result = json.loads(raw)
            idx = int(result.get("index", -1))
            confidence = float(result.get("confidence", 0.0))
            if 0 <= idx < len(elements) and confidence >= self.confidence_threshold:
                return elements[idx]
        except Exception as e:
            log.warning(f"LLM element matching failed: {e}")

        # Fallback: simple fuzzy label match
        target_lower = target.lower()
        for el in elements:
            if target_lower in el.name.lower() or el.name.lower() in target_lower:
                return el

        return None
