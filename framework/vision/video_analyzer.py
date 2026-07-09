"""Video learning: extract automation steps from a screen recording (MP4)."""
from __future__ import annotations
import json
from pathlib import Path
from typing import List, Dict, Any, Optional

from framework.vision.screen_capture import extract_video_frames
from framework.utils.logger import get_logger

log = get_logger("agentui.video_analyzer")


def _detect_mouse_position(frame_path: str) -> Optional[Dict[str, int]]:
    """Attempt to find the mouse cursor in a frame using template matching."""
    try:
        import cv2
        import numpy as np

        frame = cv2.imread(frame_path)
        if frame is None:
            return None

        # Convert to grayscale and look for bright spot changes
        # (cursor detection is approximate; works best with highlighted cursor)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        # Look for very bright point (cursor highlight)
        _, thresh = cv2.threshold(gray, 250, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        if contours:
            largest = max(contours, key=cv2.contourArea)
            M = cv2.moments(largest)
            if M["m00"] > 0:
                cx = int(M["m10"] / M["m00"])
                cy = int(M["m01"] / M["m00"])
                return {"x": cx, "y": cy}
    except Exception:
        pass
    return None


def _read_window_title(frame_path: str) -> str:
    """OCR the title bar region of a frame to get the app/window name."""
    try:
        import pytesseract
        from PIL import Image

        img = Image.open(frame_path)
        # Title bar is usually in the top 30 pixels
        title_region = img.crop((0, 0, img.width, 30))
        text = pytesseract.image_to_string(title_region, config="--psm 7").strip()
        return text
    except Exception:
        return ""


def analyze_video(
    video_path: str,
    interval_ms: int = 500,
    output_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """
    Analyse a screen recording and generate a raw step sequence.

    Returns a list of raw step observations:
    [{frame_path, frame_index, mouse_pos, window_title, description}]
    """
    output_dir = output_dir or (Path(video_path).parent / "frames")
    frames = extract_video_frames(video_path, interval_ms=interval_ms, output_dir=output_dir)
    log.info(f"Extracted {len(frames)} frames from {video_path}")

    observations: List[Dict[str, Any]] = []
    prev_mouse = None

    for i, frame_path in enumerate(frames):
        mouse = _detect_mouse_position(frame_path)
        title = _read_window_title(frame_path)

        moved = False
        if mouse and prev_mouse:
            dx = abs(mouse["x"] - prev_mouse["x"])
            dy = abs(mouse["y"] - prev_mouse["y"])
            moved = dx > 5 or dy > 5

        observations.append({
            "frame_index": i,
            "frame_path": frame_path,
            "mouse_pos": mouse,
            "mouse_moved": moved,
            "window_title": title,
            "timestamp_ms": i * interval_ms,
        })
        prev_mouse = mouse

    return observations


def refine_steps_with_llm(observations: List[Dict[str, Any]], goal: str = "") -> List[Dict[str, Any]]:
    """
    Send frame observations to the LLM to produce a clean step sequence.
    Processes in batches of 5 frames to stay within token limits.
    """
    from framework.utils.llm import call_llm

    system = (
        "You are an automation engineer analysing screen recording observations. "
        "Your job is to convert raw frame observations into a clean list of automation steps. "
        "Each step should be an object: {index, action, target, value, app, description}. "
        "Only include steps where something meaningful happened (click, type, navigate). "
        "Respond with a JSON array of steps."
    )

    all_steps: List[Dict[str, Any]] = []
    batch_size = 5

    for batch_start in range(0, len(observations), batch_size):
        batch = observations[batch_start: batch_start + batch_size]
        image_paths = [o["frame_path"] for o in batch if Path(o["frame_path"]).exists()]

        batch_desc = []
        for o in batch:
            desc = f"Frame {o['frame_index']}: window='{o['window_title']}'"
            if o.get("mouse_moved") and o.get("mouse_pos"):
                desc += f", cursor at ({o['mouse_pos']['x']},{o['mouse_pos']['y']})"
            batch_desc.append(desc)

        user = (
            f"Goal: {goal}\n"
            f"Frame batch {batch_start}–{batch_start + len(batch) - 1}:\n"
            + "\n".join(batch_desc)
            + "\n\nExtract automation steps from this batch."
        )

        try:
            raw = call_llm(
                system=system,
                user=user,
                image_paths=image_paths[:3],  # limit images per call to 3
                json_response=True,
                max_tokens=1024,
                temperature=0.0,
            )
            steps = json.loads(raw)
            if isinstance(steps, list):
                all_steps.extend(steps)
        except Exception as e:
            log.warning(f"Frame batch {batch_start} LLM analysis failed: {e}")

    # Re-index steps
    for i, step in enumerate(all_steps):
        step["index"] = i

    return all_steps


def video_to_task_config(video_path: str, goal: str = "", interval_ms: int = 500) -> Dict[str, Any]:
    """
    Full pipeline: video → observations → LLM refine → task config JSON.
    Returns a task config dict ready to feed into the framework.
    """
    observations = analyze_video(video_path, interval_ms=interval_ms)
    steps = refine_steps_with_llm(observations, goal=goal)

    config = {
        "task_name": Path(video_path).stem,
        "goal": goal or f"Automate process from recording: {Path(video_path).name}",
        "source": "video_learning",
        "source_video": str(video_path),
        "steps": steps,
        "requires_human_review": True,
    }
    return config
