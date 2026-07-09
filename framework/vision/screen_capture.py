"""Screen capture utilities: full desktop, window-specific, and video frame extraction."""
from __future__ import annotations
import io
import time
import hashlib
from pathlib import Path
from typing import Optional, Tuple, List
import base64


def _pil_to_bytes(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _pil_to_base64(img) -> str:
    return base64.b64encode(_pil_to_bytes(img)).decode()


def capture_full_screen(monitor: int = 1) -> bytes:
    """
    Capture the full desktop (or a specific monitor) as PNG bytes.
    Uses mss for speed, falls back to pyautogui.
    """
    try:
        import mss
        with mss.mss() as sct:
            monitors = sct.monitors  # [0] = all, [1] = primary, ...
            idx = min(monitor, len(monitors) - 1)
            raw = sct.grab(monitors[idx])
            from PIL import Image
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            return _pil_to_bytes(img)
    except ImportError:
        import pyautogui
        img = pyautogui.screenshot()
        return _pil_to_bytes(img)


def capture_window(hwnd: int) -> bytes:
    """
    Capture a specific Windows window by HWND.
    Falls back to full-screen crop if win32 APIs are unavailable.
    """
    try:
        import win32gui
        import win32ui
        import win32con
        from ctypes import windll
        from PIL import Image

        rect = win32gui.GetWindowRect(hwnd)
        x, y, x2, y2 = rect
        w, h = x2 - x, y2 - y
        if w <= 0 or h <= 0:
            raise ValueError("Window has zero size")

        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(bmp)
        windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 3)

        bmp_info = bmp.GetInfo()
        bmp_data = bmp.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (bmp_info["bmWidth"], bmp_info["bmHeight"]), bmp_data, "raw", "BGRX", 0, 1)

        # Cleanup
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)
        win32gui.DeleteObject(bmp.GetHandle())
        return _pil_to_bytes(img)

    except Exception:
        # Fallback: take full screen and crop to window
        from PIL import Image
        full = Image.open(io.BytesIO(capture_full_screen()))
        rect = _get_window_rect(hwnd)
        if rect:
            cropped = full.crop(rect)
            return _pil_to_bytes(cropped)
        return _pil_to_bytes(full)


def _get_window_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    try:
        import win32gui
        x1, y1, x2, y2 = win32gui.GetWindowRect(hwnd)
        return (x1, y1, x2, y2)
    except Exception:
        return None


def capture_region(x: int, y: int, w: int, h: int) -> bytes:
    """Capture a specific rectangular region of the screen."""
    try:
        import mss
        with mss.mss() as sct:
            region = {"top": y, "left": x, "width": w, "height": h}
            raw = sct.grab(region)
            from PIL import Image
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            return _pil_to_bytes(img)
    except ImportError:
        from PIL import ImageGrab
        img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
        return _pil_to_bytes(img)


def screenshot_hash(image_bytes: bytes) -> str:
    return hashlib.md5(image_bytes).hexdigest()


def resize_for_llm(image_bytes: bytes, max_side: int = 1280) -> bytes:
    """Resize screenshot to stay within LLM token budget."""
    from PIL import Image
    img = Image.open(io.BytesIO(image_bytes))
    w, h = img.size
    if max(w, h) <= max_side:
        return image_bytes
    scale = max_side / max(w, h)
    new_w, new_h = int(w * scale), int(h * scale)
    img = img.resize((new_w, new_h), Image.LANCZOS)
    return _pil_to_bytes(img)


def bytes_to_base64(image_bytes: bytes) -> str:
    return base64.b64encode(image_bytes).decode()


# ── Video frame extraction ─────────────────────────────────────────────────────

def extract_video_frames(
    video_path: str,
    interval_ms: int = 500,
    output_dir: Optional[Path] = None,
) -> List[str]:
    """
    Extract frames from a screen recording at regular intervals.
    Returns a list of saved PNG file paths.
    """
    try:
        import cv2
    except ImportError:
        raise ImportError("Install opencv-python: pip install opencv-python")

    output_dir = output_dir or Path("video_frames")
    output_dir.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_step = max(1, int(fps * interval_ms / 1000))
    frames: List[str] = []

    frame_idx = 0
    while cap.isOpened():
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % frame_step == 0:
            path = str(output_dir / f"frame_{frame_idx:06d}.png")
            cv2.imwrite(path, frame)
            frames.append(path)
        frame_idx += 1

    cap.release()
    return frames


def detect_screen_change(before: bytes, after: bytes, threshold: float = 0.02) -> bool:
    """
    Returns True if the screen changed significantly between two captures.
    Uses pixel-level L2 difference ratio.
    """
    try:
        import numpy as np
        from PIL import Image

        img_a = np.array(Image.open(io.BytesIO(before)).convert("L"), dtype=np.float32)
        img_b = np.array(Image.open(io.BytesIO(after)).convert("L"), dtype=np.float32)

        if img_a.shape != img_b.shape:
            return True

        diff = np.abs(img_a - img_b)
        change_ratio = (diff > 10).sum() / diff.size
        return change_ratio >= threshold

    except Exception:
        return before != after  # fallback: byte-level compare
