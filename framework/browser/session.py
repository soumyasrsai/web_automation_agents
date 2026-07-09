"""
BrowserSession — per-task Playwright lifecycle for the goal-based execution
path (api/main.py task_runner → arun_task), mirroring the pattern
WorkflowExecutor already uses for the JSON-workflow path
(framework/workflow/executor.py: _ensure_browser/_close_browser).

Without this, a goal-based task whose app_type resolves to "browser" reaches
executor_node with no `_playwright_page` in config — every browser_agent
dispatch fails immediately because there is no live page to act on.

One BrowserSession is created per task (not a process-wide singleton): the
worker pool runs multiple tasks concurrently, and Playwright's sync API is
pinned to whichever single OS thread launched it, so each task needs its own
dedicated single-worker thread + browser instance to avoid cross-task thread
contention.
"""
from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Dict, Optional


class BrowserSession:
    def __init__(self, name_hint: str = "task", run_dir: Optional[str] = None) -> None:
        self.config: Dict[str, Any] = {}
        self._agent = None  # BrowserAgent
        self._executor: Optional[ThreadPoolExecutor] = None
        self._name_hint = name_hint
        self._run_dir = run_dir

    async def ensure(self) -> Dict[str, Any]:
        """Launch the browser (once) on its pinned worker thread and return
        the config dict to merge into the task's AgentState config."""
        if self._agent is not None:
            return self.config
        from framework.agents.browser_agent import BrowserAgent
        headless = os.getenv("BROWSER_HEADLESS", "false").strip().lower() in ("1", "true", "yes")
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"browser-{self._name_hint}")
        loop = asyncio.get_running_loop()
        self._agent = await loop.run_in_executor(
            self._executor,
            partial(BrowserAgent.launch, headless=headless, record_video_dir=self._run_dir),
        )
        self.config["_playwright_page"] = self._agent.page
        return self.config

    @property
    def executor(self) -> Optional[ThreadPoolExecutor]:
        """The pinned single-worker thread the browser was launched on — any
        sync Playwright call for this task (including the graph's run_task())
        must execute here, never on an arbitrary asyncio executor thread."""
        return self._executor

    def close(self) -> None:
        if self._agent is not None and self._executor is not None:
            try:
                self._executor.submit(self._agent.close).result(timeout=10)
            except Exception:
                pass
            self._agent = None
        if self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None
