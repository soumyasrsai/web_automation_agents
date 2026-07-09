"""AppContext: runtime context passed to every detection layer and agent."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List
from enum import Enum


class AppType(str, Enum):
    BROWSER = "browser"
    DESKTOP = "desktop"
    SAP = "sap"
    EXCEL = "excel"
    WORD = "word"
    POWERPOINT = "powerpoint"
    EMAIL = "email"
    PDF = "pdf"
    DATABASE = "database"
    TERMINAL = "terminal"
    FTP = "ftp"
    API = "api"
    CITRIX = "citrix"
    JAVA = "java"
    FILE = "file"
    SHAREPOINT = "sharepoint"
    M365 = "m365"
    UNKNOWN = "unknown"


class ExecutionMode(str, Enum):
    ATTENDED = "attended"        # human present, bot assists
    UNATTENDED = "unattended"    # fully automated, no human
    TEST = "test"                # testing mode with extra logging


@dataclass
class WindowInfo:
    """Metadata about the currently active application window."""
    title: str = ""
    class_name: str = ""
    pid: int = 0
    handle: int = 0          # HWND on Windows
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    is_maximized: bool = False
    is_visible: bool = True


@dataclass
class BrowserContext:
    """Playwright browser context details."""
    url: str = ""
    title: str = ""
    browser_type: str = "chromium"   # chromium | firefox | webkit
    page_object: Any = None          # playwright Page — held as Any to avoid import
    context_object: Any = None       # playwright BrowserContext
    frame_selectors: List[str] = field(default_factory=list)  # active iframe chain


@dataclass
class SAPContext:
    """SAP GUI session details."""
    session_id: str = ""
    system_id: str = ""
    client: str = ""
    user: str = ""
    transaction: str = ""
    scripting_enabled: bool = True
    session_object: Any = None       # win32com SAP session
    server_url: str = ""


@dataclass
class AppContext:
    """
    Full context for a single automation action.

    Passed through every node in the LangGraph graph and to every agent.
    Detection layers inspect this to decide which strategy to use.
    """
    app_type: AppType = AppType.UNKNOWN
    execution_mode: ExecutionMode = ExecutionMode.UNATTENDED

    # Window (desktop apps)
    window: Optional[WindowInfo] = None

    # Browser
    browser: Optional[BrowserContext] = None

    # SAP
    sap: Optional[SAPContext] = None

    # Generic app handle (process, COM object, etc.)
    app_handle: Any = None
    app_name: str = ""
    app_path: str = ""

    # Task context
    task_id: str = ""
    session_id: str = ""
    worker_id: int = 0

    # Runtime hints
    is_headless: bool = False
    multi_monitor: bool = False
    monitor_index: int = 0           # which monitor to capture

    # Extra metadata passed by specific agents
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_browser(self) -> bool:
        return self.app_type == AppType.BROWSER

    @property
    def is_sap(self) -> bool:
        return self.app_type == AppType.SAP

    @property
    def is_office(self) -> bool:
        return self.app_type in (AppType.EXCEL, AppType.WORD, AppType.POWERPOINT)

    @property
    def is_desktop(self) -> bool:
        return self.app_type == AppType.DESKTOP

    @property
    def is_citrix(self) -> bool:
        return self.app_type == AppType.CITRIX

    def display_name(self) -> str:
        """Human-readable identifier for logging."""
        parts = [self.app_type.value]
        if self.app_name:
            parts.append(self.app_name)
        if self.is_browser and self.browser:
            parts.append(self.browser.url[:60])
        if self.is_sap and self.sap:
            parts.append(f"T-code:{self.sap.transaction}")
        return " | ".join(parts)
