"""
core/logger.py — Unified Logging: Terminal (ANSI) + SSE Event Bus + SQLite + File
Every agent thought, LLM call, error, retry, and healing step flows through here.
"""
from __future__ import annotations
import json
import os
import time
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional

import database as db

# ── File Log Rotation ─────────────────────────────────────────────────────────
# Writes a plain-text log per session to backend/logs/.
# Keeps the last 50 run log files; oldest are deleted automatically.

_LOGS_DIR = Path(__file__).parent / "logs"
_MAX_LOG_FILES = 50         # keep last N run logs
_file_handles: dict[str, object] = {}   # session_id → file handle
_file_lock = threading.Lock()


def _get_log_file(session_id: str):
    """Return (or open) the plain-text log file handle for this session."""
    with _file_lock:
        if session_id not in _file_handles:
            _LOGS_DIR.mkdir(parents=True, exist_ok=True)
            _rotate_logs()
            log_path = _LOGS_DIR / f"run_{session_id}.log"
            # 'w' = fresh file each time this session starts (no stale appended data)
            fh = open(log_path, "w", encoding="utf-8")
            _file_handles[session_id] = fh
            print(f"\033[2m[logger] Run log → {log_path}\033[0m", flush=True)
        return _file_handles[session_id]


def _rotate_logs():
    """Delete oldest log files if more than _MAX_LOG_FILES exist."""
    try:
        logs = sorted(_LOGS_DIR.glob("run_*.log"), key=lambda p: p.stat().st_mtime)
        while len(logs) >= _MAX_LOG_FILES:
            logs.pop(0).unlink(missing_ok=True)
    except Exception:
        pass


def log_session_header(session_id: str, config: dict) -> None:
    """
    Write a full session banner as the very first entries in the run log.
    Must be called immediately when the session is created — before any
    background thread starts — so the log file contains the complete run
    from session birth onwards.
    """
    now_str  = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    mode     = (config.get("execution_mode") or "unknown").upper()
    url      = config.get("start_url", "—")
    pages    = config.get("pages", [])
    headless = config.get("headless", True)
    flow_id  = config.get("flow_id") or "—"
    record   = config.get("record_video", False)
    e2e      = (not config.get("auto_scenarios", True)
                and config.get("skip_security", False))
    divider  = "═" * 68

    header_lines = [
        divider,
        f"  SESSION  : {session_id}",
        f"  STARTED  : {now_str}",
        f"  MODE     : {mode}",
        f"  URL      : {url}",
        f"  FLOW     : {flow_id}",
        f"  PAGES    : {len(pages)}",
        f"  HEADLESS : {headless}",
        f"  VIDEO    : {record}",
        f"  E2E-ONLY : {e2e}",
    ]
    if pages:
        header_lines.append(
            "  ─── Page Plan ───────────────────────────────────────────────"
        )
        for idx, pg in enumerate(pages, 1):
            name     = pg.get("name", "?")
            url_pat  = pg.get("url_pattern") or pg.get("url", "")
            steps_n  = len(pg.get("steps", []))
            scen_n   = len(pg.get("scenarios", []))
            header_lines.append(
                f"    {idx:2d}. {name:<30} "
                f"url={url_pat or '(inherit)'}  "
                f"steps={steps_n}  scenarios={scen_n}"
            )
    header_lines.append(divider)

    for line in header_lines:
        terminal_log(session_id, "system", line, level="INFO")


def _write_file_log(session_id: str, agent: str, msg: str,
                    level: str, page: Optional[str]):
    """Write a plain-text (no ANSI) line to the session's log file."""
    try:
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        page_tag = f"[{page}] " if page else ""
        line = f"{now} {level:<7} [{agent}] {page_tag}{msg}\n"
        fh = _get_log_file(session_id)
        with _file_lock:
            fh.write(line)
            fh.flush()
    except Exception:
        pass

# ── ANSI Color Palette ────────────────────────────────────────────────────────

_C = {
    "RESET":    "\033[0m",
    "BOLD":     "\033[1m",
    "DIM":      "\033[2m",
    "RED":      "\033[91m",
    "GREEN":    "\033[92m",
    "YELLOW":   "\033[93m",
    "BLUE":     "\033[94m",
    "MAGENTA":  "\033[95m",
    "CYAN":     "\033[96m",
    "WHITE":    "\033[97m",
    "BG_RED":   "\033[41m",
    "BG_GREEN": "\033[42m",
    "BG_BLUE":  "\033[44m",
    "ORANGE":   "\033[38;5;208m",
    "PURPLE":   "\033[38;5;141m",
}

_AGENT_COLOR = {
    "GrandPlanner":      "MAGENTA",
    "PagePlanner":       "BLUE",
    "DOMAnalyst":        "CYAN",
    "LocatorOptimizer":  "CYAN",
    "TestDataAgent":     "GREEN",
    "CodeAgent":         "YELLOW",
    "TestRunner":        "WHITE",
    "DebugAgent":        "RED",
    "CriticAgent":       "RED",
    "PatchAgent":        "ORANGE",
    "ReportAgent":       "PURPLE",
    "LangGraph":         "MAGENTA",
    "system":            "DIM",
    "LLM":               "MAGENTA",
}

_LEVEL_SYM = {
    "INFO":    "ℹ",
    "DEBUG":   "·",
    "SUCCESS": "✓",
    "WARN":    "⚠",
    "ERROR":   "✗",
    "AGENT":   "►",
    "THINK":   "🧠",
    "CODE":    "⚙",
    "RUN":     "▶",
    "HEAL":    "🔧",
    "TREE":    "🌳",
    "GRAPH":   "◈",
    "ROUTE":   "⇢",
    "RETRY":   "↺",
    "STATE":   "◉",
}

_LEVEL_COLOR = {
    "ERROR":   "RED",
    "WARN":    "YELLOW",
    "SUCCESS": "GREEN",
    "THINK":   "MAGENTA",
    "CODE":    "CYAN",
    "HEAL":    "YELLOW",
    "TREE":    "GREEN",
    "GRAPH":   "CYAN",
    "AGENT":   "BLUE",
    "RUN":     "WHITE",
    "ROUTE":   "BLUE",
    "RETRY":   "ORANGE",
    "STATE":   "PURPLE",
    "DEBUG":   "DIM",
}

_print_lock = threading.Lock()


def terminal_log(
    session_id: str,
    agent: str,
    msg: str,
    level: str = "INFO",
    page: str = None,
    indent: int = 0,
):
    """Rich colored terminal output — always printed synchronously."""
    now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    agent_key = agent.split(":")[0]
    agent_col = _C.get(_C.get(_AGENT_COLOR.get(agent_key, "WHITE"), "WHITE"), "")
    agent_col = _C.get(_AGENT_COLOR.get(agent_key, "WHITE"), "")
    level_col = _C.get(_LEVEL_COLOR.get(level, ""), "")
    level_sym = _LEVEL_SYM.get(level, "·")
    pad = "  " * indent
    page_tag = f"{_C['DIM']}[{page}]{_C['RESET']} " if page else ""

    line = (
        f"{_C['DIM']}{now}{_C['RESET']} "
        f"{level_col}{level_sym}{_C['RESET']} "
        f"{agent_col}{_C['BOLD']}[{agent}]{_C['RESET']} "
        f"{page_tag}"
        f"{pad}{msg}"
    )
    with _print_lock:
        print(line, flush=True)
    _write_file_log(session_id, agent, pad + msg, level, page)


# ── SSE Event Bus ─────────────────────────────────────────────────────────────

_listeners: dict[str, list] = {}
_listeners_lock = threading.Lock()


def subscribe(session_id: str) -> list:
    q: list = []
    with _listeners_lock:
        _listeners.setdefault(session_id, []).append(q)
    return q


def unsubscribe(session_id: str, q: list):
    with _listeners_lock:
        lst = _listeners.get(session_id, [])
        if q in lst:
            lst.remove(q)


def emit(
    session_id: str,
    event: str,
    data: dict,
    log_level: str = None,
):
    """
    Single emission point for all agent events.
    1. Determines log level from event type
    2. Prints to terminal with ANSI colors
    3. Persists to SQLite agent_log
    4. Broadcasts to all SSE subscribers

    Extra debug fields (error_type, critic_analysis, llm_prompt_preview, etc.)
    are printed to terminal as indented sub-lines AND sent via SSE.
    """
    payload = {"event": event, "data": data, "ts": time.time()}
    agent = data.get("agent", "system")
    page = data.get("page")
    msg = data.get("msg", "")

    # Auto-determine level from event name
    level = log_level or _event_level(event, data)

    # ── Terminal: main line ───────────────────────────────────────────────────
    terminal_log(session_id, agent, msg, level=level, page=page)

    # ── Terminal: rich detail sub-lines ──────────────────────────────────────
    _detail_fields = [
        ("error_type",           "ERROR",   "error type"),
        ("error_detail",         "ERROR",   "detail"),
        ("llm_prompt_preview",   "THINK",   "prompt preview"),
        ("llm_response_preview", "CODE",    "response preview"),
        ("critic_analysis",      "HEAL",    "critic says"),
        ("fix_strategy",         "HEAL",    "fix strategy"),
        ("test_output",          "RUN",     "test output"),
        ("error_summary",        "ERROR",   "errors"),
        ("graph_description",    "GRAPH",   "graph"),
        ("execution_order",      "GRAPH",   "exec order"),
        ("pom_changed",          "CODE",    "pom changed"),
        ("test_changed",         "CODE",    "test changed"),
        ("locator_count",        "DEBUG",   "locators"),
        ("scenario_count",       "DEBUG",   "scenarios"),
        ("passed",               "SUCCESS", "passed"),
        ("failed",               "ERROR",   "failed"),
        ("skipped",              "DEBUG",   "skipped"),
        ("attempt",              "DEBUG",   "attempt"),
        ("no_progress_counter",  "DEBUG",   "no_progress"),
        ("next_node",            "ROUTE",   "→ route"),
        ("state_update",         "STATE",   "state update"),
        ("retry_reason",         "RETRY",   "retry reason"),
    ]
    for field, flevel, label in _detail_fields:
        val = data.get(field)
        if val is not None and val != "" and val != []:
            val_str = json.dumps(val) if isinstance(val, (dict, list)) else str(val)
            if len(val_str) > 400:
                val_str = val_str[:400] + "…"
            terminal_log(session_id, agent, f"  ╎ {label}: {val_str}",
                         level=flevel, page=page, indent=1)

    # ── SQLite persistence ────────────────────────────────────────────────────
    db.log(session_id, agent, msg, page, level)

    # Also log error_detail separately for UI querying
    if "error_detail" in data:
        db.log(session_id, agent, f"[error_detail] {data['error_detail'][:400]}", page, "ERROR")

    # ── SSE broadcast ─────────────────────────────────────────────────────────
    with _listeners_lock:
        for q in _listeners.get(session_id, []):
            q.append(payload)


def _event_level(event: str, data: dict) -> str:
    """Map event names to terminal log levels."""
    mapping = {
        "page_validated":    "SUCCESS",
        "pipeline_complete": "SUCCESS",
        "progress":          "SUCCESS",
        "error":             "ERROR",
        "page_failed":       "ERROR",
        "healing_start":     "HEAL",
        "patch_applied":     "HEAL",
        "debug_injected":    "HEAL",
        "agent_start":       "AGENT",
        "llm_thinking":      "THINK",
        "llm_response":      "CODE",
        "code_generated":    "CODE",
        "tests_ran":         "RUN",
        "graph_built":       "GRAPH",
        "tree_built":        "TREE",
        "route":             "ROUTE",
        "state_transition":  "STATE",
        "retry":             "RETRY",
        "no_progress":       "WARN",
        "warn":              "WARN",
        "dom_scanning":      "DEBUG",
        "locators_scored":   "DEBUG",
        "data_parsed":       "DEBUG",
        "code_phase":        "CODE",
        "skip":              "DEBUG",
        "debug_phase":       "HEAL",
        "debug_rerun":       "RUN",
        "healing_attempt_start": "HEAL",
        "healing_attempt_end":   "HEAL",
        "resume_info":       "INFO",
    }
    if event in mapping:
        return mapping[event]
    if data.get("level"):
        return data["level"]
    return "INFO"


def print_divider(session_id: str, label: str = "", char: str = "═", width: int = 64):
    if label:
        side = (width - len(label) - 2) // 2
        line = char * side + f" {label} " + char * side
    else:
        line = char * width
    terminal_log(session_id, "system", line, level="INFO")


def print_tree(session_id: str, root, prefix: str = "", is_last: bool = True):
    """Recursively print agent tree to terminal with box-drawing chars."""
    connector = "└── " if is_last else "├── "
    status_sym = {"idle": "○", "running": "►", "done": "✓", "failed": "✗", "skipped": "↩"}.get(
        root.status, "○"
    )
    agent_col = _C.get(_AGENT_COLOR.get(root.agent_name.split(":")[0], "WHITE"), "")
    terminal_log(
        session_id, "GrandPlanner",
        f"{prefix}{connector}{agent_col}{root.agent_name}{_C['RESET']} {status_sym}",
        level="TREE",
    )
    child_prefix = prefix + ("    " if is_last else "│   ")
    for i, child in enumerate(root.children):
        print_tree(session_id, child, child_prefix, i == len(root.children) - 1)
