"""
agents/agentic/orchestrator.py — 12-Phase Enterprise Agentic Pipeline  [Phase 1-12]

Master orchestrator that ties every component into a smooth, production-grade
autonomous test execution pipeline designed for 95%+ accuracy.

Phase 1  — Goal Understanding / Flow Graph Builder
Phase 2  — Knowledge Graph load (pages, locators, popups, fingerprints)
Phase 3  — Accessibility-First page analysis
Phase 4  — Semantic Locator selection (ranked by KG history)
Phase 5  — 5-Stage Self-Healing cascade
Phase 6  — Popup Intelligence (continuous agent + learned patterns)
Phase 7  — Smart Synchronization (WaitAgent)
Phase 8  — Business Page Validation
Phase 9  — Requirement Graph tracking
Phase 10 — Defect Intelligence (10 layers)
Phase 11 — Historical Learning update (KG save after each page)
Phase 12 — Autonomous Exploration [placeholder for future]

Entry point: run(session_id, config, failed_pages)
Compatible with pipeline.py (execution_mode="agentic" or hybrid fallback).
"""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db


# ── Anti-bot / stealth browser helpers ───────────────────────────────────────

_STEALTH_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)


def _new_stealth_page(browser: Any, record_video_dir: str = None):
    """
    Create an isolated browser context + page with:
      - human-like User-Agent (avoids ERR_EMPTY_RESPONSE on bot-detecting sites)
      - webdriver flag masked via init script
      - consistent viewport and locale
      - optional Playwright video recording (record_video_dir)
    Returns (page, context) — caller must close both.
    """
    ctx_opts: Dict[str, Any] = {
        "user_agent": _STEALTH_UA,
        "viewport": {"width": 1280, "height": 900},
        "locale": "en-US",
        "extra_http_headers": {
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;"
                "q=0.9,image/avif,image/webp,*/*;q=0.8"
            ),
        },
    }
    if record_video_dir:
        import os as _os
        _os.makedirs(record_video_dir, exist_ok=True)
        ctx_opts["record_video_dir"] = record_video_dir
        ctx_opts["record_video_size"] = {"width": 1280, "height": 900}

    ctx  = browser.new_context(**ctx_opts)
    page = ctx.new_page()
    page.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
    )
    return page, ctx


def _safe_goto(page: Any, url: str,
               session_id: str, page_name: str) -> bool:
    """
    Navigate with retry + wait_until ladder:
      Pass 1 — domcontentloaded (fastest, most common)
      Pass 2 — commit           (bare TCP ack; helps with slow/empty-response sites)
      Pass 3 — load             (full page load; last resort)
    Each pass is tried twice before advancing.
    Returns True on success, False when all 6 attempts fail.
    """
    strategies = [
        ("domcontentloaded", 30_000),
        ("commit",           15_000),
        ("load",             45_000),
    ]
    attempt = 0
    for wait_until, timeout in strategies:
        for _try in range(2):
            attempt += 1
            try:
                page.goto(url, wait_until=wait_until, timeout=timeout)
                return True
            except Exception as e:
                terminal_log(
                    session_id, "AgentOrchestrator",
                    f"  Nav attempt {attempt} ({wait_until}): "
                    f"{type(e).__name__} — {'retrying' if _try == 0 else 'escalating'}…",
                    level="WARN", page=page_name,
                )
                if _try == 0:
                    try:
                        page.wait_for_timeout(1500 * attempt)
                    except Exception:
                        pass
    return False


# ── Public entry point ────────────────────────────────────────────────────────

def run(session_id: str, config: dict, failed_pages: Optional[List[str]] = None) -> None:
    """
    Start the 12-phase autonomous agent pipeline.

    Args:
        session_id   — active session ID
        config       — full session config (start_url, goal, credentials, pages, …)
        failed_pages — if given, only run these pages (hybrid fallback mode)
    """
    # Phase 1: Goal Understanding
    from agents.agentic.planner       import plan
    from agents.agentic.page_analyzer import analyze
    from agents.agentic.executor      import execute_step

    start_url   = config.get("start_url", "")
    credentials = config.get("credentials", {})
    page_goals  = _normalize_goals(config, start_url)

    if failed_pages:
        page_goals = [g for g in page_goals if g["name"] in failed_pages]

    if not page_goals:
        terminal_log(session_id, "AgentOrchestrator",
                     "⚠ No goals to execute — check config.goal or config.pages",
                     level="WARN")
        db.update_session_status(session_id, "FAILED")
        return

    # Phase 2: Knowledge Graph load
    app_domain = _domain(start_url)
    from agents.agentic.knowledge_graph import ApplicationKnowledgeGraph
    kg = ApplicationKnowledgeGraph.load(app_domain)
    terminal_log(session_id, "AgentOrchestrator",
                 f"Phase 2 — {kg.summary()}", level="INFO")

    # Business Validator (Phase 8+9)
    from agents.agentic.business_validator import BusinessValidator
    bv = BusinessValidator(session_id)
    for pg in page_goals:
        bv.register_steps(pg["name"], [pg.get("goal", "")[:200]])

    emit(session_id, "agent_start", {
        "agent": "AgentOrchestrator",
        "msg":   (f"🤖 Enterprise Agentic Pipeline — "
                  f"{len(page_goals)} goal(s) | domain={app_domain}"
                  + (" [hybrid fallback]" if failed_pages else "")),
        "mode":  "agentic",
    })

    # _pipeline_crashed tracks whether the browser/playwright layer itself failed.
    # Per-page failures are already handled inside _process_all_goals and never
    # reach here — this only catches total infrastructure collapses.
    _pipeline_crashed = False
    _crash_msg        = ""

    try:
        from playwright.sync_api import sync_playwright
        headless = os.environ.get("HEADLESS", "true").lower() == "true"
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-infobars",
                    "--window-size=1280,900",
                ],
            )
            # Video recording: store under the same output root as screenshots
            # screenshots → backend/output/<session_id>/...
            # videos      → backend/output/<session_id>/videos/
            _video_dir = None
            if config.get("record_video"):
                _video_dir = os.path.join(
                    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    "output", session_id, "videos"
                )
                terminal_log(session_id, "AgentOrchestrator",
                             f"Video recording enabled → {_video_dir}", level="INFO")

            _process_all_goals(
                browser, session_id, page_goals, credentials,
                start_url, config, plan, analyze, execute_step,
                is_fallback=bool(failed_pages),
                kg=kg, bv=bv,
                video_dir=_video_dir,
            )
            try:
                browser.close()
            except Exception:
                pass
    except Exception as e:
        import traceback
        _pipeline_crashed = True
        _crash_msg        = str(e)
        terminal_log(session_id, "AgentOrchestrator",
                     f"Pipeline crash: {e}\n{traceback.format_exc()}",
                     level="ERROR")

    # ── Phase 11: Always run — even after a crash ─────────────────────────────
    # KG save (best-effort)
    try:
        kg.save()
        terminal_log(session_id, "AgentOrchestrator",
                     f"Phase 11 — KG saved: {kg.summary()}", level="INFO")
    except Exception:
        pass

    # Final status — COMPLETE only if no crash and not a partial fallback run
    if not failed_pages:
        final_status = "FAILED" if _pipeline_crashed else "COMPLETE"
        db.update_session_status(session_id, final_status)

    # ── Report — ALWAYS generated regardless of pass/fail/crash ──────────────
    # This guarantees a report even for: partial runs, page 30-of-40 failures,
    # browser crashes, or any exception in the pipeline.
    if not failed_pages:
        report_path = ""
        try:
            from agents.report import run as _report
            report_path = _report(session_id)
            terminal_log(session_id, "AgentOrchestrator",
                         f"Report generated → {report_path}", level="SUCCESS")
        except Exception as re_err:
            import traceback as _tb
            terminal_log(session_id, "AgentOrchestrator",
                         f"Report error: {re_err}\n{_tb.format_exc()}", level="WARN")

        summary = db.get_session_summary(session_id)
        msg = ("⚠ Pipeline crashed — partial report generated"
               if _pipeline_crashed
               else "✅ Autonomous Agent Pipeline complete!")
        emit(session_id, "pipeline_complete", {
            "agent":      "AgentOrchestrator",
            "msg":        msg,
            "session_id": session_id,
            "report":     report_path,
            "summary":    summary,
            "mode":       "agentic",
            "partial":    _pipeline_crashed,
            "crash_msg":  _crash_msg,
        })


# ── Phase Goal Processing Loop ────────────────────────────────────────────────

def _process_all_goals(
    browser, session_id, page_goals, credentials,
    start_url, config, plan_fn, analyze_fn, execute_fn,
    is_fallback: bool,
    kg, bv,
    video_dir: str = None,
) -> None:
    from agents.agentic.wait_agent         import wait_for_stability, adaptive_wait
    from agents.agentic.defect_intelligence import analyze as _defect_analyze, \
                                                  deduplicate, to_report_dict
    from screenshot_manager import ScreenshotManager

    all_defects = []
    sm = ScreenshotManager(session_id)

    # Flow-mode: persisted browser page shared across continue_flow goals.
    # When a page sets "continue_flow": true (or url_pattern is null/"FLOW"),
    # the orchestrator skips _new_stealth_page + _safe_goto and reuses the
    # live browser page from where the previous goal's actions left off.
    # This mirrors how Cypress/Playwright/Selenium follow natural app navigation.
    _flow_page: Any     = None
    _flow_ctx_obj: Any  = None

    for pg_idx, pg in enumerate(page_goals):
        page_name   = pg["name"]
        goal        = pg["goal"]
        url         = pg.get("url") or start_url
        test_rows   = pg.get("test_data_rows") or [pg.get("test_data") or {}]

        # continue_flow=True → inherit the browser page from the previous goal
        _use_flow = (
            pg.get("continue_flow") is True
            or pg.get("url_pattern") in ("FLOW", "CONTINUE")
        ) and _flow_page is not None

        db.upsert_page(session_id, pg_idx, page_name,
                       pg.get("url_pattern", url), [goal])

        # Screenshot folder for this page/linker
        _node_type = pg.get("node_type", "page")
        sm.setup_page(pg_idx + 1, page_name, node_type=_node_type)

        emit(session_id, "page_start", {
            "agent": "AgentOrchestrator", "page": page_name,
            "msg": (f"{'↻ [Agent Fallback]' if is_fallback else '▶'} "
                    f"Goal {pg_idx+1}: [{page_name}] {goal[:80]}"
                    + (" [flow]" if _use_flow else "")),
        })

        if _use_flow:
            # Liveness check — the flow page might have crashed between goals
            _page_alive = False
            try:
                _ = _flow_page.url   # probe: raises if page is closed/crashed
                _page_alive = True
            except Exception:
                terminal_log(session_id, "AgentOrchestrator",
                             f"  ⚠ Flow page is dead — recovering with fresh navigation",
                             level="WARN", page=page_name)
                _flow_page    = None
                _flow_ctx_obj = None
                _use_flow     = False

        if _use_flow:
            page, _ctx = _flow_page, _flow_ctx_obj
        else:
            # Use per-page video subdirs so each page's video is independent
            _vdir = (
                f"{video_dir}/page_{pg_idx+1:02d}_"
                + re.sub(r"[^a-zA-Z0-9]+", "_", page_name)[:30]
                if video_dir else None
            )
            page, _ctx = _new_stealth_page(browser, record_video_dir=_vdir)

        row_results: List[Dict] = []
        page_defects: List    = []

        # Track console + network events (Phase 6/10)
        console_msgs: List[dict]  = []
        network_events: List[dict] = []
        page.on("console",  lambda m: console_msgs.append({"type": m.type, "text": m.text}))
        page.on("response", lambda r: network_events.append({
            "url": r.url, "status": r.status,
            "failed": False,
        }))
        page.on("requestfailed", lambda r: network_events.append({
            "url": r.url, "status": 0, "failed": True,
        }))
        page.on("dialog", lambda d: d.accept())

        try:
            if _use_flow:
                # Already on the correct page — update url to actual browser URL
                url = page.url
                terminal_log(session_id, "AgentOrchestrator",
                             f"  ↳ Flow continuation — browser at: {url}",
                             level="INFO", page=page_name)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
            else:
                t_nav = time.time()
                if not _safe_goto(page, url, session_id, page_name):
                    raise RuntimeError(f"Navigation failed after 6 attempts: {url}")

                # Phase 7: Smart wait after initial navigation
                adaptive_wait(page, page_type="unknown",
                              kg=kg, session_id=session_id,
                              page_name=page_name)
                kg.record_load_time("unknown",
                                     (time.time() - t_nav) * 1000)

            # Phase 6: Popup intelligence (learned patterns first)
            _clear_popups(page, session_id, page_name, kg)

            # Phase 3: Accessibility-first page analysis
            ctx = analyze_fn(page, session_id, page_name)
            page_type = ctx.get("page_type", "unknown")
            kg.add_page(page_name, page_type, page.url)

            # Phase 11: Fingerprint update
            sigs = _extract_signatures(ctx.get("dom", {}))
            changed = kg.update_fingerprint(page_type, sigs)
            if changed:
                terminal_log(session_id, "AgentOrchestrator",
                             f"[{page_name}] Page fingerprint CHANGED — UI may have updated",
                             level="WARN", page=page_name)

            # Phase 8: Business validation
            bv.validate_page_state(page, page_type, page_name)

            # Phase 0: Scenario expansion — auto-generate full test matrix (on by default)
            if config.get("auto_scenarios", True):
                from agents.agentic.scenario_agent import expand_goal as _expand_goal
                base_creds = {**credentials, **(pg.get("test_data") or {})}
                test_rows = _expand_goal(
                    session_id, page_name, goal, ctx, config, base_creds,
                    user_scenarios=pg.get("custom_scenarios") or [],
                    user_test_data=pg.get("custom_test_data") or {},
                )

            # ── Per-row execution ──────────────────────────────────────────────
            from agents.agentic.scenario_agent import extract_row as _extract_row
            for row_idx, _row in enumerate(test_rows):
                raw_data, scenario_name, scenario_type, scenario_desc = _extract_row(_row)
                merged = {**credentials, **raw_data}
                t_row_start = time.time()

                if row_idx > 0:
                    _safe_goto(page, url, session_id, page_name)
                    wait_for_stability(page, session_id, page_name, timeout=10000)
                    _clear_popups(page, session_id, page_name, kg)
                    ctx = analyze_fn(page, session_id, page_name, take_screenshot=False)
                    page_type = ctx.get("page_type", "unknown")

                # Screenshot sub-folder for this scenario
                sm.setup_scenario(row_idx + 1, scenario_name)

                terminal_log(session_id, "AgentOrchestrator",
                             f"  Row {row_idx+1}/{len(test_rows)} "
                             f"[{scenario_name}] data={list(merged.keys())[:4]}",
                             level="INFO", page=page_name)

                # Phase 1+4: Plan using LLM/heuristic OR use pre-planned FlowPlan steps
                _pre = pg.get("pre_planned_steps")
                if _pre:
                    # FlowPlan already defines the steps — bypass the LLM planner
                    steps = [{**s, "step": s.get("step", idx + 1)}
                             for idx, s in enumerate(_pre)]
                    terminal_log(session_id, "AgentOrchestrator",
                                 f"  ↳ Using {len(steps)} pre-planned step(s) (FlowPlan)",
                                 level="INFO", page=page_name)
                else:
                    steps = plan_fn(session_id, page_name, goal, ctx, merged)

                # Phase 9: Register requirements from planned steps
                step_texts = [s.get("target", s.get("action", "")) for s in steps]
                bv.register_steps(f"{page_name}_row{row_idx}", step_texts)

                # Phase 0.5: LLM test data validation + correction
                # Validates each value against the field type it will fill —
                # catches wrong types (text in number field), placeholder names
                # used as values, missing required values, format errors (email, date).
                merged = _llm_validate_test_data(merged, steps, page_name, session_id)

                result = _run_steps_enterprise(
                    page, steps, ctx, merged, session_id, page_name,
                    row_idx, analyze_fn, execute_fn, kg, bv,
                    console_msgs, network_events, sm,
                )
                row_results.append(result)
                page_defects.extend(result.get("defects", []))

                emit(session_id, "tests_ran", {
                    "agent":         "AgentOrchestrator", "page": page_name,
                    "passed":        result["passed"], "failed": result["failed"], "skipped": 0,
                    "attempt":       row_idx + 1,
                    "scenario":      scenario_name,
                    "scenario_type": scenario_type,
                    "msg": (f"{'✓' if result['failed']==0 else '✗'} "
                            f"[{scenario_name}] {result['passed']}/{result['total']} steps passed"),
                })

                # Phase 9: validate requirements after each row
                bv.validate_step_requirements(page, f"{page_name}_row{row_idx}")

                # Persist scenario result — full metadata for rich report
                _row_errors = "; ".join(
                    s.get("error", "") for s in result.get("steps", [])
                    if not s.get("success") and s.get("error")
                )
                _row_meta = _row if isinstance(_row, dict) and "scenario" in _row else {}
                db.save_scenario_results(session_id, page_name, pg_idx + 1, [{
                    "test_name":        f"{page_name} :: {scenario_name}",
                    "scenario":         scenario_name,
                    "result":           "PASSED" if result["success"] else "FAILED",
                    "duration_s":       round(time.time() - t_row_start, 2),
                    "test_data":        raw_data,
                    "error_detail":     _row_errors[:400],
                    # Rich metadata from scenario spec
                    "title":            _row_meta.get("title", scenario_name),
                    "description":      _row_meta.get("description", ""),
                    "expected_outcome": _row_meta.get("expected_outcome", ""),
                    "scenario_type":    _row_meta.get("scenario_type", scenario_type),
                    "fields_to_target": _row_meta.get("fields_to_target", []),
                    "priority":         _row_meta.get("priority", 3),
                }])

            # ── Post-linker navigation — run ONCE after all scenario rows ─────
            # Linker steps navigate to the next page (e.g. expand accordion → click menu item).
            # Running them per-scenario produces duplicate screenshots. Run them here instead
            # so the browser lands on the next page ready for continue_flow.
            _post_linker = pg.get("post_linker_steps")
            if _post_linker:
                try:
                    terminal_log(session_id, "AgentOrchestrator",
                                 f"  → Linker navigation ({len(_post_linker)} step(s))",
                                 level="INFO", page=page_name)
                    sm.setup_page(pg_idx + 1, f"{page_name}_nav", node_type="linker")
                    sm.setup_scenario(1, "navigation")
                    _run_steps_enterprise(
                        page, _post_linker, ctx, credentials,
                        session_id, f"{page_name}_nav",
                        0, analyze_fn, execute_fn, kg, bv,
                        console_msgs, network_events, sm,
                    )
                except Exception as _le:
                    terminal_log(session_id, "AgentOrchestrator",
                                 f"  ⚠ Linker nav error (non-fatal): {_le}",
                                 level="WARN", page=page_name)

        except Exception as pg_err:
            import traceback
            terminal_log(session_id, "AgentOrchestrator",
                         f"  ✗ Goal error: {pg_err}\n{traceback.format_exc()}",
                         level="ERROR", page=page_name)
            # Ensure at least one failure row is recorded so DB/report reflect reality
            if not row_results:
                row_results.append({
                    "row_idx": 0, "passed": 0, "failed": 1, "total": 1,
                    "steps": [{
                        "step": 1, "action": "navigate", "target": url,
                        "success": False,
                        "message": f"{type(pg_err).__name__}: {str(pg_err)[:200]}",
                        "error":   str(pg_err)[:200],
                        "error_type": type(pg_err).__name__,
                    }],
                    "success": False, "defects": [],
                })
        finally:
            # Keep the browser page alive if the NEXT goal will continue the flow.
            # Otherwise close it to free resources.
            _next_is_flow = (
                pg_idx + 1 < len(page_goals)
                and (
                    page_goals[pg_idx + 1].get("continue_flow") is True
                    or page_goals[pg_idx + 1].get("url_pattern") in ("FLOW", "CONTINUE")
                )
            )
            if _next_is_flow:
                _flow_page    = page
                _flow_ctx_obj = _ctx
            else:
                _flow_page    = None
                _flow_ctx_obj = None
                try:
                    page.close()
                except Exception:
                    pass
                try:
                    _ctx.close()
                except Exception:
                    pass

        # Phase 11: KG save after each page
        try:
            kg.save()
        except Exception:
            pass

        # ── Checkpoint — always persisted, even after a page crash ───────────
        # Wrapping in try/except ensures one bad page can never kill the loop
        # and leave pages 1-29 with no data when page 30 fails.
        try:
            total_p     = sum(r["passed"] for r in row_results)
            total_f     = sum(r["failed"] for r in row_results)
            total_steps = sum(r["total"]  for r in row_results)
            status      = "VALIDATED" if total_f == 0 and total_p > 0 else "FAILED_MAX"
            db.update_page_status(session_id, page_name, status)

            step_output = "\n".join(
                f"Step {s.get('step', i+1)}: {'PASS' if s.get('success') else 'FAIL'}"
                f" — {s.get('message', '')[:80]}"
                for row in row_results for i, s in enumerate(row.get("steps", []))
            )
            db.save_test_result(session_id, page_name, pg_idx + 1,
                                total_p, total_f, 0, step_output)
            db.save_best_code(session_id, page_name, total_p, total_steps, "", "", "")

            terminal_log(session_id, "AgentOrchestrator",
                         f"  Checkpoint [{pg_idx+1}/{len(page_goals)}] {page_name}: "
                         f"{total_p}P/{total_f}F saved",
                         level="INFO", page=page_name)
        except Exception as _cp_err:
            terminal_log(session_id, "AgentOrchestrator",
                         f"  Checkpoint save failed for {page_name}: {_cp_err}",
                         level="WARN", page=page_name)

        # Phase 10: de-duplicate and save defects
        try:
            unique_defects = deduplicate(page_defects)
            all_defects.extend(unique_defects)
            if unique_defects:
                _save_defects(session_id, page_name, unique_defects, to_report_dict)
        except Exception:
            pass

        try:
            if total_f == 0 and total_p > 0:
                emit(session_id, "page_validated", {
                    "agent": "AgentOrchestrator", "page": page_name,
                    "msg":   f"✅ {page_name} — all {total_p} steps passed",
                    "req_summary": bv.req_graph.summary(),
                })
            else:
                emit(session_id, "page_failed", {
                    "agent":       "AgentOrchestrator", "page": page_name,
                    "msg":         f"⚠ {page_name} — {total_f} step(s) failed",
                    "defects":     len(unique_defects),
                    "req_summary": bv.req_graph.summary(),
                    "completed_so_far": pg_idx + 1,
                    "total_pages":      len(page_goals),
                })
                try:
                    _run_defect_analysis(session_id, page_name,
                                         start_url, row_results, config)
                except Exception:
                    pass
        except Exception:
            pass

    # Save screenshot manifest after all pages complete
    try:
        sm.save_manifest()
        terminal_log(session_id, "AgentOrchestrator",
                     f"Screenshots saved → {sm.base_path}", level="INFO")
    except Exception:
        pass

    # Save video manifest if recording was enabled
    if video_dir:
        try:
            import glob as _glob, json as _json
            videos = _glob.glob(f"{video_dir}/**/*.webm", recursive=True)
            manifest_path = f"{video_dir}/video_manifest.json"
            with open(manifest_path, "w", encoding="utf-8") as _f:
                _json.dump({"session_id": session_id, "videos": videos}, _f, indent=2)
            terminal_log(session_id, "AgentOrchestrator",
                         f"Videos saved → {video_dir} ({len(videos)} file(s))", level="INFO")
        except Exception:
            pass


# ── Enterprise Step Execution ─────────────────────────────────────────────────

def _run_steps_enterprise(
    page, steps, ctx, test_data, session_id, page_name,
    row_idx, analyze_fn, execute_fn, kg, bv,
    console_msgs, network_events, sm=None,
) -> Dict:
    """
    Execute all plan steps with full Phase 4-10 integration per step:
      - Phase 4: KG-ranked locators passed to executor
      - Phase 5: SelfHealer on failure
      - Phase 7: Smart wait between steps
      - Phase 8: Business validation after key steps
      - Phase 10: Defect intelligence on persistent failures
    """
    from agents.agentic.wait_agent       import wait_for_stability
    from agents.agentic.self_healer      import heal
    from agents.agentic.defect_intelligence import analyze as _defect_analyze
    from agents.agentic.executor import set_flow_context as _set_flow_ctx

    page_type    = ctx.get("page_type", "unknown")
    step_results: List[Dict] = []
    page_defects: List       = []
    passed = failed = 0
    # Tracks completed steps with outcomes for LLM disambiguation context
    _completed_with_outcomes: List[Dict] = []

    for step_idx, step in enumerate(steps):
        action = step.get("action", "")
        target = step.get("target", "")
        step_n = step.get("step", 0)

        # ── Disambiguation context: tell executor where we are in the flow ──
        # Provides previous steps + outcomes, current step, and upcoming steps
        # so the LLM can make intent-aware element selection decisions.
        try:
            _set_flow_ctx(
                completed=_completed_with_outcomes,
                current={
                    "action":         action,
                    "target":         target,
                    "expected_after": step.get("expected_after", ""),
                },
                upcoming=[
                    {
                        "action":         s.get("action", ""),
                        "target":         s.get("target", ""),
                        "expected_after": s.get("expected_after", ""),
                    }
                    for s in steps[step_idx + 1: step_idx + 4]
                ],
            )
        except Exception:
            pass

        # Phase 4: inject KG best selectors hint into step
        if target:
            best = kg.best_selectors(page_type, target)
            if best:
                step = {**step, "_kg_hints": [b[0] for b in best[:3]]}

        # Screenshot BEFORE — only for actions that trigger visible page changes
        _do_shot = sm is not None and sm.should_capture(action)
        shot_before = sm.before(page, step_n, target) if _do_shot else ""

        # Execute
        res = execute_fn(page, step, ctx, test_data, session_id, page_name)
        res["step"]   = step_n
        res["action"] = action
        res["target"] = target

        # Record completed step with outcome for disambiguation context
        _completed_with_outcomes.append({
            "action":         action,
            "target":         target,
            "expected_after": step.get("expected_after", ""),
            "outcome":        "passed" if res.get("success") else "failed",
            "result":         res.get("message", ""),
        })

        # Screenshot AFTER — capture result state
        shot_after = sm.after(page, step_n, target) if _do_shot else ""
        if shot_before:
            res["screenshot_before"] = shot_before
        if shot_after:
            res["screenshot_after"] = shot_after

        if res["success"]:
            passed += 1
            if target:
                kg.record_success(page_type, target,
                                  res.get("_selector", target),
                                  res.get("_strategy", "unknown"))

            # Tab switch: executor returned a new page reference
            if res.get("_new_page") is not None:
                page = res["_new_page"]
                terminal_log(session_id, "AgentOrchestrator",
                             f"    ↔ Tab/window switched — now on: {page.url[:80]}",
                             level="INFO", page=page_name)

            # Phase 7: wait between steps
            wait_for_stability(page, session_id, page_name, timeout=5000,
                               check_network=False, check_animations=False)
            try:
                ctx = analyze_fn(page, session_id, page_name, take_screenshot=False)
                page_type = ctx.get("page_type", page_type)
            except Exception:
                pass

        else:
            # Phase 5: Self-healing cascade
            # Skip healing when failure is from expected_after validation — the action
            # itself completed successfully; re-running it won't change the outcome and
            # can cause harmful side-effects (e.g. re-clicking a button behind a modal).
            if res.get("_skip_heal"):
                failed += 1
                terminal_log(session_id, "AgentOrchestrator",
                             f"    ⚠ Step {step_n} expected_after not met — skipping heal "
                             f"(action executed; outcome validation failed)",
                             level="WARN", page=page_name)
                step_results.append(res)
                try:
                    page_defects.append(_defect_analyze(
                        session_id, page_name, res,
                        page, None, network_events, console_msgs,
                        trace_path=None, kg=kg, bv=bv, heal_stages=0,
                    ))
                except Exception:
                    pass
                # Re-analyze even on skip_heal — the action executed and may have
                # changed page state (e.g. opened a modal). Without this, the next
                # step won't have modal_active=True in its ctx.
                try:
                    ctx = analyze_fn(page, session_id, page_name, take_screenshot=False)
                    page_type = ctx.get("page_type", page_type)
                except Exception:
                    pass
                continue

            ax_snap = None
            try:
                ax_snap = page.accessibility.snapshot()
            except Exception:
                pass

            heal_result = heal(
                page, target or action, action, page_type,
                kg=kg, session_id=session_id, page_name=page_name,
            )

            if heal_result.success:
                # Re-execute with healed locator
                healed_step = {**step, "_healed_locator": heal_result.locator,
                               "_healed_selector": heal_result.selector}
                res2 = execute_fn(page, healed_step, ctx, test_data, session_id, page_name)
                if res2["success"]:
                    res  = {**res2, "step": step_n, "action": action, "target": target,
                            "_heal_stage": heal_result.stage}
                    passed += 1
                    if target:
                        kg.record_success(page_type, target,
                                          heal_result.selector, heal_result.strategy)
                    terminal_log(session_id, "AgentOrchestrator",
                                 f"    ↻ Step {step_n} healed via Stage {heal_result.stage}",
                                 level="SUCCESS", page=page_name)
                    # Capture after-shot for healed step (before-shot was already taken)
                    if _do_shot and not shot_after:
                        healed_after = sm.after(page, step_n, target) if sm else ""
                        if healed_after:
                            res["screenshot_after"] = healed_after
                    try:
                        wait_for_stability(page, session_id, page_name, timeout=5000,
                                           check_network=False, check_animations=False)
                        ctx = analyze_fn(page, session_id, page_name, take_screenshot=False)
                        page_type = ctx.get("page_type", page_type)
                    except Exception:
                        pass
                else:
                    failed += 1
                    if target:
                        kg.record_failure(page_type, target,
                                          heal_result.selector, heal_result.strategy)
                    # Phase 10: Defect intelligence
                    defect = _defect_analyze(
                        session_id, page_name, res,
                        page, ax_snap, network_events, console_msgs,
                        trace_path=None, kg=kg, bv=bv,
                        heal_stages=heal_result.stage,
                    )
                    page_defects.append(defect)

            elif heal_result.error and heal_result.error.startswith("need_navigation:"):
                # Phase 5 Stage 3: graph navigation hint
                needed_type = heal_result.error.split(":")[1]
                terminal_log(session_id, "AgentOrchestrator",
                             f"    Stage3 hint: navigate to {needed_type}",
                             level="WARN", page=page_name)
                failed += 1
                if target:
                    kg.record_failure(page_type, target, target, "direct")
                defect = _defect_analyze(
                    session_id, page_name, res,
                    page, ax_snap, network_events, console_msgs,
                    trace_path=None, kg=kg, bv=bv, heal_stages=3,
                )
                page_defects.append(defect)
            else:
                failed += 1
                if target:
                    kg.record_failure(page_type, target, target, "direct")
                # Phase 10: Defect intelligence
                defect = _defect_analyze(
                    session_id, page_name, res,
                    page, ax_snap, network_events, console_msgs,
                    trace_path=None, kg=kg, bv=bv, heal_stages=5,
                )
                page_defects.append(defect)

        step_results.append(res)

        # Phase 8: validate business state after verify-type steps
        if action in ("verify", "assert", "check") and bv:
            try:
                bv.validate_page_state(page, page_type, page_name)
            except Exception:
                pass

    return {
        "row_idx":  row_idx,
        "test_data": test_data,
        "steps":    step_results,
        "passed":   passed,
        "failed":   failed,
        "total":    len(steps),
        "success":  failed == 0,
        "defects":  page_defects,
    }


# ── Popup Intelligence (Phase 6) ──────────────────────────────────────────────

def _clear_popups(page: Any, session_id: str, page_name: str, kg) -> None:
    """
    Phase 6: Clear popups.
    Order: (1) cookie/consent banners, (2) KG-learned selectors, (3) popup_manager.
    """
    # ── (1) Auto-dismiss cookie banners and on-load entry ads ──────────────
    try:
        from agents.agentic.dynamic_handler import auto_dismiss_banners
        dismissed = auto_dismiss_banners(page, session_id, page_name)
        if dismissed:
            terminal_log(session_id, "AgentOrchestrator",
                         f"  ✓ Auto-dismissed {dismissed} banner(s)",
                         level="INFO", page=page_name)
    except Exception:
        pass

    # ── (2) KG-learned selectors ────────────────────────────────────────────
    learned = kg.learned_popup_selectors() if kg else []
    for selector, popup_type in learned:
        try:
            loc = page.locator(selector)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.click(timeout=2000)
                terminal_log(session_id, "AgentOrchestrator",
                             f"  ✓ Dismissed learned popup ({popup_type}) via '{selector}'",
                             level="INFO", page=page_name)
                kg.record_popup_dismissed(popup_type, selector)
                page.wait_for_timeout(300)
        except Exception:
            pass

    # ── (3) Fallback to popup_manager ───────────────────────────────────────
    try:
        from popup_manager import handle_page_popups
        handle_page_popups(page, session_id=session_id, page_name=page_name)
    except Exception:
        pass


# ── Helpers ───────────────────────────────────────────────────────────────────

def _domain(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url or "")
    return m.group(1).lower() if m else "unknown"


def _extract_signatures(dom: dict) -> List[str]:
    """Extract element signatures from DOM evidence dict for fingerprinting."""
    sigs = []
    for key in ("inputs", "buttons", "links", "landmarks"):
        items = dom.get(key, [])
        if isinstance(items, list):
            for item in items[:10]:
                if isinstance(item, dict):
                    sig = item.get("id") or item.get("name") or item.get("text", "")[:30]
                    if sig:
                        sigs.append(f"{key}:{sig}")
                elif isinstance(item, str):
                    sigs.append(f"{key}:{item[:30]}")
    return sigs


def _save_defects(session_id: str, page_name: str,
                  defects, to_report_dict_fn) -> None:
    """Save defect reports to DB (best-effort)."""
    try:
        for defect in defects:
            db.save_agentic_defect(session_id, page_name, defect)
        terminal_log(session_id, "AgentOrchestrator",
                     f"[{page_name}] Saved {len(defects)} defect(s) to DB",
                     level="INFO", page=page_name)
    except Exception as e:
        terminal_log(session_id, "AgentOrchestrator",
                     f"  _save_defects error: {e}", level="DEBUG")


_TD_VALIDATE_SYSTEM = """You are a test data quality agent for UI automation.

You will receive:
- test_data: the key→value dict that will be substituted into form fields
- steps: the planned fill/select actions with their target field descriptions

Your job:
1. For each test_data key used in a fill step, check:
   - Is the value the right TYPE for the field?  (number field → only digits; email → must have @; date → YYYY-MM-DD)
   - Is the value a REAL value or a variable/placeholder name?  ("age", "email", "firstName" are NOT real values)
   - Is the value non-empty?
2. If a value is wrong or empty, generate a correct replacement.
3. Return a JSON object with:
   {
     "corrected": {"key": "fixed_value", ...},   ← ALL keys, corrected if needed
     "issues":    ["description of what was wrong and what was fixed", ...]
   }

TYPE RULES:
- Target contains "age" / "year" / number-type indicator → value must be digits only ("28", "1990")
- Target contains "email" / "mail"                       → value must contain "@" and "."
- Target contains "salary" / "wage" / "price" / "cost"  → value must be digits ("50000")
- Target contains "phone" / "mobile" / "tel"             → digits / format ("+1-555-0123")
- Target contains "date" / "dob" / "born"                → "YYYY-MM-DD"
- Target contains "name"                                 → non-empty readable word (not a variable name)
- Target contains "department" / "role" / "category"     → real word like "Engineering"
- Target contains "email" → no spaces, has @, has domain

PLACEHOLDER DETECTION: a value IS a placeholder/variable name if it is a single word
matching or derived from the target field name (e.g., target="Age" value="age",
target="First Name" value="firstName"). Replace it with realistic data.

Output ONLY the JSON. No markdown fences."""


def _llm_validate_test_data(
    test_data: dict,
    steps: List[dict],
    page_name: str,
    session_id: str,
) -> dict:
    """Layer 2 — LLM validates and corrects test_data before execution.

    Returns a corrected copy of test_data. Logs any issues found.
    Falls back to the original dict if LLM is unavailable or fails.
    """
    if not test_data:
        return test_data

    try:
        from llm import call_llm, strip_fences, HAS_LLM
        import json as _json
        if not HAS_LLM:
            return test_data

        # Only include fill/type steps that actually use test_data keys
        fill_steps = [
            {"target": s.get("target", ""), "key": _placeholder_key(s.get("value", ""))}
            for s in steps
            if s.get("action") in ("fill", "type", "select", "select_custom")
            and _placeholder_key(s.get("value", ""))
            and _placeholder_key(s.get("value", "")) in test_data
        ]
        if not fill_steps:
            return test_data

        prompt = (
            f"PAGE: {page_name}\n\n"
            f"test_data:\n{_json.dumps(test_data, indent=2)}\n\n"
            f"fill steps (target → placeholder key):\n"
            + "\n".join(f'  - target="{s["target"]}" key={s["key"]}' for s in fill_steps)
            + "\n\nValidate and correct. Return corrected JSON."
        )

        raw = call_llm(prompt, system=_TD_VALIDATE_SYSTEM,
                       session_id=session_id, agent="TestDataValidator",
                       page=page_name, max_tokens=600)
        raw = strip_fences(raw)
        m = re.search(r'\{.*\}', raw, re.DOTALL)
        if not m:
            return test_data

        result = _json.loads(m.group())
        corrected = result.get("corrected") or {}
        issues    = result.get("issues") or []

        if issues:
            for issue in issues:
                terminal_log(session_id, "TestDataValidator",
                             f"  ⚠ {issue}", level="WARN", page=page_name)

        if corrected:
            terminal_log(session_id, "TestDataValidator",
                         f"  ✓ Validated test_data: {len(corrected)} keys checked"
                         + (f", {len(issues)} issue(s) corrected" if issues else " — all OK"),
                         level="SUCCESS" if not issues else "WARN", page=page_name)
            # Merge: only update keys that exist in the original test_data
            merged = dict(test_data)
            for k, v in corrected.items():
                if k in merged and v:
                    merged[k] = str(v)
            return merged

    except Exception as exc:
        terminal_log(session_id, "TestDataValidator",
                     f"  Validation skipped ({exc})", level="DEBUG", page=page_name)

    return test_data


def _placeholder_key(value: str) -> str:
    """Extract placeholder key name from '{key}' token, or empty string."""
    if not value:
        return ""
    m = re.match(r'^\{(\w+)\}$', value.strip())
    return m.group(1) if m else ""


def _run_defect_analysis(
    session_id: str, page_name: str, base_url: str,
    row_results: List[Dict], config: dict,
) -> None:
    """Build synthetic pytest-style output from failed steps and run DefectAnalyst."""
    try:
        failed_steps = [
            s for row in row_results
            for s in row.get("steps", [])
            if not s.get("success")
        ]
        if not failed_steps:
            return
        lines: List[str] = []
        for s in failed_steps:
            fn = "test_" + re.sub(r"\W+", "_", (s.get("target") or s.get("action","step"))[:25])
            lines.append(f"FAILED test_agent.py::{fn}")
            lines.append(f"E   {s.get('error_type','AssertionError')}: "
                         f"{s.get('error','Step failed')[:200]}")
        fake_output = "\n".join(lines)
        from agents.defect_analyst import classify_and_report
        classify_and_report(session_id, page_name, base_url,
                            fake_output, config, attempt=1)
    except Exception as e:
        terminal_log(session_id, "AgentOrchestrator",
                     f"  DefectAnalyst error: {e}", level="DEBUG")


# ── Config normalisation ──────────────────────────────────────────────────────

def _normalize_goals(config: dict, start_url: str) -> List[Dict]:
    """
    Convert any config format into a list of goal dicts.
    Supports:
      A) config.goal  = "Login and verify dashboard"
      B) config.goals = ["Login", "Create order"]
      C) config.pages = [{name, steps, url_pattern, test_data}]
    """
    goal_str = config.get("goal") or config.get("goals")
    if isinstance(goal_str, str) and goal_str.strip():
        td = config.get("test_data") or config.get("credentials") or {}
        return [{
            "name": "Goal", "goal": goal_str, "url": start_url,
            "url_pattern": "", "test_data": td,
            "test_data_rows": _expand_td(td),
        }]

    if isinstance(goal_str, list) and goal_str and isinstance(goal_str[0], str):
        td = config.get("test_data") or config.get("credentials") or {}
        return [{
            "name": f"Goal{i+1}", "goal": g, "url": start_url,
            "url_pattern": "", "test_data": td,
            "test_data_rows": _expand_td(td),
        } for i, g in enumerate(goal_str)]

    pages = config.get("pages") or []
    if isinstance(pages, list) and pages and isinstance(pages[0], dict):
        result = []
        for pg in pages:
            steps_list = pg.get("steps") or []
            pre_planned = None  # type: Optional[List[Dict]]
            if steps_list and isinstance(steps_list[0], dict):
                # FlowPlan step dicts: {action, target, value, expected_after}
                # Build a readable goal string for logging/planning context
                parts = []
                for s in steps_list:
                    action = s.get("action", "click")
                    target = s.get("target", "")
                    value  = s.get("value", "")
                    part   = f"{action} {target}"
                    if value and not str(value).startswith("{"):
                        part += f" → {value}"
                    parts.append(part.strip())
                goal = "; ".join(filter(None, parts)) or pg.get("name", "Test page")
                # Preserve numbered steps so the planner is bypassed at runtime
                pre_planned = [
                    {**s, "step": idx + 1} for idx, s in enumerate(steps_list)
                ]
            else:
                goal = "; ".join(steps_list) if steps_list else pg.get("name", "Test page")

            url = _resolve_url(pg.get("url_pattern", ""), start_url)
            td  = pg.get("test_data") or {}

            # Linker steps run once after all scenarios — number them independently
            linker_raw = pg.get("linker_steps") or []
            post_linker = (
                [{**s, "step": idx + 1} for idx, s in enumerate(linker_raw)]
                if linker_raw else None
            )

            result.append({
                "name":              pg.get("name", f"Page{len(result)+1}"),
                "goal":              goal,
                "url":               url,
                "url_pattern":       pg.get("url_pattern", ""),
                "test_data":         td,
                "test_data_rows":    _expand_td(td),
                "pre_planned_steps": pre_planned,
                "post_linker_steps": post_linker,
                "node_type":         pg.get("node_type", "page"),
                "continue_flow":     pg.get("continue_flow", False),
                # Pass through user-defined scenarios and test-data overrides
                "custom_scenarios":  pg.get("custom_scenarios") or [],
                "custom_test_data":  pg.get("custom_test_data") or {},
            })
        return result

    return []


def _resolve_url(pattern: str, start_url: str) -> str:
    if not pattern:
        return start_url
    if pattern.startswith("http"):
        return pattern
    return start_url.rstrip("/") + "/" + pattern.lstrip("/")


def _expand_td(td: dict) -> List[Dict]:
    """Expand test data dict into rows if any value is a list."""
    if not td:
        return [{}]
    if not any(isinstance(v, list) for v in td.values()):
        return [td]
    n = max(len(v) for v in td.values() if isinstance(v, list))
    return [{k: (v[i] if isinstance(v, list) and i < len(v) else v)
             for k, v in td.items()} for i in range(n)]
