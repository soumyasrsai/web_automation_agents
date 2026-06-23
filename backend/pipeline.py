"""
pipeline.py — Pipeline Entry Point
Drop-in replacement for orchestrator.py. Exposes run_pipeline_async(),
subscribe(), unsubscribe(), HAS_LLM for app.py.

Runs the LangGraph compiled graph in a background thread per session.
Falls back to a direct sequential runner if langgraph is not installed.
"""
from __future__ import annotations
import json
import threading
import traceback
import time
from typing import Optional

from dotenv import load_dotenv
load_dotenv()

import database as db
from logger import emit, terminal_log, subscribe, unsubscribe, log_session_header
from llm import HAS_LLM

# Re-export for app.py compatibility
__all__ = ["run_pipeline_async", "run_single_page_async", "subscribe", "unsubscribe", "HAS_LLM"]


def run_pipeline_async(session_id: str, config: dict) -> None:
    """
    Start pipeline in a background thread.
    app.py calls this from the /api/run and /api/resume endpoints.
    """
    db.init_db()
    db.create_session(session_id, config.get("start_url", ""), config)

    # Write full session header NOW (synchronous, in the HTTP request thread)
    # so the log file is opened and populated before the background thread begins.
    # This ensures the log contains complete context from the very first moment.
    log_session_header(session_id, config)

    t = threading.Thread(
        target=_run_pipeline_thread,
        args=(session_id, config),
        daemon=True,
        name=f"pipeline-{session_id}"
    )
    t.start()


def run_single_page_async(session_id: str, page_name: str, overrides: dict = None) -> None:
    """
    Re-run the full pipeline for a single page within an existing session.

    Loads the original config from DB so the caller only needs to supply
    the session_id + page_name.  Optional `overrides` dict merges on top
    (e.g. {"headless": False, "record_video": True}).
    """
    session = db.get_session(session_id)
    if not session:
        raise ValueError(f"Session {session_id!r} not found")

    config = json.loads(session["input_json"])
    if overrides:
        config.update(overrides)

    # Reset the page so every agent step re-runs
    db.update_page_status(session_id, page_name, "PENDING")

    t = threading.Thread(
        target=_run_single_page_thread,
        args=(session_id, page_name, config),
        daemon=True,
        name=f"rerun-{session_id}-{page_name}",
    )
    t.start()


def _run_single_page_thread(session_id: str, page_name: str, config: dict) -> None:
    """Background thread: re-run pipeline for one page only."""
    import time as _time
    _t0 = _time.time()

    emit(session_id, "agent_start", {
        "agent": "system",
        "msg": f"♻ Re-running page: {page_name}",
        "page": page_name,
    })

    try:
        _rerun_single_page(session_id, page_name, config)
    except Exception:
        tb = traceback.format_exc()
        terminal_log(session_id, "system",
                     f"Page re-run crashed for {page_name}:\n{tb}", level="ERROR")
        emit(session_id, "error", {
            "agent": "system", "page": page_name,
            "msg": f"Re-run failed for {page_name} — see terminal",
            "error_type": "RerunCrash",
            "error_detail": tb[:1000],
        })
    finally:
        elapsed = _time.time() - _t0
        mins, secs = divmod(int(elapsed), 60)
        terminal_log(session_id, "system",
                     f"Page re-run complete: {page_name}  elapsed={mins}m{secs:02d}s",
                     level="INFO")


def _rerun_single_page(session_id: str, page_name: str, config: dict) -> None:
    """Execute every pipeline stage for a single named page."""
    import agents.dom_analyst     as _dom
    import agents.task_classifier as _tc
    import agents.test_data_agent as _tda
    import agents.code_agent      as _ca
    import agents.runner          as _runner
    import agents.critic          as _critic
    import agents.patch           as _patch
    import os

    MAX_ATTEMPTS = int(os.environ.get("MAX_HEALING_ATTEMPTS", 6))
    _headless_env = os.environ.get("HEADLESS", "true").lower() == "true"
    HEADLESS           = bool(config.get("headless",            _headless_env))
    RECORD_VIDEO       = bool(config.get("record_video",        False))
    E2E_ONLY           = bool(config.get("e2e_only",            False))
    STEALTH            = bool(config.get("stealth",             False))
    SELECTED_SCENARIOS = config.get("selected_scenarios",       None)

    start_url   = config.get("start_url", "")
    credentials = config.get("credentials", {})

    # Find the page config block that matches page_name
    pages    = config.get("pages", [])
    page_cfg = next((p for p in pages if p.get("name") == page_name), None)
    if page_cfg is None:
        # Page not found in config — build a minimal stub so agents can proceed
        page_cfg = {"name": page_name, "steps": [], "test_data": {}}

    url = page_cfg.get("url_pattern", "") or ""
    if url and not url.startswith("http"):
        url = start_url.rstrip("/") + "/" + url.lstrip("/")
    url = url or start_url
    steps = page_cfg.get("steps", [])

    # Derive page_index from execution order (needed for requires_auth detection)
    _all_pages = config.get("pages", [])
    _page_index = next((idx for idx, p in enumerate(_all_pages) if p.get("name") == page_name), 0)

    emit(session_id, "page_start", {
        "agent": "PagePlanner", "page": page_name,
        "msg": f"▶ Re-run: {page_name} → {url}",
    })

    # 1. DOM scan — replay all prior pages' steps to reach this page (real user flow)
    _dom.run(session_id, page_name, url, steps,
             headless=HEADLESS, credentials=credentials, stealth=STEALTH,
             prior_pages=_all_pages[:_page_index], page_index=_page_index)

    # Read actual URL from DB after DOM scan (DOMAnalyst saves it via save_dom_meta)
    if _page_index > 0:
        _pages_db_fresh = db.get_pages(session_id)
        _page_row = next((r for r in _pages_db_fresh if r["page_name"] == page_name), {})
        _db_url = _page_row.get("url_pattern", "")
        if _db_url and _db_url.startswith("http"):
            url = _db_url

    # 2. Task classify
    locators = db.get_locators(session_id, page_name)
    enriched = _tc.run(session_id, page_name, steps, locators)
    steps    = enriched or steps

    # 3. Test data
    locators       = db.get_locators(session_id, page_name)
    user_test_data = page_cfg.get("test_data") or {}
    _tda.run(
        session_id, page_name, steps, locators, user_test_data,
        e2e_only=E2E_ONLY, selected_scenarios=SELECTED_SCENARIOS,
        custom_scenarios=page_cfg.get("custom_scenarios") or [],
    )

    # 4. Code gen
    _run_opts = dict(
        headless=HEADLESS, record_video=RECORD_VIDEO,
        stealth=STEALTH,
        custom_scenarios=page_cfg.get("custom_scenarios") or [],
        start_url=start_url,
        page_index=_page_index,
        prior_pages=_all_pages[:_page_index],
    )
    locators = db.get_locators(session_id, page_name)
    pom, test, conftest = _ca.run(
        session_id, page_name, url, steps, locators, credentials, **_run_opts)

    # 5. Healing loop
    best_passed = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        passed, failed, skipped, output = _runner.run_tests(
            session_id, page_name, attempt,
            headless=HEADLESS, record_video=RECORD_VIDEO,
            e2e_only=E2E_ONLY, selected_scenarios=SELECTED_SCENARIOS,
        )
        if passed > best_passed:
            best_passed = passed
            db.save_best_code(session_id, page_name, passed,
                              passed + failed + skipped, pom, test, conftest)

        if failed == 0 and passed > 0:
            db.update_page_status(session_id, page_name, "VALIDATED")
            emit(session_id, "page_validated", {
                "agent": "PagePlanner", "page": page_name,
                "msg": f"✅ {page_name} VALIDATED after re-run — {passed} tests passing",
            })
            return

        if attempt >= MAX_ATTEMPTS:
            db.update_page_status(session_id, page_name, "FAILED_MAX")
            emit(session_id, "page_failed", {
                "agent": "PagePlanner", "page": page_name,
                "msg": f"⚠ {page_name} re-run hit max attempts. Best: {best_passed} passing.",
            })
            return

        pom, test = _runner.debug_inject(session_id, page_name, pom, test)
        analysis  = _critic.run(session_id, page_name, pom, test, output, locators)
        pom, test = _patch.run(session_id, page_name, url, pom, test,
                               analysis, locators, conftest)


def _run_pipeline_thread(session_id: str, config: dict) -> None:
    """Background thread: route to correct pipeline based on execution_mode."""
    import time as _time
    _t0   = _time.time()
    mode  = config.get("execution_mode", "traditional")

    emit(session_id, "agent_start", {
        "agent": "system",
        "msg":   f"⚙ Execution mode: {mode.upper()}",
        "mode":  mode,
    })

    _status = "COMPLETE"
    try:
        if mode == "agentic":
            _run_agentic(session_id, config)
        elif mode == "hybrid":
            _run_hybrid(session_id, config)
        else:
            _run_traditional(session_id, config)
    except Exception:
        tb = traceback.format_exc()
        _status = "FAILED"
        terminal_log(session_id, "system", f"Pipeline crashed:\n{tb}", level="ERROR")
        emit(session_id, "error", {
            "agent": "system",
            "msg":   "Pipeline crashed — see terminal for traceback",
            "error_type": "PipelineCrash",
            "error_detail": tb[:1000],
        })
        db.update_session_status(session_id, "FAILED")
    finally:
        elapsed = _time.time() - _t0
        mins, secs = divmod(int(elapsed), 60)
        terminal_log(
            session_id, "system",
            f"═══ SESSION END : {session_id}  status={_status}  "
            f"elapsed={mins}m{secs:02d}s ═══",
            level="INFO",
        )


def _run_traditional(session_id: str, config: dict) -> None:
    """Traditional LangGraph pipeline (or sequential fallback)."""
    try:
        _run_langgraph(session_id, config)
    except ImportError as e:
        terminal_log(session_id, "system",
                     f"⚠ langgraph not installed — sequential fallback ({e})",
                     level="WARN")
        emit(session_id, "warn", {
            "agent": "system",
            "msg": "⚠ langgraph not installed — using sequential fallback.",
        })
        _run_sequential_fallback(session_id, config)


def _run_agentic(session_id: str, config: dict) -> None:
    """Full Autonomous Agent pipeline."""
    from agents.agentic.orchestrator import run as _agent_run
    _agent_run(session_id, config)


def _run_hybrid(session_id: str, config: dict) -> None:
    """
    Hybrid mode:
      1. Run traditional pipeline first (existing POM + pytest approach).
      2. After each page, if it reaches FAILED_MAX, immediately switch to
         the Autonomous Agent for that page.
      3. Hybrid maximises coverage: structured tests where possible,
         autonomous recovery where traditional fails.
    """
    terminal_log(session_id, "system",
                 "⚡ Hybrid Mode: Traditional runs first — Agent recovers failures",
                 level="INFO")

    # Run traditional sequential (never langgraph — we need step-level control)
    _run_sequential_fallback(session_id, config, hybrid_fallback=True)


def _build_initial_state(session_id: str, config: dict) -> dict:
    """Build initial LangGraph state from session config."""
    return {
        # Identity
        "session_id":     session_id,
        "start_url":      config.get("start_url", ""),
        "credentials":    config.get("credentials", {}),
        "config":         config,
        "execution_mode": config.get("execution_mode", "traditional"),

        # DSA (populated by grand_planner node)
        "page_graph_desc": "",
        "agent_tree_dict": {},
        "execution_order": [],

        # Page iteration
        "current_page_index": 0,
        "current_page": None,
        "pages": {},
        "resume_from_index": 0,

        # Pipeline flags
        "llm_active": HAS_LLM,
        "pipeline_status": "STARTING",

        # Healing loop
        "healing_attempt": 0,
        "best_passed": 0,
        "no_progress_counter": 0,

        # Code artifacts
        "pom_code": "", "test_code": "", "conftest_code": "",

        # Test results
        "last_passed": 0, "last_failed": 0, "last_skipped": 0,
        "last_test_output": "", "critic_analysis": "",

        # TaskClassifier enriched steps (reset per page)
        "enriched_steps": [],

        # Routing + outputs
        "next_node": None,
        "report_path": None,
        "session_summary": None,
    }


def _run_langgraph(session_id: str, config: dict) -> None:
    """Run the pipeline using LangGraph StateGraph."""
    from graph import get_graph
    graph = get_graph()

    initial_state = _build_initial_state(session_id, config)
    thread_config = {"configurable": {"thread_id": session_id}}

    emit(session_id, "agent_start", {
        "agent": "system",
        "msg": f"🚀 LangGraph pipeline starting — session={session_id} | LLM={'Groq' if HAS_LLM else 'Stub'}",
    })

    for step in graph.stream(initial_state, config=thread_config):
        node_name = list(step.keys())[0] if step else "?"
        terminal_log(session_id, "LangGraph",
                     f"  ◉ step completed: {node_name}", level="STATE")


def _extract_domain(url: str) -> str:
    """Return a safe domain key from a URL (used as KG app_domain)."""
    import re as _re
    m = _re.search(r"https?://([^/]+)", url or "")
    return m.group(1) if m else "localhost"


def _infer_strategy(selector: str) -> str:
    """Heuristically classify a locator string to a strategy name."""
    s = selector.strip()
    if s.startswith("data-testid") or "testid" in s:
        return "data-testid"
    if s.startswith("[aria-label") or "aria-label" in s:
        return "aria-label"
    if s.startswith("[role=") or "aria-role" in s:
        return "aria-role-name"
    if s.startswith("#"):
        return "id"
    if s.startswith("//") or s.startswith("(//"):
        return "xpath"
    if "get_by_role" in s or "get_by_label" in s:
        return "aria-label"
    if "get_by_text" in s:
        return "text-exact"
    if "get_by_placeholder" in s:
        return "placeholder"
    if "[name=" in s:
        return "name"
    return "css"


def _kg_boost_dom_scores(session_id: str, page_name: str) -> None:
    """
    Re-score DOM locators using historical success rates from locator_history.
    Records with no history are unchanged (neutral 0.5 rate).
    Called after DOM scan so code-gen gets the most reliable locators first.
    """
    try:
        locators = db.get_locators(session_id, page_name)
        if not locators:
            return
        with db.get_conn() as conn:
            for loc in locators:
                rate = db.get_locator_success_rate(loc["locator"])
                if abs(rate - 0.5) < 0.01:
                    continue   # no meaningful history — skip
                # rate 0→factor 0.5 (penalise), rate 1→factor 1.5 (boost)
                factor    = 0.5 + rate
                new_score = max(1, min(200, round(loc["score"] * factor)))
                conn.execute(
                    "UPDATE dom_registry SET score=? "
                    "WHERE session_id=? AND page_name=? AND locator=?",
                    (new_score, session_id, page_name, loc["locator"]),
                )
    except Exception:
        pass


def _kg_record_page(kg, page_type: str, page_name: str, url: str,
                    session_id: str, elapsed_ms: float = 0.0) -> None:
    """
    Update the KG with a newly visited page + any locator scores that have
    accumulated in locator_history during this run.

    Only processes locators that have a net non-neutral success rate to avoid
    inflating scores on every reload.
    """
    try:
        kg.add_page(page_name, page_type, url)
        if elapsed_ms > 0:
            kg.record_load_time(page_type, elapsed_ms)

        # Sync locator success rates from locator_history → KG locator_scores
        locators = db.get_locators(session_id, page_name)
        for loc in locators:
            selector = loc["locator"]
            label    = loc.get("label", "")
            strategy = _infer_strategy(selector)
            rate     = db.get_locator_success_rate(selector)
            if rate > 0.5:
                kg.record_success(page_type, label, selector, strategy)
            elif rate < 0.5:
                kg.record_failure(page_type, label, selector, strategy)
    except Exception:
        pass


def _infer_page_type(page_name: str, url: str) -> str:
    """Heuristically map page name / URL to a BusinessValidator page_type key."""
    sig = (page_name + " " + url).lower()
    if any(k in sig for k in ("login", "signin", "sign_in", "log_in")):
        return "login_page"
    if any(k in sig for k in ("register", "signup", "sign_up", "create_account")):
        return "register_page"
    if any(k in sig for k in ("checkout", "payment", "billing", "cart")):
        return "checkout_page"
    if any(k in sig for k in ("dashboard", "overview", "home")):
        return "dashboard_page"
    if any(k in sig for k in ("profile", "account", "settings", "my_")):
        return "profile_page"
    if any(k in sig for k in ("search", "results", "find", "filter")):
        return "search_results_page"
    if any(k in sig for k in ("form", "contact", "apply", "submit")):
        return "form_page"
    return "unknown"


def _run_business_validation(
    session_id: str,
    page_name: str,
    url: str,
    steps: list,
    headless: bool,
    stealth: bool,
    validator,            # BusinessValidator instance
) -> None:
    """
    Open a short-lived Playwright session, navigate to `url`, and run
    BusinessValidator.validate_page_state() + validate_step_requirements().

    This runs AFTER pytest so it never blocks the main test execution.
    Failures are logged as warnings — they do not change page pass/fail status.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        terminal_log(session_id, "BusinessValidator",
                     "playwright not available — skipping business validation",
                     level="WARN", page=page_name)
        return

    page_type = _infer_page_type(page_name, url)
    terminal_log(session_id, "BusinessValidator",
                 f"  Running business validation for {page_name} ({page_type})…",
                 level="INFO", page=page_name)

    try:
        with sync_playwright() as pw:
            _launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
            if stealth:
                _launch_args += ["--disable-blink-features=AutomationControlled",
                                 "--disable-infobars"]
            browser = pw.chromium.launch(headless=headless, args=_launch_args)
            ctx = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ) if stealth else None,
            )
            if stealth:
                ctx.add_init_script(
                    "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
                )
            page = ctx.new_page()
            try:
                page.goto(url, timeout=20000, wait_until="domcontentloaded")
            except Exception as _nav_err:
                terminal_log(session_id, "BusinessValidator",
                             f"  Navigation failed: {_nav_err} — skipping",
                             level="WARN", page=page_name)
                browser.close()
                return

            validator.validate_page_state(page, page_type, page_name)
            validator.validate_step_requirements(page, page_name)
            browser.close()

    except Exception as exc:
        terminal_log(session_id, "BusinessValidator",
                     f"  Business validation error: {exc}",
                     level="WARN", page=page_name)


def _run_sequential_fallback(session_id: str, config: dict,
                              hybrid_fallback: bool = False) -> None:
    """
    Sequential pipeline (langgraph fallback or hybrid mode).
    When hybrid_fallback=True: after each page, if FAILED_MAX, run Agent for that page.
    """
    import agents.dom_analyst     as _dom
    import agents.task_classifier as _tc
    import agents.test_data_agent as _tda
    import agents.code_agent      as _ca
    import agents.runner          as _runner
    import agents.critic          as _critic
    import agents.patch           as _patch
    import agents.report          as _report
    from dsa import build_agent_tree, build_page_graph
    from logger import print_divider, print_tree
    import os

    MAX_ATTEMPTS = int(os.environ.get("MAX_HEALING_ATTEMPTS", 6))
    # Per-run headless flag: config takes precedence over the .env default so the
    # frontend's "Headed Browser" checkbox is respected without touching .env.
    _headless_env = os.environ.get("HEADLESS", "true").lower() == "true"
    HEADLESS = bool(config.get("headless", _headless_env))

    RECORD_VIDEO       = bool(config.get("record_video",      False))
    E2E_ONLY           = bool(config.get("e2e_only",          False))
    STEALTH            = bool(config.get("stealth",           False))
    SELECTED_SCENARIOS = config.get("selected_scenarios",     None)
    BUSINESS_VALIDATE  = bool(config.get("business_validate", True))

    pages       = config.get("pages", [])
    start_url   = config.get("start_url", "")
    credentials = config.get("credentials", {})
    graph       = build_page_graph(pages)
    exec_order  = graph.get_execution_order()
    agent_tree  = build_agent_tree(pages)

    # Business Validator — one instance for the whole session
    _bv = None
    if BUSINESS_VALIDATE:
        try:
            from agents.agentic.business_validator import BusinessValidator
            _bv = BusinessValidator(session_id)
        except Exception as _bv_err:
            terminal_log(session_id, "BusinessValidator",
                         f"⚠ BusinessValidator init failed: {_bv_err}",
                         level="WARN")

    # Knowledge Graph — load once per session; persist after every page
    _kg = None
    try:
        from agents.agentic.knowledge_graph import ApplicationKnowledgeGraph
        _kg_domain = _extract_domain(start_url)
        _kg = ApplicationKnowledgeGraph.load(_kg_domain)
        terminal_log(session_id, "KnowledgeGraph",
                     f"  KG loaded for domain={_kg_domain}: {_kg.summary()}",
                     level="INFO")
        emit(session_id, "kg_loaded", {
            "agent": "KnowledgeGraph",
            "msg":   f"Knowledge Graph loaded — {_kg.summary()}",
            "domain": _kg_domain,
        })
    except Exception as _kg_err:
        terminal_log(session_id, "KnowledgeGraph",
                     f"⚠ KG init failed: {_kg_err}",
                     level="WARN")

    emit(session_id, "agent_start", {
        "agent": "GrandPlanner",
        "msg": f"╔══ GrandPlanner (sequential) — {len(pages)} pages ══╗",
    })
    terminal_log(session_id, "GrandPlanner", graph.describe(), level="GRAPH")
    print_tree(session_id, agent_tree)
    emit(session_id, "grand_plan_done", {
        "agent": "GrandPlanner",
        "msg": f"╚══ {len(pages)} pages committed ══╝",
        "page_names": [p["name"] for p in exec_order],
    })

    for i, page in enumerate(exec_order):
        db.upsert_page(session_id, i, page["name"], page.get("url_pattern",""), page.get("steps",[]))

    resume_idx, _ = db.get_resume_point(session_id)
    start_idx = resume_idx if resume_idx is not None else 0

    for i, page_cfg in enumerate(exec_order):
        if i < start_idx:
            continue

        page_name = page_cfg["name"]
        url = page_cfg.get("url_pattern", "") or ""
        if url and not url.startswith("http"):
            url = start_url.rstrip("/") + "/" + url.lstrip("/")
        url = url or start_url
        steps = page_cfg.get("steps", [])

        print_divider(session_id, f"PAGE {i+1}/{len(exec_order)}: {page_name}")
        emit(session_id, "page_start", {
            "agent": "PagePlanner", "page": page_name,
            "msg": f"▶ Page {i+1}: {page_name} → {url}",
        })


        # Register page steps with BusinessValidator for requirement tracking
        if _bv is not None:
            try:
                _bv.register_steps(page_name, [str(s) for s in steps])
            except Exception:
                pass

        # 1. DOM scan
        records = db.get_pages(session_id)
        status = next((r["status"] for r in records if r["page_name"] == page_name), "PENDING")
        if status == "PENDING":
            _dom.run(session_id, page_name, url, steps, headless=HEADLESS,
                     credentials=credentials, stealth=STEALTH,
                     prior_pages=pages[:i], page_index=i)
            # Apply historical locator success rates to DOM scores immediately after scan
            if _kg is not None:
                n_boosted = _kg_boost_dom_scores(session_id, page_name)
                if n_boosted:
                    terminal_log(session_id, "KnowledgeGraph",
                                 f"  KG: boosted scores for {n_boosted} locators on {page_name}",
                                 level="INFO", page=page_name)

        # Read actual URL from DB — DOMAnalyst may have navigated to a different URL
        # (e.g., auto-login then redirect to /inventory.html) and saved it via save_dom_meta.
        # This is critical for pages with empty url_pattern (inherited): without this,
        # requires_auth would be False and tests would navigate to the login page instead.
        if i > 0:
            _pages_db_fresh = db.get_pages(session_id)
            _page_row = next((r for r in _pages_db_fresh if r["page_name"] == page_name), {})
            _db_url = _page_row.get("url_pattern", "")
            if _db_url and _db_url.startswith("http"):
                url = _db_url

        # 2. Task classify — decompose complex steps into atomic ones
        locators = db.get_locators(session_id, page_name)
        enriched_steps = _tc.run(session_id, page_name, steps, locators)
        steps = enriched_steps or steps  # fall back to original if classifier returns empty

        # 3. Test data
        records = db.get_pages(session_id)
        status = next((r["status"] for r in records if r["page_name"] == page_name), "PENDING")
        locators = db.get_locators(session_id, page_name)
        user_test_data = page_cfg.get("test_data") or {}
        if status == "DOM_SCANNED":
            _tda.run(
                session_id, page_name, steps, locators, user_test_data,
                e2e_only=E2E_ONLY, selected_scenarios=SELECTED_SCENARIOS,
                custom_scenarios=page_cfg.get("custom_scenarios") or [],
            )

        # 3. Code gen
        records = db.get_pages(session_id)
        status = next((r["status"] for r in records if r["page_name"] == page_name), "PENDING")
        _run_opts = dict(
            headless=HEADLESS, record_video=RECORD_VIDEO,
            stealth=STEALTH,
            custom_scenarios=page_cfg.get("custom_scenarios") or [],
            start_url=start_url,
            page_index=i,
            prior_pages=pages[:i],
        )
        if status in ("DOM_SCANNED", "DATA_READY"):
            pom, test, conftest = _ca.run(
                session_id, page_name, url, steps, locators, credentials, **_run_opts)
        else:
            best = db.get_best_code(session_id, page_name)
            if best:
                pom = best.get("pom_code", "")
                test = best.get("test_code", "")
                conftest = best.get("conftest_code", "")
            else:
                pom, test, conftest = _ca.run(
                    session_id, page_name, url, steps, locators, credentials, **_run_opts)

        # 4. Healing loop
        best_passed = 0
        for attempt in range(1, MAX_ATTEMPTS + 1):
            passed, failed, skipped, output = _runner.run_tests(
                session_id, page_name, attempt,
                headless=HEADLESS, record_video=RECORD_VIDEO,
                e2e_only=E2E_ONLY, selected_scenarios=SELECTED_SCENARIOS,
            )
            if passed > best_passed:
                best_passed = passed
                db.save_best_code(session_id, page_name, passed, passed+failed+skipped, pom, test, conftest)

            if failed == 0 and passed > 0:
                db.update_page_status(session_id, page_name, "VALIDATED")
                emit(session_id, "page_validated", {
                    "agent": "PagePlanner", "page": page_name,
                    "msg": f"✅ {page_name} VALIDATED — {passed} tests passing",
                })
                break

            if attempt >= MAX_ATTEMPTS:
                db.update_page_status(session_id, page_name, "FAILED_MAX")
                emit(session_id, "page_failed", {
                    "agent": "PagePlanner", "page": page_name,
                    "msg": f"⚠ {page_name} hit max attempts. Best: {best_passed} passing.",
                })
                # ── Hybrid fallback: switch to Agent for this page ─────────
                if hybrid_fallback:
                    emit(session_id, "agent_start", {
                        "agent": "AgentOrchestrator", "page": page_name,
                        "msg": (f"⚡ Hybrid: Traditional failed for {page_name} — "
                                f"switching to Autonomous Agent"),
                    })
                    try:
                        from agents.agentic.orchestrator import run as _agent_run
                        _agent_run(session_id, config, failed_pages=[page_name])
                    except Exception as _ae:
                        terminal_log(session_id, "AgentOrchestrator",
                                     f"Agent fallback error: {_ae}", level="ERROR",
                                     page=page_name)
                break

            # Heal
            pom, test = _runner.debug_inject(session_id, page_name, pom, test)
            analysis = _critic.run(session_id, page_name, pom, test, output, locators)
            pom, test = _patch.run(session_id, page_name, url, pom, test, analysis, locators, conftest)

        # 5. Business validation — runs once per page after healing loop completes
        if _bv is not None and url:
            import threading as _threading
            _bv_thread = _threading.Thread(
                target=_run_business_validation,
                args=(session_id, page_name, url, steps, HEADLESS, STEALTH, _bv),
                daemon=True,
                name=f"bv-{session_id}-{page_name}",
            )
            _bv_thread.start()
            _bv_thread.join(timeout=30)   # cap at 30 s — never blocks the main pipeline

        # 6. Update Knowledge Graph with this page's results
        if _kg is not None:
            _page_type = _infer_page_type(page_name, url)
            _kg_record_page(_kg, _page_type, page_name, url, session_id)
            try:
                _kg.save()
            except Exception:
                pass

    # Emit business validation summary before report
    if _bv is not None:
        try:
            bv_summary = _bv.requirement_summary()
            emit(session_id, "business_validation_summary", {
                "agent":   "BusinessValidator",
                "msg":     "Business & requirement validation complete",
                "summary": bv_summary,
            })
        except Exception:
            pass

    # Emit Knowledge Graph summary
    if _kg is not None:
        try:
            emit(session_id, "kg_summary", {
                "agent":  "KnowledgeGraph",
                "msg":    _kg.summary(),
                "domain": _kg.app_domain,
                "pages":  list(_kg._pages.keys()),
                "locator_count": len(_kg.locator_scores),
            })
        except Exception:
            pass

    # Report
    db.update_session_status(session_id, "COMPLETE")
    report_path = _report.run(session_id)
    summary = db.get_session_summary(session_id)
    emit(session_id, "pipeline_complete", {
        "agent": "ReportAgent",
        "msg": "🎉 Pipeline complete! All pages processed.",
        "session_id": session_id,
        "report": report_path,
        "summary": summary,
    })
