"""Layer 6: Vision LLM — Claude analyses screenshot + accessibility tree and returns coordinates."""
from __future__ import annotations
import tempfile
from typing import Optional
from framework.core.element import Element, BoundingBox, ControlType, DetectionLayer
from framework.core.context import AppContext
from framework.utils.logger import get_logger

log = get_logger("agentui.layer.vision")


def _a11y_to_text(node: dict, max_chars: int = 3000, _depth: int = 0) -> str:
    """Flatten an accessibility tree snapshot to compact text for Vision LLM context.

    Produces lines like:
      [button] Login
      [textbox] Username = standard_user
    Depth-indented so the LLM understands hierarchy without verbose JSON."""
    if not isinstance(node, dict):
        return ""
    role = node.get("role", "")
    name = node.get("name", "")
    value = node.get("value", "")
    parts: list = []
    if role and name:
        line = f"{'  ' * _depth}[{role}] {name}"
        if value:
            line += f" = {value}"
        parts.append(line)
    for child in (node.get("children") or []):
        child_text = _a11y_to_text(child, max_chars, _depth + 1)
        if child_text:
            parts.append(child_text)
    result = "\n".join(parts)
    return result[:max_chars]


class VisionLLMLayer:
    def find(self, target: str, action: str, context: AppContext) -> Optional[Element]:
        screenshot_info = self._screenshot(context)
        if not screenshot_info:
            return None
        screenshot_path, scale = screenshot_info

        # Dual-observation: if we have a live Playwright page, include the
        # accessibility tree snapshot so the LLM has both visual + semantic
        # context — the same strategy used by UFO² and Claude Computer Use.
        dom_snapshot = ""
        page_url = ""
        if context.is_browser and context.browser and context.browser.page_object:
            page_obj = context.browser.page_object
            page_url = context.browser.url or ""
            try:
                a11y = page_obj.accessibility.snapshot()
                if a11y:
                    dom_snapshot = _a11y_to_text(a11y)
            except Exception:
                pass

        if dom_snapshot:
            from framework.vision.vision_llm import locate_element_dual_obs
            result = locate_element_dual_obs(
                screenshot_path, target, action,
                dom_snapshot=dom_snapshot,
                page_url=page_url,
            )
        else:
            from framework.vision.vision_llm import locate_element
            result = locate_element(screenshot_path, target, action)

        if result and result.get("found"):
            # LLM coordinates are in the resized image's pixel space; divide
            # by scale to get back to the original viewport/screen pixel space
            # that page.mouse.click(x,y) (and desktop mouse events) expect.
            inv = 1.0 / scale if scale and scale > 0 else 1.0
            x = int(result.get("x", 0) * inv)
            y = int(result.get("y", 0) * inv)
            w = int(result.get("width", 20) * inv)
            h = int(result.get("height", 20) * inv)
            bbox = BoundingBox(x - w // 2, y - h // 2, w, h)
            return Element(
                name=target,
                detection_layer=DetectionLayer.VISION_LLM,
                control_type=ControlType.UNKNOWN,
                bbox=bbox,
                confidence=float(result.get("confidence", 0.8)),
                visual_label=target,
                raw=result,
            )
        return None

    @staticmethod
    def _screenshot(context: AppContext) -> Optional[tuple]:
        """Returns (tmp_path, scale_factor) where scale_factor converts
        LLM-returned pixel coordinates (in the resized image) back to the
        original viewport/screen pixel space for page.mouse.click(x,y).
        A scale_factor of 1.0 means the image was not resized."""
        try:
            from framework.vision.screen_capture import capture_full_screen, capture_window, resize_for_llm
            from PIL import Image
            import io as _io
            # Use the Playwright page's own screenshot for browser contexts so
            # coordinates are viewport-relative (same space as page.mouse.click).
            # The previous full-screen grab returned physical monitor coordinates.
            if context.is_browser and context.browser and context.browser.page_object:
                data = context.browser.page_object.screenshot()
            elif context.window and context.window.handle:
                data = capture_window(context.window.handle)
            else:
                data = capture_full_screen(monitor=context.monitor_index or 1)

            orig_img = Image.open(_io.BytesIO(data))
            orig_w, orig_h = orig_img.size

            resized = resize_for_llm(data)
            resized_img = Image.open(_io.BytesIO(resized))
            resized_w, _ = resized_img.size
            scale = resized_w / orig_w if orig_w > 0 else 1.0

            tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
            tmp.write(resized)
            tmp.close()
            return tmp.name, scale
        except Exception as e:
            log.debug(f"Screenshot for vision layer failed: {e}")
            return None
