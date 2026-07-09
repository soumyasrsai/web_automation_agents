"""Layer 5: OmniParser V2 screenshot → structured element detection."""
from __future__ import annotations
from typing import Optional, List
from framework.core.element import Element, DetectionLayer
from framework.core.context import AppContext
from framework.utils.logger import get_logger

log = get_logger("agentui.layer.omniparser")


class OmniParserLayer:
    def __init__(self):
        from framework.vision.omniparser_client import OmniParserClient
        self._client = OmniParserClient()

    def find(self, target: str, action: str, context: AppContext) -> Optional[Element]:
        image_bytes = self._capture(context)
        if not image_bytes:
            return None
        elements = self._client.parse(image_bytes)
        return self._client.find_element(elements, target, action)

    def find_all(self, context: AppContext) -> List[Element]:
        image_bytes = self._capture(context)
        if not image_bytes:
            return []
        return self._client.parse(image_bytes)

    @staticmethod
    def _capture(context: AppContext) -> Optional[bytes]:
        try:
            from framework.vision.screen_capture import capture_full_screen, capture_window
            if context.window and context.window.handle:
                return capture_window(context.window.handle)
            return capture_full_screen(monitor=context.monitor_index or 1)
        except Exception as e:
            log.debug(f"Screen capture failed: {e}")
            return None
