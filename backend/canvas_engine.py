"""
canvas_engine.py — Canvas Interaction Engine

HTML5 <canvas> renders pixels only — no queryable DOM nodes inside.
Traditional locators (CSS, XPath, ARIA) never find elements painted on canvas.

Supported canvas technologies (auto-detected from class names / context type):
  2D:   Pixi.js, Konva.js, Fabric.js, Paper.js, EaselJS
        draw.io / mxGraph, Excalidraw, Tldraw, Whiteboard tools
        Chart.js, D3 (canvas renderer), Chart renders
  WebGL: Three.js, Babylon.js, Mapbox GL, deck.gl, Cesium
  Map:   Google Maps canvas tiles, OpenLayers, Leaflet GL layers

Resolution pipeline (triggered automatically when all DOM locator stages fail):
  Stage A — Discovery   : JS querySelectorAll('canvas') + bounding-box + context type
  Stage B — Screenshot  : page.screenshot(clip=canvas_rect) → PNG bytes
  Stage C — LLM Vision  : call_llm_vision_fn(prompt, base64_image) → (x%, y%)
  Stage D — Mouse Action: page.mouse.click/dblclick/move/down/up at absolute coords
  Stage E — Verify      : optional DOM-change wait or screenshot diff to confirm

Public API:
  get_canvas_elements(page)                   → list[dict]
  click_on_canvas(page, goal, llm_vision_fn)  → bool
  drag_on_canvas(page, from_goal, to_goal, …) → bool
  type_on_canvas(page, goal, text, …)         → bool
  hover_on_canvas(page, goal, …)              → bool
  double_click_on_canvas(page, goal, …)       → bool
  right_click_on_canvas(page, goal, …)        → bool
  scroll_canvas(page, direction, amount, …)   → bool
  screenshot_canvas(page, canvas_rect)        → bytes | None
  resolve_canvas_coordinates(png, goal, fn)   → (x_pct, y_pct) | None
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple


# ── Canvas Discovery JS (shadow-DOM piercing) ─────────────────────────────────
# Uses querySelectorAll('canvas') at each root level for efficiency, then
# recurses into every shadow root so canvases inside web components are found.

_CANVAS_DISCOVERY_SHADOW_JS = """() => {
    const results = [];
    let idx = 0;

    function addCanvas(cv, inShadow) {
        try {
            const rect = cv.getBoundingClientRect();
            if (rect.width < 10 || rect.height < 10) return;
            const st = window.getComputedStyle(cv);
            if (st.display === 'none' || st.visibility === 'hidden') return;

            let canvasType = 'unknown';
            try {
                if (cv.getContext('webgl2'))     canvasType = 'webgl2';
                else if (cv.getContext('webgl')) canvasType = 'webgl';
                else if (cv.getContext('2d'))    canvasType = '2d';
            } catch(e) {}

            let label = cv.getAttribute('aria-label') || cv.id || '';
            if (!label) {
                let p = cv.parentElement;
                for (let d = 0; d < 5 && p; d++, p = p.parentElement) {
                    const pid = p.id || '';
                    const pcls = (p.className || '').toString().split(' ')
                        .filter(c => c && !c.startsWith('css-') && !c.startsWith('sc-'))[0] || '';
                    if (pid || pcls) { label = pid || pcls; break; }
                }
            }

            results.push({
                index:        idx++,
                id:           cv.id || '',
                'aria-label': cv.getAttribute('aria-label') || '',
                classes:      Array.from(cv.classList).join(' '),
                label:        label || ('canvas_' + idx),
                canvas_type:  canvasType,
                width:        Math.round(rect.width),
                height:       Math.round(rect.height),
                rect_left:    Math.round(rect.left),
                rect_top:     Math.round(rect.top),
                rect_right:   Math.round(rect.right),
                rect_bottom:  Math.round(rect.bottom),
                in_shadow:    inShadow,
            });
        } catch(e) {}
    }

    function scanRoot(root, depth, inShadow) {
        if (depth > 8) return;
        // Find canvases at this DOM level (does not cross shadow boundaries)
        try { root.querySelectorAll('canvas').forEach(cv => addCanvas(cv, inShadow)); }
        catch(e) {}
        // Recurse into shadow roots of any host element at this level
        try {
            root.querySelectorAll('*').forEach(el => {
                if (el.shadowRoot) scanRoot(el.shadowRoot, depth + 1, true);
            });
        } catch(e) {}
    }

    scanRoot(document, 0, false);
    results.sort((a, b) => (b.width * b.height) - (a.width * a.height));
    return results;
}"""

# Lightweight fallback for browsers that restrict shadow-root iteration
_CANVAS_DISCOVERY_JS = """() => {
    const results = [];
    document.querySelectorAll('canvas').forEach((cv, i) => {
        try {
            const rect = cv.getBoundingClientRect();
            if (rect.width < 10 || rect.height < 10) return;
            const st = window.getComputedStyle(cv);
            if (st.display === 'none' || st.visibility === 'hidden') return;
            let canvasType = 'unknown';
            try {
                if (cv.getContext('webgl2'))     canvasType = 'webgl2';
                else if (cv.getContext('webgl')) canvasType = 'webgl';
                else if (cv.getContext('2d'))    canvasType = '2d';
            } catch(e) {}
            let label = cv.getAttribute('aria-label') || cv.id || '';
            if (!label) {
                let p = cv.parentElement;
                for (let d = 0; d < 5 && p; d++, p = p.parentElement) {
                    const pid = p.id || '';
                    const pcls = (p.className || '').toString().split(' ')
                        .filter(c => c && !c.startsWith('css-') && !c.startsWith('sc-'))[0] || '';
                    if (pid || pcls) { label = pid || pcls; break; }
                }
            }
            results.push({
                index: i, id: cv.id || '', 'aria-label': cv.getAttribute('aria-label') || '',
                classes: Array.from(cv.classList).join(' '), label: label || ('canvas_' + i),
                canvas_type: canvasType,
                width: Math.round(rect.width), height: Math.round(rect.height),
                rect_left: Math.round(rect.left), rect_top: Math.round(rect.top),
                rect_right: Math.round(rect.right), rect_bottom: Math.round(rect.bottom),
                in_shadow: false,
            });
        } catch(e) {}
    });
    results.sort((a, b) => (b.width * b.height) - (a.width * a.height));
    return results;
}"""

# JS to collect iframe positions from the main page (for coordinate offset math)
_IFRAME_POSITIONS_JS = """() => {
    return Array.from(document.querySelectorAll('iframe')).map((f, i) => {
        const r = f.getBoundingClientRect();
        return {
            index: i,
            src:   f.src   || '',
            name:  f.name  || '',
            id:    f.id    || '',
            x:     Math.round(r.left),
            y:     Math.round(r.top),
            w:     Math.round(r.width),
            h:     Math.round(r.height),
        };
    });
}"""


def get_canvas_elements(page: Any) -> List[Dict]:
    """
    Discover all visible canvas elements on the current page, including those
    inside shadow DOM trees. Falls back to flat querySelectorAll on error.
    Returns sorted by area (largest first).
    """
    try:
        return page.evaluate(_CANVAS_DISCOVERY_SHADOW_JS) or []
    except Exception:
        try:
            return page.evaluate(_CANVAS_DISCOVERY_JS) or []
        except Exception:
            return []


def get_canvas_in_frames(page: Any) -> List[Dict]:
    """
    Find canvas elements inside same-origin iframes (page-inside-page → canvas).

    This handles the scenario where the canvas lives inside an embedded page:
        main page → <iframe> → <canvas>   (or multiple iframe levels deep)

    Coordinate strategy:
        getBoundingClientRect() called from inside the iframe returns coords
        relative to the iframe's own viewport origin. We offset by the iframe's
        position on the main page so page.mouse.click() works with no extra math.

    Each returned dict has the same fields as get_canvas_elements() plus:
        _frame           — the Playwright Frame object
        _in_frame        — True
        _frame_offset_x  — pixels added to rect_left / rect_right
        _frame_offset_y  — pixels added to rect_top  / rect_bottom

    Cross-origin iframes are silently skipped (browser security blocks JS access).
    """
    # Get iframe bounding boxes from the main page DOM
    try:
        iframe_positions = page.evaluate(_IFRAME_POSITIONS_JS) or []
    except Exception:
        return []

    if not iframe_positions:
        return []

    results: List[Dict] = []

    try:
        main_origin = "/".join((page.url or "").split("/")[:3])
    except Exception:
        main_origin = ""

    for frame in page.frames[1:]:   # index 0 is always the main frame
        frame_url = getattr(frame, "url", "") or ""

        # Skip cross-origin (security)
        if frame_url and not frame_url.startswith("about:"):
            frame_origin = "/".join(frame_url.split("/")[:3])
            if main_origin and frame_origin != main_origin:
                continue

        # Match this frame to its position in the main-page DOM
        frame_name = getattr(frame, "name", "") or ""
        offset_x = offset_y = 0
        for pos in iframe_positions:
            name_hit = frame_name and pos.get("name") == frame_name
            src_hit  = frame_url and (
                frame_url == pos.get("src") or
                pos.get("src", "") in frame_url
            )
            if name_hit or src_hit:
                offset_x = pos.get("x", 0)
                offset_y = pos.get("y", 0)
                break

        # Discover canvases inside this frame (shadow-piercing)
        try:
            frame_canvases = frame.evaluate(_CANVAS_DISCOVERY_SHADOW_JS) or []
        except Exception:
            try:
                frame_canvases = frame.evaluate(_CANVAS_DISCOVERY_JS) or []
            except Exception:
                continue

        for cv in frame_canvases:
            cv = dict(cv)
            cv["rect_left"]        = cv.get("rect_left",   0) + offset_x
            cv["rect_top"]         = cv.get("rect_top",    0) + offset_y
            cv["rect_right"]       = cv.get("rect_right",  0) + offset_x
            cv["rect_bottom"]      = cv.get("rect_bottom", 0) + offset_y
            cv["_frame"]           = frame
            cv["_in_frame"]        = True
            cv["_frame_offset_x"]  = offset_x
            cv["_frame_offset_y"]  = offset_y
            results.append(cv)

    results.sort(key=lambda c: c.get("width", 0) * c.get("height", 0), reverse=True)
    return results


# ── Screenshot helpers ─────────────────────────────────────────────────────────

def screenshot_canvas(page: Any, canvas_rect: Dict) -> Optional[bytes]:
    """
    Capture a PNG screenshot cropped to exactly the canvas bounding box.
    Using clip avoids sending the full viewport to the vision LLM —
    smaller image = faster response + less cost.
    Returns raw PNG bytes, or None on failure.
    """
    try:
        clip = {
            "x":      max(0, canvas_rect.get("rect_left", 0)),
            "y":      max(0, canvas_rect.get("rect_top",  0)),
            "width":  max(1, canvas_rect.get("width",  100)),
            "height": max(1, canvas_rect.get("height", 100)),
        }
        return page.screenshot(clip=clip, type="png")
    except Exception:
        try:
            return page.screenshot(type="png")
        except Exception:
            return None


def _bytes_to_base64(png_bytes: bytes) -> str:
    return base64.b64encode(png_bytes).decode("utf-8")


# ── LLM Vision coordinate resolution ──────────────────────────────────────────

_VISION_PROMPT_TEMPLATE = (
    "You are a UI automation assistant. I need to interact with a canvas element.\n\n"
    "TASK: {goal}\n\n"
    "The image shows the canvas area. Identify WHERE to {action} to accomplish the task.\n\n"
    "Return ONLY a JSON object with x and y as percentage values (0–100) "
    "measured from the TOP-LEFT corner of the shown canvas image:\n"
    '  {{"x": 45.2, "y": 30.8}}\n\n'
    "x=0 is far-left, x=100 is far-right. y=0 is top, y=100 is bottom.\n"
    "If the target is not visible, return the closest likely position: "
    '{{"x": 50, "y": 50}}'
)


def _parse_coordinates(llm_response: str) -> Optional[Tuple[float, float]]:
    """
    Parse (x_pct, y_pct) from LLM response.
    Tries JSON first, then regex fallback.
    """
    # JSON parse
    try:
        m = re.search(r'\{[^}]+\}', llm_response)
        if m:
            data = json.loads(m.group())
            x = float(data.get("x", data.get("x_percent", data.get("col", 50))))
            y = float(data.get("y", data.get("y_percent", data.get("row", 50))))
            return (max(0.0, min(100.0, x)), max(0.0, min(100.0, y)))
    except Exception:
        pass

    # Regex fallback: grab first two floats/ints
    nums = re.findall(r'(\d+(?:\.\d+)?)', llm_response)
    if len(nums) >= 2:
        return (max(0.0, min(100.0, float(nums[0]))),
                max(0.0, min(100.0, float(nums[1]))))

    return None


def resolve_canvas_coordinates(
    png_bytes: bytes,
    goal: str,
    call_llm_vision_fn: Callable,
    action: str = "click",
) -> Optional[Tuple[float, float]]:
    """
    Ask the vision LLM to find where on the canvas the goal is located.

    Args:
        png_bytes:          PNG bytes of the cropped canvas screenshot
        goal:               Human-readable target, e.g. 'the Submit button'
        call_llm_vision_fn: Callable(prompt: str, image_base64: str) → str
        action:             'click' | 'drag from' | 'hover over' | 'type in'

    Returns:
        (x_percent, y_percent) with 0.0=top-left, 100.0=bottom-right
        Returns None if LLM cannot identify the target.
    """
    if not png_bytes or not call_llm_vision_fn:
        return None

    prompt = _VISION_PROMPT_TEMPLATE.format(goal=goal, action=action)
    try:
        b64 = _bytes_to_base64(png_bytes)
        response = call_llm_vision_fn(prompt, b64)
        return _parse_coordinates(response)
    except Exception:
        return None


# ── Coordinate math ────────────────────────────────────────────────────────────

def _pct_to_abs(canvas: Dict, x_pct: float, y_pct: float) -> Tuple[int, int]:
    """Convert (x%, y%) to absolute page pixel coordinates."""
    left   = canvas.get("rect_left", 0)
    top    = canvas.get("rect_top",  0)
    width  = canvas.get("width",  100)
    height = canvas.get("height", 100)
    return (
        int(left + (x_pct / 100.0) * width),
        int(top  + (y_pct / 100.0) * height),
    )


def _select_canvas(page: Any, canvas_index: int) -> Optional[Dict]:
    """Return the canvas at canvas_index (0 = largest), or None if none exist."""
    canvases = get_canvas_elements(page)
    if not canvases:
        return None
    return canvases[min(canvas_index, len(canvases) - 1)]


# ── Public interaction API ─────────────────────────────────────────────────────

def click_on_canvas(
    page: Any,
    goal: str,
    call_llm_vision_fn: Optional[Callable] = None,
    canvas_index: int = 0,
    fallback_to_center: bool = True,
) -> bool:
    """
    Click on a canvas element at the location described by *goal*.

    Pipeline:
      1. Discover canvas elements on the page
      2. Screenshot the target canvas (canvas_index 0 = largest / primary)
      3. Ask LLM vision for (x%, y%) coordinates
      4. Convert to absolute coordinates and call page.mouse.click()
      5. If LLM unavailable, click canvas center (fallback_to_center=True)

    Returns True if a click was performed, False otherwise.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    if call_llm_vision_fn is not None:
        png = screenshot_canvas(page, canvas)
        if png:
            coords = resolve_canvas_coordinates(png, goal, call_llm_vision_fn, action="click")
            if coords:
                x, y = _pct_to_abs(canvas, coords[0], coords[1])
                try:
                    page.mouse.click(x, y)
                    return True
                except Exception:
                    pass

    if fallback_to_center:
        x, y = _pct_to_abs(canvas, 50.0, 50.0)
        try:
            page.mouse.click(x, y)
            return True
        except Exception:
            pass

    return False


def click_on_canvas_in_frame(
    page: Any,
    canvas: Dict,
    goal: str,
    call_llm_vision_fn: Optional[Callable] = None,
    fallback_to_center: bool = True,
) -> bool:
    """
    Click inside a canvas that lives inside an iframe (page-inside-page → canvas).

    *canvas* must be a dict returned by get_canvas_in_frames() — its rect_*
    coordinates are already offset by the iframe's position on the main page,
    so page.mouse.click() works directly without any extra math.

    Pipeline:
      1. Screenshot the canvas area using main-page absolute coordinates
      2. Ask LLM vision for (x%, y%) within that cropped image
      3. Convert back to absolute page coordinates and click via page.mouse
      4. If no LLM, click the geometric centre of the canvas rect
    """
    if call_llm_vision_fn is not None:
        png = screenshot_canvas(page, canvas)
        if png:
            coords = resolve_canvas_coordinates(png, goal, call_llm_vision_fn, action="click")
            if coords:
                x, y = _pct_to_abs(canvas, coords[0], coords[1])
                try:
                    page.mouse.click(x, y)
                    return True
                except Exception:
                    pass

    if fallback_to_center:
        x, y = _pct_to_abs(canvas, 50.0, 50.0)
        try:
            page.mouse.click(x, y)
            return True
        except Exception:
            pass

    return False


def double_click_on_canvas(
    page: Any,
    goal: str,
    call_llm_vision_fn: Optional[Callable] = None,
    canvas_index: int = 0,
) -> bool:
    """
    Double-click a canvas element — used to open/edit nodes in diagram tools.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    png = screenshot_canvas(page, canvas) if call_llm_vision_fn else None
    if png:
        coords = resolve_canvas_coordinates(png, goal, call_llm_vision_fn, action="double-click")
        if coords:
            x, y = _pct_to_abs(canvas, coords[0], coords[1])
            try:
                page.mouse.dblclick(x, y)
                return True
            except Exception:
                pass

    # Fallback: center
    x, y = _pct_to_abs(canvas, 50.0, 50.0)
    try:
        page.mouse.dblclick(x, y)
        return True
    except Exception:
        return False


def right_click_on_canvas(
    page: Any,
    goal: str,
    call_llm_vision_fn: Optional[Callable] = None,
    canvas_index: int = 0,
) -> bool:
    """
    Right-click a canvas element to open a context menu.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    png = screenshot_canvas(page, canvas) if call_llm_vision_fn else None
    if png:
        coords = resolve_canvas_coordinates(png, goal, call_llm_vision_fn, action="right-click")
        if coords:
            x, y = _pct_to_abs(canvas, coords[0], coords[1])
            try:
                page.mouse.click(x, y, button="right")
                return True
            except Exception:
                pass

    x, y = _pct_to_abs(canvas, 50.0, 50.0)
    try:
        page.mouse.click(x, y, button="right")
        return True
    except Exception:
        return False


def hover_on_canvas(
    page: Any,
    goal: str,
    call_llm_vision_fn: Optional[Callable] = None,
    canvas_index: int = 0,
) -> bool:
    """
    Hover over a canvas element to trigger tooltip or hover state.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    png = screenshot_canvas(page, canvas) if call_llm_vision_fn else None
    if png:
        coords = resolve_canvas_coordinates(png, goal, call_llm_vision_fn, action="hover over")
        if coords:
            x, y = _pct_to_abs(canvas, coords[0], coords[1])
            try:
                page.mouse.move(x, y)
                return True
            except Exception:
                pass

    x, y = _pct_to_abs(canvas, 50.0, 50.0)
    try:
        page.mouse.move(x, y)
        return True
    except Exception:
        return False


def drag_on_canvas(
    page: Any,
    from_goal: str,
    to_goal: str,
    call_llm_vision_fn: Optional[Callable] = None,
    canvas_index: int = 0,
    steps: int = 12,
) -> bool:
    """
    Drag from one canvas location to another.

    Both points are resolved via separate LLM vision calls.
    Uses low-level Playwright mouse API for smooth drag:
      mouse.move → mouse.down → N×mouse.move → mouse.up

    Args:
        from_goal:  Description of drag start point, e.g. 'the red circle node'
        to_goal:    Description of drag end point,   e.g. 'the blue drop target'
        steps:      Number of intermediate mouse positions for smooth motion
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    png = screenshot_canvas(page, canvas) if call_llm_vision_fn else None
    if not png or not call_llm_vision_fn:
        return False

    from_coords = resolve_canvas_coordinates(png, from_goal, call_llm_vision_fn, action="drag from")
    if not from_coords:
        return False

    to_coords = resolve_canvas_coordinates(png, to_goal, call_llm_vision_fn, action="drag to")
    if not to_coords:
        return False

    fx, fy = _pct_to_abs(canvas, from_coords[0], from_coords[1])
    tx, ty = _pct_to_abs(canvas, to_coords[0],   to_coords[1])

    try:
        page.mouse.move(fx, fy)
        page.mouse.down()
        for step in range(1, steps + 1):
            ix = int(fx + (tx - fx) * step / steps)
            iy = int(fy + (ty - fy) * step / steps)
            page.mouse.move(ix, iy)
        page.mouse.up()
        return True
    except Exception:
        try:
            page.mouse.up()
        except Exception:
            pass
        return False


def type_on_canvas(
    page: Any,
    goal: str,
    text: str,
    call_llm_vision_fn: Optional[Callable] = None,
    canvas_index: int = 0,
    delay_ms: int = 40,
) -> bool:
    """
    Click a canvas text-input area and type text.
    Useful for canvas-based text editors, label editors, and inline text tools.

    Steps:
      1. Click the canvas at the location described by goal
      2. Type text via page.keyboard.type()
    """
    clicked = click_on_canvas(page, goal, call_llm_vision_fn, canvas_index)
    if not clicked:
        return False
    try:
        page.keyboard.type(text, delay=delay_ms)
        return True
    except Exception:
        return False


def scroll_canvas(
    page: Any,
    direction: str = "down",
    amount: int = 300,
    canvas_index: int = 0,
    position_pct: Tuple[float, float] = (50.0, 50.0),
) -> bool:
    """
    Scroll/pan inside a canvas (map zoom, chart pan, viewport scroll).

    Dispatches mouse-wheel events targeted at the canvas center by default.
    Use position_pct to target a specific canvas region.

    Args:
        direction:    'up' | 'down' | 'left' | 'right'
        amount:       Pixel delta per wheel event
        position_pct: (x%, y%) within canvas to scroll at (default center)
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    x, y = _pct_to_abs(canvas, position_pct[0], position_pct[1])
    delta_x = {"left": -amount, "right": amount}.get(direction, 0)
    delta_y = {"up": -amount, "down": amount}.get(direction, 0)

    try:
        page.mouse.move(x, y)
        page.mouse.wheel(delta_x, delta_y)
        return True
    except Exception:
        return False


def zoom_canvas(
    page: Any,
    zoom_in: bool = True,
    clicks: int = 3,
    canvas_index: int = 0,
) -> bool:
    """
    Zoom in or out on a canvas using Ctrl+scroll wheel.
    Standard behavior for map canvas and diagram tools.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    x, y = _pct_to_abs(canvas, 50.0, 50.0)
    delta = -120 if zoom_in else 120

    try:
        page.mouse.move(x, y)
        page.keyboard.down("Control")
        for _ in range(clicks):
            page.mouse.wheel(0, delta)
        page.keyboard.up("Control")
        return True
    except Exception:
        try:
            page.keyboard.up("Control")
        except Exception:
            pass
        return False


def canvas_keyboard_action(
    page: Any,
    key: str,
    canvas_index: int = 0,
) -> bool:
    """
    Send a keyboard action to the canvas (Delete, Escape, Enter, Ctrl+Z, etc.).
    Clicks canvas center first to ensure focus, then dispatches the key.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None:
        return False

    x, y = _pct_to_abs(canvas, 50.0, 50.0)
    try:
        page.mouse.click(x, y)
        page.keyboard.press(key)
        return True
    except Exception:
        return False


def wait_for_canvas_stable(
    page: Any,
    canvas_index: int = 0,
    stable_ms: int = 500,
    max_wait_ms: int = 10000,
) -> bool:
    """
    Wait until a canvas stops repainting (animation complete or data loaded).

    Uses JS requestAnimationFrame comparisons: takes two canvas data snapshots
    stable_ms apart; if they are identical, the canvas is considered stable.

    Returns True when stable, False if still changing after max_wait_ms.
    """
    _STABLE_JS = """
    async ([canvasIdx, stableMs, maxWaitMs]) => {
        const canvases = document.querySelectorAll('canvas');
        const cv = canvases[canvasIdx];
        if (!cv) return true;

        const ctx = cv.getContext('2d');
        if (!ctx) return true;  // WebGL — can't easily compare

        const getSnapshot = () => {
            try {
                const d = ctx.getImageData(0, 0, Math.min(cv.width, 200), Math.min(cv.height, 200));
                return Array.from(d.data.slice(0, 400)).join(',');
            } catch(e) { return ''; }
        };

        const start = Date.now();
        let prev = getSnapshot();
        while (Date.now() - start < maxWaitMs) {
            await new Promise(r => setTimeout(r, stableMs));
            const curr = getSnapshot();
            if (curr === prev && curr !== '') return true;
            prev = curr;
        }
        return false;
    }
    """
    try:
        return bool(page.evaluate(_STABLE_JS, [canvas_index, stable_ms, max_wait_ms]))
    except Exception:
        return True


def get_canvas_text_content(
    page: Any,
    canvas_index: int = 0,
    call_llm_vision_fn: Optional[Callable] = None,
) -> str:
    """
    Extract readable text content from a canvas via LLM vision OCR.
    Useful for asserting that chart labels, diagram text, or canvas UI text
    contains expected values.

    Returns the LLM's description/transcription of text visible in the canvas,
    or '' if unavailable.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None or not call_llm_vision_fn:
        return ""

    png = screenshot_canvas(page, canvas)
    if not png:
        return ""

    prompt = (
        "You are a UI automation assistant. Extract ALL visible text from this canvas image.\n\n"
        "Return only the extracted text, one item per line. "
        "Include labels, button text, headings, numbers, and any other readable text.\n"
        "If no text is visible, return: [no text visible]"
    )
    try:
        b64 = _bytes_to_base64(png)
        return call_llm_vision_fn(prompt, b64).strip()
    except Exception:
        return ""


def describe_canvas(
    page: Any,
    canvas_index: int = 0,
    call_llm_vision_fn: Optional[Callable] = None,
) -> str:
    """
    Ask the LLM to describe what is currently shown on the canvas.
    Used by the test framework for debugging and for generating
    meaningful assertions about canvas state.
    """
    canvas = _select_canvas(page, canvas_index)
    if canvas is None or not call_llm_vision_fn:
        return ""

    png = screenshot_canvas(page, canvas)
    if not png:
        return ""

    prompt = (
        "Describe what you see in this canvas screenshot in 2–3 sentences. "
        "Focus on: type of UI (diagram, chart, map, game, etc.), visible elements, "
        "interactive controls, and current state. Be concise."
    )
    try:
        b64 = _bytes_to_base64(png)
        return call_llm_vision_fn(prompt, b64).strip()
    except Exception:
        return ""
