"""Screenshot store: organise, retain, and serve screenshots per task."""
from __future__ import annotations
import hashlib
import time
from pathlib import Path
from typing import Optional, List
from datetime import datetime, timedelta


class ScreenshotStore:
    """
    Manages screenshots produced during automation runs.

    Storage layout:
        {base_dir}/{task_id}/{step_index:04d}_{label}_{timestamp}.png
    """

    def __init__(self, base_dir: Optional[Path] = None, retention_days: int = 30):
        self.base_dir = base_dir or Path("screenshots")
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.retention_days = retention_days

    def task_dir(self, task_id: str) -> Path:
        d = self.base_dir / task_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save(
        self,
        image_data: bytes,
        task_id: str,
        step_index: int = 0,
        label: str = "screen",
    ) -> str:
        """Save raw PNG bytes and return the absolute path string."""
        ts = datetime.utcnow().strftime("%H%M%S%f")
        filename = f"{step_index:04d}_{label}_{ts}.png"
        path = self.task_dir(task_id) / filename
        path.write_bytes(image_data)
        return str(path)

    def save_file(self, src_path: str, task_id: str, step_index: int = 0, label: str = "screen") -> str:
        """Copy an existing screenshot file into the task directory."""
        data = Path(src_path).read_bytes()
        return self.save(data, task_id, step_index, label)

    def list_task_screenshots(self, task_id: str) -> List[str]:
        d = self.task_dir(task_id)
        return sorted(str(p) for p in d.glob("*.png"))

    def purge_old(self) -> int:
        """Delete screenshots older than retention_days. Returns count deleted."""
        cutoff = time.time() - self.retention_days * 86400
        deleted = 0
        for png in self.base_dir.rglob("*.png"):
            if png.stat().st_mtime < cutoff:
                png.unlink(missing_ok=True)
                deleted += 1
        return deleted

    @staticmethod
    def hash_image(image_data: bytes) -> str:
        return hashlib.md5(image_data).hexdigest()

    def latest(self, task_id: str) -> Optional[str]:
        shots = self.list_task_screenshots(task_id)
        return shots[-1] if shots else None
