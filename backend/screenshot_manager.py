"""
screenshot_manager.py — Structured Before/After Screenshot Capture

Organises every automation run's screenshots into a deterministic folder tree:

  output/
    <session_id>/
      page_01_Register/
        scenario_01_Valid_Form_Submission/
          step_05_click_Register_button_before.png   ← button about to be clicked
          step_05_click_Register_button_after.png    ← result after click
      linker_02_Navigate_to_Buttons/
          step_01_click_Elements_before.png
          step_01_click_Elements_after.png
          step_02_click_Buttons_before.png
          step_02_click_Buttons_after.png
      page_03_Buttons/
        scenario_01_All_Buttons/
          step_01_click_Click_Me_before.png
          step_01_click_Click_Me_after.png
          ...

Screenshot policy — only capture for actions that trigger a VISIBLE page change:
  CAPTURE  → click, navigate, select, verify
  SKIP     → fill, type, clear, wait, hover
  (filling a text field does not produce a meaningful visual diff worth storing)

Rules:
- Names are slugified so the folder tree is safe on all filesystems.
- Full-page screenshots are OFF — only the viewport is captured (faster, lighter).
- All captures are graceful no-ops: a failed screenshot never breaks the test.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional


# Base output directory — stored next to the backend package root
_BASE_OUTPUT = Path(__file__).parent / "output"

# Only these actions produce meaningful visual changes worth capturing
SCREENSHOT_ACTIONS = frozenset({"click", "navigate", "select", "verify"})


def _slug(text: str, max_len: int = 40) -> str:
    """Convert arbitrary text to a safe filename slug."""
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_")
    return s[:max_len] if s else "unnamed"


class ScreenshotManager:
    """
    Manages structured before/after screenshots for one pipeline run.

    Usage in orchestrator:
        sm = ScreenshotManager(session_id)
        sm.setup_page(1, "Register", node_type="page")
        sm.setup_scenario(1, "Valid_Form_Submission")
        # inside _run_steps_enterprise:
        sm.before(page, step_num, target)
        # ... execute step ...
        sm.after(page, step_num, target)
    """

    def __init__(self, session_id: str, base_dir: Optional[Path] = None):
        self.session_id = session_id
        self._base = (base_dir or _BASE_OUTPUT) / session_id
        self._base.mkdir(parents=True, exist_ok=True)
        self._page_dir: Optional[Path] = None
        self._scenario_dir: Optional[Path] = None
        # Write a manifest so the report can link screenshots
        self._manifest: list[dict] = []

    # ── Action filter ────────────────────────────────────────────────────────

    @staticmethod
    def should_capture(action: str) -> bool:
        """Return True only for actions that trigger a visible page change."""
        return action.lower() in SCREENSHOT_ACTIONS

    # ── Setup ────────────────────────────────────────────────────────────────

    def setup_page(self, page_idx: int, page_name: str,
                   node_type: str = "page") -> None:
        """Create (or reuse) the folder for one page or linker."""
        prefix = "page" if node_type == "page" else "linker"
        folder_name = f"{prefix}_{page_idx:02d}_{_slug(page_name)}"
        self._page_dir = self._base / folder_name
        self._page_dir.mkdir(parents=True, exist_ok=True)
        # Linkers don't have scenario sub-folders — screenshots go directly here
        self._scenario_dir = self._page_dir if node_type == "linker" else None

    def setup_scenario(self, scenario_idx: int, scenario_name: str) -> None:
        """Create the sub-folder for one scenario row inside the current page."""
        if self._page_dir is None:
            return
        folder_name = f"scenario_{scenario_idx:02d}_{_slug(scenario_name)}"
        self._scenario_dir = self._page_dir / folder_name
        self._scenario_dir.mkdir(parents=True, exist_ok=True)

    # ── Capture ──────────────────────────────────────────────────────────────

    def before(self, page, step_num: int, target: str) -> str:
        """Take a screenshot BEFORE the step action. Returns path or ''."""
        return self._capture(page, step_num, target, "before")

    def after(self, page, step_num: int, target: str) -> str:
        """Take a screenshot AFTER the step action. Returns path or ''."""
        return self._capture(page, step_num, target, "after")

    def _capture(self, page, step_num: int, target: str, timing: str) -> str:
        target_dir = self._scenario_dir or self._page_dir
        if target_dir is None:
            return ""
        fname = f"step_{step_num:02d}_{_slug(target, 30)}_{timing}.png"
        path = str(target_dir / fname)
        try:
            page.screenshot(path=path, full_page=False)
            self._manifest.append({
                "step": step_num, "target": target,
                "timing": timing, "path": path,
            })
            return path
        except Exception:
            return ""

    # ── Manifest ─────────────────────────────────────────────────────────────

    def save_manifest(self) -> str:
        """Write a JSON manifest of all captured screenshots. Returns path."""
        import json
        manifest_path = str(self._base / "screenshot_manifest.json")
        try:
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(self._manifest, f, indent=2)
        except Exception:
            pass
        return manifest_path

    @property
    def base_path(self) -> str:
        return str(self._base)
