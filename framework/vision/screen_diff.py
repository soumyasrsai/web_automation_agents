"""Screen diff: smart waiting based on visual change detection."""
from __future__ import annotations
import time
import io
from typing import Optional, Callable


def diff_ratio(before: bytes, after: bytes) -> float:
    """Returns fraction (0.0–1.0) of pixels that changed between two captures."""
    try:
        import numpy as np
        from PIL import Image

        img_a = np.array(Image.open(io.BytesIO(before)).convert("L"), dtype=np.float32)
        img_b = np.array(Image.open(io.BytesIO(after)).convert("L"), dtype=np.float32)

        if img_a.shape != img_b.shape:
            return 1.0

        diff = np.abs(img_a - img_b)
        return float((diff > 8).sum()) / float(diff.size)
    except Exception:
        return 0.0 if before == after else 1.0


def wait_for_change(
    capture_fn: Callable[[], bytes],
    timeout_s: float = 10.0,
    poll_interval_s: float = 0.3,
    change_threshold: float = 0.01,
) -> bool:
    """
    Poll the screen until it changes by at least change_threshold fraction.
    Returns True if change detected within timeout, False otherwise.
    """
    baseline = capture_fn()
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(poll_interval_s)
        current = capture_fn()
        if diff_ratio(baseline, current) >= change_threshold:
            return True
    return False


def wait_for_stable(
    capture_fn: Callable[[], bytes],
    stable_duration_s: float = 0.5,
    timeout_s: float = 15.0,
    poll_interval_s: float = 0.2,
    stability_threshold: float = 0.005,
) -> bytes:
    """
    Wait until the screen stops changing (page has loaded / spinner gone).
    Returns the stable screenshot bytes.
    """
    deadline = time.time() + timeout_s
    last = capture_fn()
    stable_since = time.time()

    while time.time() < deadline:
        time.sleep(poll_interval_s)
        current = capture_fn()
        if diff_ratio(last, current) < stability_threshold:
            if time.time() - stable_since >= stable_duration_s:
                return current
        else:
            stable_since = time.time()
        last = current

    return last  # return whatever we have on timeout


def smart_wait_after_action(
    capture_fn: Callable[[], bytes],
    max_wait_s: float = 8.0,
) -> bytes:
    """
    After triggering an action, wait for the screen to change then stabilise.
    This replaces fixed time.sleep() calls with adaptive waiting.
    """
    # Phase 1: wait for any change (indicates action was processed)
    changed = wait_for_change(capture_fn, timeout_s=min(3.0, max_wait_s), poll_interval_s=0.2)

    # Phase 2: wait for screen to stabilise
    remaining = max_wait_s - 3.0
    if remaining > 0:
        return wait_for_stable(capture_fn, stable_duration_s=0.4, timeout_s=remaining)
    return capture_fn()
