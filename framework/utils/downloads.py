"""Resolve the current OS user's Downloads folder — never hardcoded per-machine."""
from __future__ import annotations
import os
import sys
from pathlib import Path


def resolve_downloads_dir() -> str:
    """Return the OS-appropriate Downloads folder for the current user.

    Honors DOWNLOADS_DIR from .env first (lets ops override on locked-down
    enterprise images where the real Downloads folder is redirected), then
    falls back to platform conventions.
    """
    override = os.getenv("DOWNLOADS_DIR", "").strip()
    if override:
        return override

    home = Path.home()

    if sys.platform == "win32":
        # Downloads has no CSIDL constant; the documented way to find it
        # (including when redirected to OneDrive/another drive by the user
        # or by enterprise policy) is the per-user shell folders registry key.
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
            )
            path, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
            expanded = os.path.expandvars(path)
            if expanded:
                return expanded
        except Exception:
            pass
        return str(home / "Downloads")

    if sys.platform == "darwin":
        return str(home / "Downloads")

    xdg = os.getenv("XDG_DOWNLOAD_DIR", "").strip()
    if xdg:
        return xdg
    return str(home / "Downloads")
