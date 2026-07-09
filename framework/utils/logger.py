"""Structured logging with session/task context binding."""
from __future__ import annotations
import logging
import sys
import json
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Optional
from datetime import datetime, timezone

# Marker written at the start of every run so _trim_debug_log() can find
# run boundaries and keep only the last N.
RUN_BANNER_MARKER = "══════════════════ RUN STARTED"


class JSONFormatter(logging.Formatter):
    """Emit log records as single-line JSON — machine-parseable for ELK/Splunk."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # Attach any extra fields the caller passed via the `extra` kwarg
        for key, val in record.__dict__.items():
            if key not in (
                "name", "msg", "args", "levelname", "levelno", "pathname",
                "filename", "module", "exc_info", "exc_text", "stack_info",
                "lineno", "funcName", "created", "msecs", "relativeCreated",
                "thread", "threadName", "processName", "process", "message",
            ):
                payload[key] = val

        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def _trim_debug_log(log_path: str, keep_runs: int = 3) -> None:
    """On startup, trim debug.log so it holds at most `keep_runs` run sections.

    Finds all RUN_BANNER_MARKER positions in the file and, if there are more
    than `keep_runs`, discards everything before the (keep_runs)th-to-last
    marker so the file always shows exactly the last N runs end-to-end.
    """
    try:
        p = Path(log_path)
        if not p.exists() or p.stat().st_size == 0:
            return
        text = p.read_text(encoding="utf-8", errors="replace")
        positions = []
        start = 0
        while True:
            pos = text.find(RUN_BANNER_MARKER, start)
            if pos == -1:
                break
            positions.append(pos)
            start = pos + 1
        if len(positions) > keep_runs:
            p.write_text(text[positions[-keep_runs]:], encoding="utf-8")
    except Exception:
        pass


def configure_logging(
    level: str = "INFO",
    json_output: bool = False,
    log_file: str = "",
) -> None:
    """Configure root logger once at startup.

    When `log_file` is provided, a RotatingFileHandler is added alongside the
    console handler so every terminal line is also written to that file.
    On startup, the file is trimmed to the last 3 run sections so it stays
    useful as a lightweight debugging artifact without growing unbounded.
    """
    _fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(JSONFormatter() if json_output else _fmt)

    root = logging.getLogger()
    root.setLevel(getattr(logging, level, logging.INFO))
    root.handlers.clear()
    root.addHandler(console)

    if log_file:
        try:
            _trim_debug_log(log_file, keep_runs=3)
            fh = RotatingFileHandler(
                log_file,
                maxBytes=10 * 1024 * 1024,  # 10 MB hard cap per file
                backupCount=0,              # single file; trimming handles rotation
                encoding="utf-8",
            )
            fh.setFormatter(_fmt)
            root.addHandler(fh)
        except Exception as exc:
            root.warning(f"debug.log file handler failed: {exc}")


class AgentLogger:
    """
    Thin wrapper around stdlib logging that binds session/task/worker context
    to every log call without the caller having to repeat it.
    """

    def __init__(
        self,
        name: str,
        session_id: str = "",
        task_id: str = "",
        worker_id: int = 0,
    ):
        self._log = logging.getLogger(name)
        self._ctx: Dict[str, Any] = {}
        if session_id:
            self._ctx["session_id"] = session_id
        if task_id:
            self._ctx["task_id"] = task_id
        if worker_id:
            self._ctx["worker_id"] = worker_id

    def bind(self, **kwargs: Any) -> "AgentLogger":
        """Return a new logger with additional bound context."""
        new = AgentLogger.__new__(AgentLogger)
        new._log = self._log
        new._ctx = {**self._ctx, **kwargs}
        return new

    # Python LogRecord built-in attributes that must not be overwritten via extra=
    _RESERVED = frozenset({
        "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
        "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
        "created", "msecs", "relativeCreated", "thread", "threadName",
        "processName", "process", "message", "taskName",
    })

    def _emit(self, level: int, msg: str, **kwargs: Any) -> None:
        # Prefix any key that would collide with a LogRecord built-in so the
        # record is always created successfully (Python raises KeyError otherwise).
        safe: Dict[str, Any] = {}
        for k, v in {**self._ctx, **kwargs}.items():
            safe[f"kw_{k}" if k in self._RESERVED else k] = v
        self._log.log(level, msg, extra=safe)

    def debug(self, msg: str, **kw: Any) -> None:
        self._emit(logging.DEBUG, msg, **kw)

    def info(self, msg: str, **kw: Any) -> None:
        self._emit(logging.INFO, msg, **kw)

    def warning(self, msg: str, **kw: Any) -> None:
        self._emit(logging.WARNING, msg, **kw)

    def error(self, msg: str, **kw: Any) -> None:
        self._emit(logging.ERROR, msg, **kw)

    def critical(self, msg: str, **kw: Any) -> None:
        self._emit(logging.CRITICAL, msg, **kw)

    def step_start(self, step_index: int, action: str, target: str) -> None:
        self.info(f"STEP {step_index}: {action} → {target}", step=step_index, action=action, target=target)

    def step_done(self, step_index: int, duration_ms: int, layer: str) -> None:
        self.info(f"STEP {step_index} OK ({layer}) {duration_ms}ms", step=step_index, layer=layer, duration_ms=duration_ms)

    def heal(self, stage: int, strategy: str) -> None:
        self.warning(f"HEAL stage {stage}: {strategy}", heal_stage=stage, strategy=strategy)

    def hitl(self, reason: str) -> None:
        self.warning(f"HITL required: {reason}", hitl=True, reason=reason)


def get_logger(
    name: str,
    session_id: str = "",
    task_id: str = "",
    worker_id: int = 0,
) -> AgentLogger:
    return AgentLogger(name, session_id=session_id, task_id=task_id, worker_id=worker_id)
