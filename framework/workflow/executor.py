"""
WorkflowExecutor — page-level NL goal executor.

Each page in a workflow becomes one autonomous agent run:
  - If the page has an explicit 'goal' field → use it directly
  - Otherwise → synthesize a comprehensive NL goal from the page's steps
  - One arun_task() call per page → full LangGraph orchestration per page
  - invoke_workflow steps create recursive child-page calls (parent → child → grandchild)
  - Variables flow in/out via invoke_workflow in_args/out_args

Scale: handles 100+ apps, 1000+ pages, 2000+ nested child pages via recursion + semaphore.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Callable, Dict, List, Optional

from framework.workflow.variable_store import VariableStore
from framework.utils.logger import get_logger

log = get_logger("agentui.workflow_executor")

# Limit concurrent parallel page executions (independent branches only)
_MAX_CONCURRENT_PAGES = 4

# Workflow step type → (plan action, target field, value field)
# app field defaults to "browser" unless overridden by the step's own app_type config key.
_WORKFLOW_TYPE_MAP: Dict[str, tuple] = {
    # ── Browser: navigation & interaction ─────────────────────────────────────
    "navigate":           ("navigate",         "url",           ""),
    "click":              ("click",            "selector",      ""),
    "type_text":          ("type",             "selector",      "text"),
    "fill":               ("fill",             "selector",      "value"),
    "select_option":      ("select",           "selector",      "value"),
    "scroll":             ("scroll",           "container",     "direction"),
    "wait_element":       ("wait",             "selector",      "state"),
    "screenshot":         ("screenshot",       "path",          ""),
    "hover":              ("hover",            "selector",      ""),
    "close_overlay":      ("click",            "selector",      ""),
    "wait_overlay":       ("wait",             "selector",      ""),
    "press_key":          ("press_key",        "key",           "selector"),
    "upload_file":        ("upload",           "selector",      "file_path"),
    "click_nth_row":      ("click_nth_row",    "table_selector","row_index"),
    "get_current_url":    ("get_url",          "",              "variable"),
    "wait_for_download":  ("wait_download",    "trigger_selector","variable"),
    "open_new_tab":       ("switch_to_new_tab","url",           ""),
    "close_tab":          ("close_extra_tabs", "",              ""),
    # ── Browser: data extraction ───────────────────────────────────────────────
    "get_text":           ("extract",          "selector",      "variable"),
    "get_table":          ("extract_table",    "selector",      "variable"),
    "get_attribute":      ("extract",          "selector",      "variable"),
    "count_elements":     ("count_elements",   "selector",      "variable"),
    "extract_with_llm":   ("extract_llm",      "selector",      "variable"),
    # ── Browser: JavaScript ───────────────────────────────────────────────────
    "js":                 ("js",               "script",        ""),
    # ── Email ─────────────────────────────────────────────────────────────────
    "read_email":         ("read_emails",      "folder",        "filters"),
    "send_email":         ("send_email",       "to",            "subject_body"),
    "email_reply":        ("reply_to",         "message_id",    "body"),
    "email_move":         ("move_email",       "uid",           "folder"),
    "email_download_attachments": ("download_attachments", "uid", "save_dir"),
    "get_otp":            ("get_otp_from_email","",             ""),
    # ── Excel ─────────────────────────────────────────────────────────────────
    "excel_read":         ("read_range",       "range",         "sheet"),
    "excel_write":        ("write_range",      "range",         "value"),
    "excel_write_table":  ("write_table",      "sheet",         "value"),
    "excel_append":       ("append_row",       "sheet",         "value"),
    "excel_filter":       ("filter_range",     "range",         "criteria"),
    "excel_read_cell":    ("read_cell",        "cell",          "sheet"),
    "excel_write_cell":   ("write_cell",       "cell",          "value"),
    "excel_save":         ("save",             "",              ""),
    "excel_get_sheets":   ("get_sheet_names",  "",              ""),
    "excel_add_sheet":    ("add_sheet",        "name",          ""),
    # ── API ───────────────────────────────────────────────────────────────────
    "api_call":           ("request",          "endpoint",      "body"),
    "api_get":            ("get",              "endpoint",      "variable"),
    "api_post":           ("post",             "endpoint",      "body"),
    # ── Database ──────────────────────────────────────────────────────────────
    "db_query":           ("query",            "sql",           "variable"),
    "db_execute":         ("execute",          "sql",           "params"),
    # ── SAP ───────────────────────────────────────────────────────────────────
    "sap_action":         ("execute",          "action_id",     "value"),
    "sap_navigate":       ("navigate",         "transaction",   ""),
    "sap_get_text":       ("get_text",         "field_id",      "variable"),
    "sap_set_text":       ("set_text",         "field_id",      "value"),
    # ── Google Sheets ─────────────────────────────────────────────────────────
    "sheets_read":        ("read_range",       "range",         "sheet"),
    "sheets_write":       ("write_range",      "range",         "value"),
    "sheets_write_table": ("write_table",      "sheet",         "value"),
    "sheets_append":      ("append_row",       "sheet",         "value"),
    "sheets_get_sheets":  ("get_sheets",       "",              ""),
    "sheets_add_sheet":   ("add_sheet",        "name",          ""),
    "sheets_export":      ("export_local",     "sheet",         "output_path"),
    # ── File ─────────────────────────────────────────────────────────────────
    "file_read":          ("read",             "path",          "variable"),
    "file_write":         ("write",            "path",          "content"),
    "file_copy":          ("copy",             "source",        "destination"),
    "file_move":          ("move",             "source",        "destination"),
    "file_delete":        ("delete",           "path",          ""),
    "file_list":          ("list",             "path",          "variable"),
    "file_exists":        ("exists",           "path",          "variable"),
    # ── Browser: popup window & session persistence ────────────────────────────
    "wait_for_popup":     ("wait_for_popup",   "trigger_selector", "variable"),
    "close_popup":        ("close_popup",      "",              ""),
    "save_session":       ("save_session",     "path",          ""),
    "load_session":       ("load_session",     "path",          ""),
    # ── Browser: additional navigation ─────────────────────────────────────────
    "go_back":            ("go_back",          "",              ""),
    "refresh_page":       ("refresh",          "",              ""),
    "open_in_child_tab":  ("open_in_child_tab","selector",      ""),
    "return_to_parent":   ("return_to_parent_tab","",           ""),
    # ── Browser: multi-page table extraction ───────────────────────────────────
    "extract_table_all_pages": ("extract_table_all_pages", "selector", "variable"),
    # ── Excel: clear sheet ─────────────────────────────────────────────────────
    "excel_clear_sheet":  ("clear_sheet",      "sheet",         ""),
    # ── Framework: deliberate pause ────────────────────────────────────────────
    "wait_seconds":       ("wait_seconds",     "seconds",       ""),
}


def _steps_to_plan(steps: List[Dict], app_type: str, var_store: "VariableStore") -> List[Dict]:
    """Convert workflow step JSON to plan-step dicts passable as config['steps'].

    When a page's steps carry explicit CSS selectors the planner can use them
    verbatim — skipping the LLM call and running the user-defined flow exactly
    as authored, just like UiPath follows a recorded sequence.

    Conditional (if_branch) and loop steps are flattened: yes_steps / children
    are inlined so the executor sees a flat sequence of concrete actions.
    """
    plan: List[Dict] = []

    # Step types whose app should be "email" regardless of page app_type
    _EMAIL_STEP_TYPES = {
        "read_email", "send_email", "email_reply", "email_move",
        "email_download_attachments", "get_otp",
    }
    # Step types whose app should be "excel"
    _EXCEL_STEP_TYPES = {
        "excel_read", "excel_write", "excel_write_table", "excel_append",
        "excel_filter", "excel_read_cell", "excel_write_cell", "excel_save",
        "excel_get_sheets", "excel_add_sheet", "excel_clear_sheet",
    }
    # Step types that run entirely in the framework (no external app)
    _FRAMEWORK_STEP_TYPES = {"wait_seconds"}
    # Step types whose app should be "api"
    _API_STEP_TYPES = {"api_call", "api_get", "api_post"}
    # Step types whose app should be "database"
    _DB_STEP_TYPES = {"db_query", "db_execute"}
    # Step types whose app should be "sap"
    _SAP_STEP_TYPES = {"sap_action", "sap_navigate", "sap_get_text", "sap_set_text"}
    # Step types whose app should be "google_sheets"
    _SHEETS_STEP_TYPES = {
        "sheets_read", "sheets_write", "sheets_write_table", "sheets_append",
        "sheets_get_sheets", "sheets_add_sheet", "sheets_export",
    }
    # Step types whose app should be "file"
    _FILE_STEP_TYPES = {"file_read", "file_write", "file_copy", "file_move", "file_delete", "file_list", "file_exists"}

    def _resolve_app(stype: str) -> str:
        """Return the correct app string for a step type."""
        if stype in _EMAIL_STEP_TYPES:     return "email"
        if stype in _EXCEL_STEP_TYPES:     return "excel"
        if stype in _API_STEP_TYPES:       return "api"
        if stype in _DB_STEP_TYPES:        return "database"
        if stype in _SAP_STEP_TYPES:       return "sap"
        if stype in _SHEETS_STEP_TYPES:    return "google_sheets"
        if stype in _FILE_STEP_TYPES:      return "file"
        if stype in _FRAMEWORK_STEP_TYPES: return "framework"
        return app_type

    def _convert(step: Dict) -> None:
        stype = step.get("type", "")
        c = var_store.substitute_dict(step.get("config", {}))
        name = step.get("name", "")

        # ── if_branch: supports both element conditions and variable comparisons ──
        if stype == "if_branch":
            cfg = step.get("config", {})
            condition = cfg.get("condition", "element_exists")
            selector  = var_store.substitute(cfg.get("selector", cfg.get("variable_ref", "")))
            yes_raw   = cfg.get("yes_steps", step.get("yes_steps", []))
            no_raw    = cfg.get("no_steps",  step.get("no_steps",  []))
            yes_plan  = _steps_to_plan(yes_raw, app_type, var_store)
            no_plan   = _steps_to_plan(no_raw,  app_type, var_store)
            # Pass match value for variable_* conditions (e.g. variable_contains)
            branch_payload: Dict[str, Any] = {
                "condition": condition,
                "yes_steps": yes_plan,
                "no_steps":  no_plan,
            }
            match_val = cfg.get("match", cfg.get("value", ""))
            if match_val:
                branch_payload["match"] = var_store.substitute(str(match_val))
            plan.append({
                "action":   "branch",
                "target":   selector,
                "value":    json.dumps(branch_payload),
                "app":      app_type,
                "data_key": "",
                "optional": True,
            })
            return

        # ── loop_count: repeat N times — count supports variable substitution ──
        if stype == "loop_count":
            cfg = step.get("config", {})
            children = cfg.get("children", step.get("children", []))
            child_plan = _steps_to_plan(children, app_type, var_store)
            # count may be a literal number OR a {variable} reference resolved now
            count_raw = str(cfg.get("count", cfg.get("times", "1")))
            count_resolved = var_store.substitute(count_raw)
            plan.append({
                "action":   "loop_n_times",
                "target":   count_resolved,
                "value":    json.dumps({"steps": child_plan}),
                "app":      "framework",
                "data_key": str(cfg.get("output_variable", "")),
                "optional": False,
            })
            return

        # ── try_catch: flatten children (errors are caught at runtime) ────────
        if stype == "try_catch":
            cfg = step.get("config", {})
            for child in cfg.get("children", step.get("children", [])):
                _convert(child)
            return

        # ── loop_for_each over a list variable → emits a for_each_json step ──
        if stype == "loop_for_each":
            cfg = step.get("config", {})
            items_var  = cfg.get("items_variable", cfg.get("list_variable", ""))
            item_var   = cfg.get("item_variable", "current_item")
            children   = cfg.get("children", step.get("children", []))
            child_plan = _steps_to_plan(children, app_type, var_store)
            plan.append({
                "action":      "for_each_json",
                "target":      var_store.substitute(items_var),
                "value":       json.dumps({"item_var": item_var, "steps": child_plan}),
                "app":         "framework",
                "data_key":    str(cfg.get("output_variable", "")),
                "optional":    False,
            })
            return

        # ── set_variable: write a value into the variable store ───────────────
        if stype == "set_variable":
            plan.append({
                "action":   "set_var",
                "target":   c.get("name", ""),
                "value":    var_store.substitute(str(c.get("value", ""))),
                "app":      "framework",
                "data_key": c.get("name", ""),
                "optional": False,
            })
            return

        # ── append_list: append value to a list variable ──────────────────────
        if stype == "append_list":
            plan.append({
                "action":   "append_to_list",
                "target":   c.get("list_variable", ""),
                "value":    var_store.substitute(str(c.get("value", ""))),
                "app":      "framework",
                "data_key": c.get("list_variable", ""),
                "optional": False,
            })
            return

        # ── format_string: build a string from a template + variables ─────────
        if stype == "format_string":
            plan.append({
                "action":   "format_str",
                "target":   c.get("output_variable", ""),
                "value":    var_store.substitute(str(c.get("template", ""))),
                "app":      "framework",
                "data_key": c.get("output_variable", ""),
                "optional": False,
            })
            return

        # ── log_message: emit a log line (no side effects) ───────────────────
        if stype == "log_message":
            plan.append({
                "action":   "log_msg",
                "target":   "",
                "value":    var_store.substitute(str(c.get("message", name))),
                "app":      "framework",
                "data_key": "",
                "optional": True,
            })
            return

        # ── hitl_review: pause and wait for human input ───────────────────────
        if stype == "hitl_review":
            plan.append({
                "action":   "hitl",
                "target":   c.get("output_variable", "hitl_response"),
                "value":    var_store.substitute(str(c.get("question", name))),
                "app":      "framework",
                "data_key": c.get("output_variable", "hitl_response"),
                "optional": bool(step.get("optional", False)),
            })
            return

        # ── Standard mapped step types ────────────────────────────────────────
        mapping = _WORKFLOW_TYPE_MAP.get(stype)
        if not mapping:
            return

        action, target_key, value_key = mapping
        raw_target = c.get(target_key, "")
        target = raw_target or ("page" if action == "scroll" else "") or name
        value  = c.get(value_key, "") if value_key else ""

        if not target and action not in ("screenshot", "save", "get_sheet_names",
                                         "get_url", "close_extra_tabs", "get_otp_from_email",
                                         "clear_sheet", "wait_seconds"):
            return  # nothing to act on

        step_app = _resolve_app(stype)

        plan.append({
            "action":   action,
            "target":   str(target),
            "value":    str(value),
            "app":      step_app,
            "data_key": str(c.get("variable", c.get("output_variable", ""))),
            "optional": bool(step.get("optional", action == "scroll")),
        })

    for step in steps:
        _convert(step)

    return plan


def _validate_workflow_structure(workflow: dict) -> List[str]:
    """
    Pre-flight structural validation. Returns a list of error strings; empty = OK.

    Rules enforced:
    1. Only the main page may contain invoke_workflow steps.
    2. All invoke_workflow target_page references must exist in pages.
    3. No page may invoke itself (direct circular reference).
    """
    errors: List[str] = []
    pages = workflow.get("pages", {})

    def _scan_for_invoke(steps: List[Dict], page_id: str, page_name: str, path: str = "") -> None:
        for step in steps:
            stype = step.get("type", "")
            sname = step.get("name") or step.get("id", "?")
            step_path = f"{path} → {sname}" if path else sname
            if stype == "invoke_workflow":
                errors.append(
                    f"Sub-page '{page_name}' (id='{page_id}') step '{step_path}' is an "
                    f"invoke_workflow — only the main page may invoke sub-pages. "
                    f"Move all invoke_workflow steps to the main page."
                )
            for child_key in ("children", "yes_steps", "no_steps"):
                _scan_for_invoke(step.get(child_key, []), page_id, page_name, step_path)

    def _collect_targets(steps: List[Dict]) -> List[str]:
        found: List[str] = []
        for step in steps:
            if step.get("type") == "invoke_workflow":
                t = step.get("config", {}).get("target_page", "")
                if t:
                    found.append(t)
            for child_key in ("children", "yes_steps", "no_steps"):
                found.extend(_collect_targets(step.get(child_key, [])))
        return found

    for page_id, page in pages.items():
        page_name = page.get("name") or page_id
        is_main = page_id == "main" or bool(page.get("isMain"))

        if not is_main:
            # Rule 1: sub-pages must contain only execution steps
            _scan_for_invoke(page.get("steps", []), page_id, page_name)

        # Rules 2 & 3: target references must exist and must not be self
        for target in _collect_targets(page.get("steps", [])):
            if target not in pages:
                errors.append(
                    f"Page '{page_name}' (id='{page_id}') invokes target_page='{target}' "
                    f"which does not exist in this workflow."
                )
            elif target == page_id:
                errors.append(
                    f"Page '{page_name}' (id='{page_id}') invokes itself — circular reference."
                )

    return errors


class WorkflowExecutor:
    """Executes a structured WF JSON workflow page-by-page using autonomous agents."""

    def __init__(self, ws_broadcast: Optional[Callable] = None) -> None:
        self.ws_broadcast = ws_broadcast
        self._run_ctx = None  # RunContext; set at start of run(), cleared on finish
        self._browser_agent = None  # BrowserAgent; one persistent session per run
        # Shared-by-reference across every page's arun_task(config=...) call, so a
        # mid-run tab switch (executor.py mutates config["_playwright_page"]) is
        # visible to subsequent pages instead of being lost each time.
        self._browser_config: Dict[str, Any] = {}
        # Playwright's sync API is bound to whichever OS thread launched it —
        # every call for the life of this run must happen on that exact thread,
        # and it must NOT be a thread with its own running asyncio loop (Playwright
        # refuses to start there). A single-worker executor guarantees both: one
        # fixed plain thread, reused for browser launch + every page in the run.
        self._browser_executor: Optional[ThreadPoolExecutor] = None

    # ── Public entry point ─────────────────────────────────────────────────

    async def run(
        self,
        workflow: Dict[str, Any],
        runtime_vars: Dict[str, Any],
        task_id: str,
    ) -> Dict[str, Any]:
        """
        Execute a full workflow.

        Args:
            workflow: WF JSON dict with pages + variables
            runtime_vars: Input variable values; may carry __trigger_type__ and
                          __schedule_id__ metadata keys (stripped before execution)
            task_id: Unique execution ID (used for WebSocket broadcast filtering)

        Returns:
            {success, run_id, execution_log, extracted_data, variables}
        """
        # Pull metadata keys injected by the scheduler/API before building VariableStore
        trigger_type = runtime_vars.pop("__trigger_type__", "manual")
        schedule_id = runtime_vars.pop("__schedule_id__", None) or None

        var_store = VariableStore()
        for v in workflow.get("variables", []):
            if v.get("value") not in ("", None, "[]", "{}"):
                var_store.set(v["name"], v["value"])
        var_store.update(runtime_vars)

        pages = workflow.get("pages", {})
        if not pages:
            return {"success": False, "error": "Workflow has no pages"}

        # ── Pre-flight structural validation (before any storage) ──────────
        struct_errors = _validate_workflow_structure(workflow)
        if struct_errors:
            summary = (
                f"Workflow has {len(struct_errors)} structural error(s):\n"
                + "\n".join(f"  • {e}" for e in struct_errors)
            )
            log.error("workflow_structure_invalid", errors=struct_errors)
            await self._emit(task_id, "error", f"✗ Structural validation failed:\n{summary}")
            return {"success": False, "error": summary}

        main_page = pages.get("main") or next(iter(pages.values()))
        execution_log: List[Dict] = []
        extracted_data: Dict[str, Any] = {}

        wf_name = workflow.get("name", "Unnamed")
        page_count = len(pages)

        # ── Create persistent run record ───────────────────────────────────
        from framework.output.run_store import RunStore
        run_ctx = RunStore.create(
            workflow_name=wf_name,
            trigger_type=trigger_type,
            schedule_id=schedule_id,
            pages_total=page_count,
        )
        self._run_ctx = run_ctx
        run_ctx.save_workflow(workflow)
        self._browser_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"browser-{run_ctx.run_id}")

        await self._emit(
            task_id, "run_started",
            f"▶ Workflow: {wf_name} — {page_count} pages",
            run_id=run_ctx.run_id,
        )

        try:
            await self._execute_page(
                page=main_page,
                pages=pages,
                var_store=var_store,
                task_id=task_id,
                session_id=str(uuid.uuid4()),
                execution_log=execution_log,
                extracted_data=extracted_data,
                depth=0,
                call_stack=[],
            )

            # Close (flushes the Playwright video to disk) BEFORE complete():
            # complete() globs run_dir for *.webm/*.mp4 to record on the run's
            # metadata, and Playwright only finalizes the video file once its
            # context/browser closes — completing first would always see an
            # empty/missing video. _close_browser() is idempotent, so the
            # finally block's call below is a harmless no-op afterwards.
            self._close_browser()
            run_ctx.complete(
                success=True,
                pages_executed=len([e for e in execution_log if e.get("status") == "success"]),
                variables=var_store.as_dict(),
            )
            await self._emit(
                task_id, "workflow_done", "✓ Workflow completed successfully",
                success=True, run_id=run_ctx.run_id,
            )
            return {
                "success": True,
                "run_id": run_ctx.run_id,
                "execution_log": execution_log,
                "extracted_data": extracted_data,
                "variables": var_store.as_dict(),
            }

        except Exception as exc:
            log.error("workflow_executor_error", task_id=task_id, error=str(exc))
            failure_img = _capture_screen()  # OS-level grab — capture before closing the window
            self._close_browser()  # flush video before fail() scans run_dir for it
            run_ctx.fail(error=str(exc), failure_screenshot=failure_img)
            await self._emit(
                task_id, "error", f"✗ Workflow failed: {exc}",
                run_id=run_ctx.run_id,
            )
            return {
                "success": False,
                "run_id": run_ctx.run_id,
                "error": str(exc),
                "execution_log": execution_log,
                "extracted_data": extracted_data,
            }
        finally:
            self._close_browser()
            self._run_ctx = None
            self._browser_config = {}

    # ── Browser session lifecycle ───────────────────────────────────────────
    # One Playwright Chrome window is kept open and reused across every
    # "browser" page in the run — this is what makes the bot actually visible
    # and navigating element-to-element, instead of each page silently
    # spinning up (or failing to spin up) its own throwaway session.

    async def _ensure_browser(self) -> None:
        if self._browser_agent is not None:
            return
        import os
        from framework.agents.browser_agent import BrowserAgent
        headless = os.getenv("BROWSER_HEADLESS", "false").strip().lower() in ("1", "true", "yes")
        record_video_dir = str(self._run_ctx.run_dir) if self._run_ctx else None
        loop = asyncio.get_running_loop()
        self._browser_agent = await loop.run_in_executor(
            self._browser_executor,
            partial(BrowserAgent.launch, headless=headless, record_video_dir=record_video_dir),
        )
        self._browser_config["_playwright_page"] = self._browser_agent.page

    def _close_browser(self) -> None:
        if self._browser_agent is not None and self._browser_executor is not None:
            try:
                self._browser_executor.submit(self._browser_agent.close).result(timeout=10)
            except Exception:
                pass
            self._browser_agent = None
        if self._browser_executor is not None:
            self._browser_executor.shutdown(wait=False)
            self._browser_executor = None

    # ── Page execution ─────────────────────────────────────────────────────

    async def _execute_page(
        self,
        page: Dict[str, Any],
        pages: Dict[str, Dict],
        var_store: VariableStore,
        task_id: str,
        session_id: str,
        execution_log: List[Dict],
        extracted_data: Dict[str, Any],
        depth: int,
        call_stack: List[str],
        goal_override: Optional[str] = None,
        extra_input_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        page_id = page.get("id", "unknown")
        page_name = page.get("name", page_id)
        indent = "  " * depth

        # Circular invoke guard
        if page_id in call_stack:
            await self._emit(task_id, "warn", f"{indent}⚠ Circular invoke: {page_name} — skipped")
            return

        call_stack = [*call_stack, page_id]
        steps = page.get("steps", [])

        SKIP_TYPES = {
            "invoke_workflow", "trigger_manual", "trigger_schedule",
            "trigger_email", "trigger_webhook", "trigger_file", "end_workflow",
        }

        action_steps = [s for s in steps if s.get("type") not in SKIP_TYPES]
        invoke_steps = [s for s in steps if s.get("type") == "invoke_workflow"]

        await self._emit(task_id, "page_start", f"{indent}▶ Page: {page_name}", page_id=page_id, depth=depth)

        # ── Execute this page's goal ────────────────────────────────────────
        if action_steps and not page.get("isMain"):
            goal = goal_override or page.get("goal") or self._build_page_goal(page_name, action_steps, var_store)
            app_type = page.get("app_type", "browser")

            goal_preview = goal[:140] + ("…" if len(goal) > 140 else "")
            await self._emit(task_id, "page_executing", f"{indent}  ⚙ {goal_preview}", page_id=page_id)

            # Launch (once per run) and reuse a single visible Chrome session
            # for every browser page — without this, no browser ever opens
            # and nothing is on-screen for the user to watch.
            page_config: Dict[str, Any] = {}
            if app_type == "browser":
                await self._ensure_browser()
                page_config = self._browser_config
                # The LLM planner is instructed to only emit a 'navigate' step when
                # the goal text contains an actual URL, and to skip it for goals that
                # continue on the current page. That's correct in principle, but
                # planner output is non-deterministic — it sometimes drops/empties
                # the navigate step anyway (more often on smaller/faster models),
                # leaving the browser stuck on about:blank with every subsequent
                # selector-based step having nothing real to act on. As a
                # deterministic backstop (not a replacement for the planner), if the
                # browser hasn't navigated anywhere yet this run and the goal text
                # itself contains a URL, navigate there directly before planning.
                if self._browser_agent is not None:
                    try:
                        current_url = self._browser_agent.page.url
                    except Exception:
                        current_url = ""
                    if current_url in ("about:blank", ""):
                        url_match = re.search(r"https?://\S+", goal)
                        if url_match:
                            target_url = url_match.group(0).rstrip(".,;:)'\"")
                            loop = asyncio.get_running_loop()
                            await loop.run_in_executor(
                                self._browser_executor,
                                partial(self._browser_agent.navigate, target_url),
                            )
            # Generic per-page connection settings (excel_file, db_url,
            # pdf_file, ssh_config, site_url/tenant_id/client_id/client_secret
            # for SharePoint/M365, imap_host/email_address/email_password for
            # email, base_url/headers for api, ...). Without this, every
            # non-browser agent gets an empty config and fails before any
            # automation logic runs — goal_parser_node._detect_app_type() also
            # reads config["app_type"], not input_data, so it must land here
            # too or every page falls back to keyword-sniffing the goal text.
            app_config = page.get("app_config", {})
            if app_config:
                # Substitute {variables} so runtime paths (e.g. excel_file, db_url)
                # can reference workflow variables set by previous pages.
                page_config.update(var_store.substitute_dict(app_config))
            page_config["app_type"] = app_type
            page_config["_step_logger"] = self._make_step_logger(indent)
            if self._run_ctx:
                page_config["_run_dir"] = str(self._run_ctx.run_dir)
                page_config["_screenshot_saver"] = self._run_ctx.save_screenshot

            # If the workflow page declares a url_pattern, verify the current
            # URL matches before executing. A mismatch means the previous page
            # left the browser in an unexpected state — log it early so the
            # first wait/click failure message is meaningful rather than
            # cryptic. Don't abort here; the explicit steps (first wait/verify
            # step) will catch and self-heal the wrong page state.
            if app_type == "browser" and self._browser_agent is not None:
                url_pattern = page.get("url_pattern", "")
                if url_pattern:
                    try:
                        current_url = self._browser_agent.page.url
                        if not re.search(url_pattern, current_url):
                            log.warning(
                                f"Page '{page_name}': URL mismatch — "
                                f"expected pattern '{url_pattern}', got '{current_url}'"
                            )
                    except Exception:
                        pass

            # When the page's steps carry explicit CSS selectors, pass them
            # directly to the planner via config["steps"] so it uses them
            # verbatim instead of calling the LLM to re-generate the sequence.
            # This makes the bot follow the user's authored flow exactly —
            # same as UiPath executing a recorded selector-based sequence.
            explicit_plan = _steps_to_plan(action_steps, app_type, var_store)
            _CSS_PREFIXES = ("#", "[", ".", "//", "xpath=", "text=", "role=")
            # Non-browser apps (excel, email, database …) never use CSS selectors,
            # so we skip the selector-presence check and always honour explicit steps.
            _BROWSER_APP_TYPES = {"browser", None, ""}
            if app_type not in _BROWSER_APP_TYPES:
                has_explicit = bool(explicit_plan)
            else:
                has_explicit = any(
                    s.get("target", "").startswith(_CSS_PREFIXES)
                    for s in explicit_plan
                )
            if explicit_plan and has_explicit:
                page_config["steps"] = explicit_plan
                log.info(f"Page '{page_name}': using {len(explicit_plan)} user-defined steps (explicit mode — LLM planner bypassed)")

            # Take "before" screenshot (of the real browser page when there is one)
            await _save_screenshot(self._run_ctx, f"{page_id}_start", self._browser_agent, self._browser_executor)

            try:
                page_task_id = f"{task_id}__p_{page_id}_{uuid.uuid4().hex[:6]}"

                input_var_names = page.get("input_vars", [])
                input_vars = {k: var_store.get(k) for k in input_var_names if var_store.get(k) is not None}

                merged_input: Dict[str, Any] = {
                    "app_type": app_type,
                    "page_id": page_id,
                    "page_name": page_name,
                    "session_id": session_id,
                    "workflow_context": True,
                    "output_vars": page.get("output_vars", []),
                    **input_vars,
                }
                if extra_input_data:
                    merged_input.update(extra_input_data)

                # Video recording is enabled directly on the browser context in
                # _ensure_browser() (record_video_dir=self._run_ctx.run_dir) —
                # not here; input_data isn't read by BrowserAgent.launch().
                if self._run_ctx:
                    merged_input["run_id"] = self._run_ctx.run_id

                exec_mode = page.get("execution_mode", "dom")
                # Main page is always a sequencer (invoke_workflow steps) — never vision/hybrid.
                if page.get("isMain"):
                    exec_mode = "dom"

                if app_type == "browser" and exec_mode == "vision":
                    # ── Pure Vision AI mode ──────────────────────────────────
                    # No CSS selectors, no DOM. Claude sees a screenshot and
                    # decides every action like a human watching the screen.
                    # Works for any visible app — web, desktop, Citrix, SAP.
                    _ba = self._browser_agent
                    _max = page.get("vision_max_steps", 30)

                    def _run_vision():
                        return _ba.run_vision_loop(goal=goal, max_steps=_max)

                    loop = asyncio.get_running_loop()
                    result = await loop.run_in_executor(self._browser_executor, _run_vision)
                    log.info(f"Vision loop result: success={result.get('success')} "
                             f"steps={result.get('steps_taken','?')}")

                elif app_type == "browser" and exec_mode == "hybrid":
                    # ── Hybrid mode ──────────────────────────────────────────
                    # DOM first. If DOM execution fails or is only partial, fall
                    # back to Vision AI so the goal still has a chance to complete.
                    from framework.orchestrator.graph import run_task
                    loop = asyncio.get_running_loop()
                    dom_ok = False
                    try:
                        result = await loop.run_in_executor(
                            self._browser_executor,
                            partial(run_task, goal=goal, input_data=merged_input,
                                    config=page_config, task_id=page_task_id),
                        )
                        dom_ok = result.get("status") == "success"
                        if dom_ok:
                            log.info(f"Hybrid: DOM succeeded for page '{page_name}'")
                    except Exception as _dom_err:
                        log.warning(f"Hybrid: DOM raised ({_dom_err}) — switching to Vision AI")

                    if not dom_ok:
                        log.info(f"Hybrid: DOM failed/partial — Vision AI fallback for '{page_name}'")
                        _ba = self._browser_agent
                        _max = page.get("vision_max_steps", 30)

                        def _run_hybrid_vision():
                            return _ba.run_vision_loop(goal=goal, max_steps=_max)

                        result = await loop.run_in_executor(self._browser_executor, _run_hybrid_vision)
                        log.info(f"Hybrid Vision fallback: success={result.get('success')} "
                                 f"steps={result.get('steps_taken','?')}")

                elif app_type == "browser":
                    # ── DOM mode (default) ───────────────────────────────────
                    # Playwright's sync API is bound to a single OS thread for its
                    # whole lifetime. graph.ainvoke() dispatches plain-def nodes via
                    # asyncio's default executor, which can hop worker threads —
                    # unsafe here. Force the entire run_task() (sync, graph.invoke())
                    # through the same pinned single-worker thread that launched the
                    # browser, so every Playwright call this run makes stays on it.
                    from framework.orchestrator.graph import run_task
                    loop = asyncio.get_running_loop()
                    result = await loop.run_in_executor(
                        self._browser_executor,
                        partial(
                            run_task,
                            goal=goal,
                            input_data=merged_input,
                            config=page_config,
                            task_id=page_task_id,
                        ),
                    )
                else:
                    from framework.orchestrator.graph import arun_task
                    result = await arun_task(
                        goal=goal,
                        input_data=merged_input,
                        config=page_config,
                        task_id=page_task_id,
                    )

                success = _is_success(result)

                # Take "after" screenshot
                await _save_screenshot(self._run_ctx, f"{page_id}_{'done' if success else 'error'}", self._browser_agent, self._browser_executor)
                if self._run_ctx:
                    self._run_ctx.page_done(page_id, success)

                # Harvest extracted variables back into store
                if result.get("extracted_data"):
                    for k, v in result["extracted_data"].items():
                        var_store.set(k, v)
                        extracted_data[k] = v
                    keys = list(result["extracted_data"].keys())
                    await self._emit(task_id, "data", f"{indent}  → Extracted: {keys}", page_id=page_id)

                execution_log.append({
                    "page_id": page_id,
                    "page_name": page_name,
                    "goal": goal,
                    "status": "success" if success else "error",
                    "depth": depth,
                    "summary": result.get("summary", ""),
                })

                icon = "✓" if success else "✗"
                await self._emit(
                    task_id, "page_done",
                    f"{indent}{icon} {page_name}",
                    page_id=page_id, success=success,
                )

                if not success and not page.get("optional"):
                    raise RuntimeError(f"Page '{page_name}' failed: {result.get('error', 'unknown error')}")

            except RuntimeError:
                raise
            except Exception as exc:
                log.error("page_failed", page_id=page_id, error=str(exc))
                await _save_screenshot(self._run_ctx, f"{page_id}_failure", self._browser_agent, self._browser_executor)
                execution_log.append({
                    "page_id": page_id, "page_name": page_name,
                    "status": "error", "error": str(exc), "depth": depth,
                })
                await self._emit(task_id, "error", f"{indent}✗ {page_name}: {exc}", page_id=page_id)
                raise

        # ── Follow invoke_workflow steps in order ───────────────────────────
        for step in invoke_steps:
            # config fields may be at step root (LLM quirk) or inside config — check both
            step_cfg = step.get("config", {})
            target_id = step_cfg.get("target_page", "") or step.get("target_page", "")
            if not target_id or target_id not in pages:
                await self._emit(task_id, "warn", f"{indent}  ⚠ invoke_workflow: target '{target_id}' not found — skipped")
                continue

            target_page = pages[target_id]

            step_goal = (step_cfg.get("goal") or step.get("goal", "")).strip() or None
            if step_goal:
                step_goal = var_store.substitute(step_goal)

            step_extra: Dict[str, Any] = {}
            raw_json = (step_cfg.get("input_data_json") or step.get("input_data_json", "")).strip()
            if raw_json:
                try:
                    import json as _json
                    parsed = _json.loads(raw_json)
                    if isinstance(parsed, dict):
                        step_extra = var_store.substitute_dict(parsed)
                except Exception:
                    pass

            child_scope = dict(var_store.as_dict())
            child_scope.update(step_extra)
            for arg in _split_args(step_cfg.get("in_args", "")):
                val = var_store.get(arg)
                if val is not None:
                    child_scope[arg] = val

            child_var_store = VariableStore(child_scope)
            child_extracted: Dict[str, Any] = {}

            await self._execute_page(
                page=target_page,
                pages=pages,
                var_store=child_var_store,
                task_id=task_id,
                session_id=session_id,
                execution_log=execution_log,
                extracted_data=child_extracted,
                depth=depth + 1,
                call_stack=call_stack,
                goal_override=step_goal,
                extra_input_data=step_extra if step_extra else None,
            )

            for arg in _split_args(step.get("config", {}).get("out_args", "")):
                val = child_var_store.get(arg) or child_extracted.get(arg)
                if val is not None:
                    var_store.set(arg, val)
                    extracted_data[arg] = val

            extracted_data.update(child_extracted)

    # ── NL goal synthesis ──────────────────────────────────────────────────

    def _build_page_goal(
        self,
        page_name: str,
        steps: List[Dict],
        var_store: VariableStore,
    ) -> str:
        instructions: List[str] = []
        for i, step in enumerate(steps, 1):
            nl = self._step_to_nl(step, var_store)
            if nl:
                instructions.append(f"{i}. {nl}")

        if not instructions:
            return f"Complete the {page_name} page task."

        return f"On the {page_name} page: " + " ".join(instructions)

    def _step_to_nl(self, step: Dict, var_store: VariableStore) -> str:
        t = step.get("type", "")
        c = var_store.substitute_dict(step.get("config", {}))
        n = step.get("name", "")

        def _children_nl(key: str) -> str:
            return "; ".join(
                self._step_to_nl(s, var_store) for s in step.get(key, [])[:4]
            )

        MAP: Dict[str, str] = {
            "navigate":       f"Navigate to {c.get('url', '')} and wait for page to load ({c.get('wait_for','networkidle')})",
            "click":          f"Click '{n}' — element: {c.get('selector', '')}",
            "type_text":      f"Type '{c.get('text', '')}' into field {c.get('selector', '')}",
            "select_option":  f"Select '{c.get('value', c.get('text', ''))}' in dropdown {c.get('selector', '')}",
            "scroll":         f"Scroll {c.get('direction', 'down')} {c.get('amount', '50%')} inside {c.get('container', 'the page')}",
            "wait_element":   f"Wait up to {c.get('timeout','10000')}ms for element '{c.get('selector','')}' to be {c.get('state','visible')}",
            "wait_overlay":   f"Wait for modal/overlay '{c.get('selector','')}' to appear",
            "hover":          f"Hover over '{c.get('selector', '')}'",
            "close_overlay":  "Close the overlay or modal (selector: " + c.get("selector", "button.close, [aria-label='Close']") + ")",
            "screenshot":     f"Take a screenshot and save to {c.get('path', './output/')}",
            "get_text":       f"Read text from '{c.get('selector','')}' and store in variable '{c.get('variable','')}'",
            "get_attribute":  f"Read attribute '{c.get('attribute','')}' from '{c.get('selector','')}' into '{c.get('variable','')}'",
            "get_table":      f"Extract all rows from table '{c.get('selector','')}' into list variable '{c.get('variable','')}'",
            "count_elements": f"Count elements matching '{c.get('selector','')}' and store count in '{c.get('variable','')}'",
            "extract_llm":    f"Use AI to extract the following fields from the page: {c.get('fields', c.get('prompt', ''))}",
            "if_branch":      f"If condition '{c.get('condition','')}' is true: {_children_nl('yes_steps')}; else: {_children_nl('no_steps')}",
            "loop_for_each":  f"For each item in '{c.get('collection','')}' as '{c.get('item_var','item')}': {_children_nl('children')}",
            "loop_count":     f"Repeat {c.get('count','N')} times: {_children_nl('children')}",
            "try_catch":      f"Try to: {_children_nl('children')} (retry on failure up to {c.get('retry','3')} times)",
            "set_variable":   f"Set variable '{c.get('name','')}' = '{c.get('value','')}'",
            "append_list":    f"Append '{c.get('item','')}' to list '{c.get('list_var','')}'",
            "excel_read":     f"Read Excel file '{c.get('path','')}' sheet '{c.get('sheet','Sheet1')}' into '{c.get('variable','')}'",
            "excel_write":    f"Write data '{c.get('data_var','')}' to Excel '{c.get('path','')}' sheet '{c.get('sheet','Sheet1')}' starting row {c.get('start_row','2')}",
            "excel_save":     f"Save and close Excel file '{c.get('path','')}'",
            "db_query":       f"Execute database query: {c.get('query','')[:100]} — store result in '{c.get('variable','')}'",
            "api_call":       f"Make {c.get('method','GET')} request to '{c.get('url','')}' — store response in '{c.get('variable','')}'",
            "send_email":     f"Send email to '{c.get('to','')}' with subject '{c.get('subject','')}'" + (f" and attach '{c.get('attachments','')}'" if c.get('attachments') else ""),
            "sap_action":     f"Execute SAP transaction '{c.get('transaction','')}': {c.get('action', n)}",
            "hitl_review":    f"Pause workflow and ask human: '{c.get('prompt','Please review and continue')}'",
            "log_message":    f"Log [{c.get('level','INFO')}]: {c.get('message','')}",
        }

        return MAP.get(t, n if n else f"Execute {t}")

    # ── WebSocket helper ───────────────────────────────────────────────────

    async def _emit(
        self,
        task_id: str,
        msg_type: str,
        message: str,
        **kwargs: Any,
    ) -> None:
        if self._run_ctx is not None:
            self._run_ctx.log(msg_type, message, **kwargs)
            kwargs.setdefault("run_id", self._run_ctx.run_id)
        if not self.ws_broadcast:
            return
        try:
            await self.ws_broadcast({
                "type": msg_type,
                "task_id": task_id,
                "message": message,
                **kwargs,
            })
        except Exception:
            pass

    def _make_step_logger(self, indent: str) -> Callable[..., None]:
        """Per-step logging hook threaded into AgentState['config']. executor_node
        calls this after every click/type/navigate/etc. so the run's logs.jsonl
        (and therefore the Studio console) shows real element-by-element activity
        instead of only one line per page."""
        run_ctx = self._run_ctx

        def _log_step(level: str, message: str, **extra: Any) -> None:
            if run_ctx is not None:
                run_ctx.log(level, f"{indent}    {message}", **extra)

        return _log_step


# ── Module helpers ─────────────────────────────────────────────────────────────

def _split_args(args_str: str) -> List[str]:
    return [a.strip() for a in args_str.split(",") if a.strip()]


def _is_success(result: Optional[Dict]) -> bool:
    if not result:
        return False
    status = result.get("status", "")
    if status in ("success", "completed", "done"):
        return True
    if status in ("error", "failed"):
        return False
    return result.get("success", True)


def _capture_screen() -> Optional[bytes]:
    """Capture current screen using mss.  Returns PNG bytes or None."""
    try:
        from framework.vision.screen_capture import capture_full_screen, resize_for_llm
        data = capture_full_screen()
        return resize_for_llm(data)
    except Exception:
        return None


async def _save_screenshot(run_ctx, name: str, browser_agent=None, executor=None) -> None:
    """Non-fatal screenshot helper — silently skips if run_ctx is None or capture fails.

    Prefers a screenshot of the actual Playwright page being automated
    (browser_agent.page) over a full OS-level screen grab: a full-screen
    capture only shows whatever window happens to be in the foreground on the
    physical desktop (e.g. the Studio UI itself), which is meaningless once
    automation runs in its own browser window/headless session.

    `executor` must be the same pinned single-thread ThreadPoolExecutor that
    launched the browser — Playwright's sync API is bound to whichever OS
    thread started it, so page.screenshot() must run there too, not on the
    asyncio event loop thread."""
    if run_ctx is None:
        return
    try:
        data = None
        if browser_agent is not None and getattr(browser_agent, "page", None) is not None:
            try:
                if executor is not None:
                    loop = asyncio.get_running_loop()
                    data = await loop.run_in_executor(
                        executor, partial(browser_agent.page.screenshot, full_page=False)
                    )
                else:
                    data = browser_agent.page.screenshot(full_page=False)
            except Exception:
                data = None
        if data is None:
            data = _capture_screen()
        if data:
            run_ctx.save_screenshot(data, name)
    except Exception:
        pass
