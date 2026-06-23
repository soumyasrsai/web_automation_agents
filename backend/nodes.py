"""
nodes.py — LangGraph Node Functions
Each node reads from PipelineState, calls the appropriate agent, and returns
a partial state update dict. All heavy data (locators, code, results) is
persisted in SQLite; the graph state carries only control-flow information.

Graph flow:
  grand_planner → dom_scan → test_data → code_gen → review_code → run_tests
      ↓ [all pass / max attempts]   ↑ [critical violations]  ↓ [failures remain]
  next_page ←────────────────────────────────── debug_inject → critic → patch
      ↓ [more pages]  ↓ [done]                                   ↑ [loop back]
  dom_scan         report

ReviewAgent (new):
  - Runs after code_gen, before first test run
  - Static checks: CSS-unsafe IDs, missing verify_loaded, wrong fixture, etc.
  - LLM semantic checks: state-transition assertions, method contract
  - Critical violations → code_gen retries with violation context (max MAX_REVIEW_ATTEMPTS)
  - Healing loop: validate_patch() gate applied before every PatchAgent write
"""
from __future__ import annotations
import os
from typing import Any, Dict
from dotenv import load_dotenv

load_dotenv()

import database as db
from logger import emit, terminal_log, print_divider, print_tree as _print_tree_node
from dsa import build_agent_tree, build_page_graph
from llm import HAS_LLM

import agents.dom_analyst      as _dom
import agents.task_classifier  as _tc
import agents.test_data_agent  as _tda
import agents.code_agent       as _ca
import agents.reviewer         as _reviewer
import agents.runner           as _runner
import agents.critic           as _critic
import agents.patch            as _patch
import agents.report           as _report

MAX_HEALING_ATTEMPTS = int(os.environ.get("MAX_HEALING_ATTEMPTS", 6))
MAX_REVIEW_ATTEMPTS  = int(os.environ.get("MAX_REVIEW_ATTEMPTS", 2))
HEADLESS = os.environ.get("HEADLESS", "true").lower() == "true"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _current_page_cfg(state: dict) -> dict:
    idx = state.get("current_page_index", 0)
    order = state.get("execution_order", [])           # topologically sorted names
    pages = state["config"].get("pages", [])
    page_map = {p["name"]: p for p in pages}
    if idx < len(order):
        return page_map.get(order[idx], {})
    return {}


def _resolve_url(state: dict, page_cfg: dict) -> str:
    start = state["config"].get("start_url", "")
    url = page_cfg.get("url_pattern", "") or ""
    if url and not url.startswith("http"):
        url = start.rstrip("/") + "/" + url.lstrip("/")
    return url or start


# ── Node: GrandPlanner ────────────────────────────────────────────────────────

def node_grand_planner(state: dict) -> dict:
    """Build PageDependencyGraph + AgentTree. Persist pages to DB."""
    session_id = state["session_id"]
    config = state["config"]
    pages = config.get("pages", [])

    emit(session_id, "agent_start", {
        "agent": "GrandPlanner",
        "msg": f"╔══ GrandPlanner starting — {len(pages)} pages ══╗",
    })

    # Build DSA structures
    graph = build_page_graph(pages)
    exec_order = graph.get_execution_order()
    graph_desc = graph.describe()
    cycle = graph.has_cycle()

    emit(session_id, "graph_built", {
        "agent": "GrandPlanner",
        "msg": f"◈ PageDependencyGraph — {len(pages)} vertices | cycle={cycle}",
        "graph_description": graph_desc,
        "execution_order": [p["name"] for p in exec_order],
    })
    terminal_log(session_id, "GrandPlanner", graph_desc, level="GRAPH")

    if cycle:
        emit(session_id, "warn", {
            "agent": "GrandPlanner",
            "msg": "⚠ Cycle detected — falling back to insertion order",
        })

    agent_tree = build_agent_tree(pages)
    tree_dict  = agent_tree.to_dict()
    emit(session_id, "tree_built", {
        "agent": "GrandPlanner",
        "msg": f"🌳 AgentTree built — depth={agent_tree.depth()} | nodes={agent_tree.node_count()}",
        "tree": tree_dict,
    })
    _print_tree_node(session_id, agent_tree)

    # Persist page flow to DB
    for i, page in enumerate(exec_order):
        db.upsert_page(session_id, i, page["name"], page.get("url_pattern",""), page.get("steps",[]))

    # Check resume point
    resume_idx, resume_name = db.get_resume_point(session_id)
    start_idx = resume_idx if resume_idx is not None else 0

    if resume_idx and resume_idx > 0:
        emit(session_id, "resume_info", {
            "agent": "GrandPlanner",
            "msg": f"⏩ Resuming from page {resume_idx+1} ({resume_name}) — skipping {resume_idx} validated pages",
        })

    emit(session_id, "grand_plan_done", {
        "agent": "GrandPlanner",
        "msg": f"╚══ GrandPlanner complete — {len(pages)} pages committed to DB ══╝",
        "page_names": [p["name"] for p in exec_order],
    })

    return {
        "execution_order": [p["name"] for p in exec_order],
        "current_page_index": start_idx,
        "page_graph_desc": graph_desc,
        "agent_tree_dict": tree_dict,
        "pipeline_status": "RUNNING",
        "llm_active": HAS_LLM,
        "healing_attempt": 0,
        "best_passed": 0,
        "no_progress_counter": 0,
        "pom_code": "", "test_code": "", "conftest_code": "",
        "last_passed": 0, "last_failed": 0, "last_skipped": 0,
        "last_test_output": "", "critic_analysis": "",
    }


# ── Node: DOM Scan ────────────────────────────────────────────────────────────

def node_dom_scan(state: dict) -> dict:
    session_id = state["session_id"]
    page_cfg   = _current_page_cfg(state)
    page_name  = page_cfg.get("name", "Page")
    url        = _resolve_url(state, page_cfg)
    steps      = page_cfg.get("steps", [])

    print_divider(session_id, f"PAGE: {page_name}")
    emit(session_id, "page_start", {
        "agent": "PagePlanner", "page": page_name,
        "msg": f"▶ Starting {page_name} → {url}",
    })

    # Skip if already past DOM scan stage
    records = db.get_pages(session_id)
    current_status = next((r["status"] for r in records if r["page_name"] == page_name), "PENDING")

    credentials         = state["config"].get("credentials", {})
    current_page_index  = state.get("current_page_index", 0)
    all_pages           = state["config"].get("pages", [])
    if current_status == "PENDING":
        _dom.run(session_id, page_name, url, steps, headless=HEADLESS,
                 credentials=credentials,
                 prior_pages=all_pages[:current_page_index],
                 page_index=current_page_index)
    else:
        emit(session_id, "skip", {
            "agent": "DOMAnalyst", "page": page_name,
            "msg": f"↩ DOM already scanned (status={current_status}) — loaded from DB",
        })

    return {}


# ── Node: Task Classify ───────────────────────────────────────────────────────

def node_task_classify(state: dict) -> dict:
    """
    TaskClassifier + SubTaskPlanner:
    Reads user steps + DOM locators, decomposes vague steps into atomic
    locator-specific sub-steps. Updates page_flow.steps_json in DB.
    Returns enriched_steps in state so downstream nodes use them.
    """
    session_id = state["session_id"]
    page_cfg   = _current_page_cfg(state)
    page_name  = page_cfg.get("name", "Page")
    steps      = page_cfg.get("steps", [])
    locators   = db.get_locators(session_id, page_name)

    enriched = _tc.run(session_id, page_name, steps, locators)
    return {"enriched_steps": enriched}


# ── Node: Test Data ───────────────────────────────────────────────────────────

def node_test_data(state: dict) -> dict:
    session_id     = state["session_id"]
    page_cfg       = _current_page_cfg(state)
    page_name      = page_cfg.get("name", "Page")
    steps          = state.get("enriched_steps") or page_cfg.get("steps", [])
    locators       = db.get_locators(session_id, page_name)
    user_test_data = page_cfg.get("test_data") or {}   # seeds happy_path values

    records = db.get_pages(session_id)
    current_status = next((r["status"] for r in records if r["page_name"] == page_name), "PENDING")

    if current_status == "DOM_SCANNED":
        _tda.run(session_id, page_name, steps, locators, user_test_data)
    else:
        emit(session_id, "skip", {
            "agent": "TestDataAgent", "page": page_name,
            "msg": f"↩ Test data already generated (status={current_status})",
        })

    return {}


# ── Node: Code Gen ────────────────────────────────────────────────────────────

def node_code_gen(state: dict) -> dict:
    session_id        = state["session_id"]
    page_cfg          = _current_page_cfg(state)
    page_name         = page_cfg.get("name", "Page")
    start_url         = state["config"].get("start_url", "")
    credentials       = state["config"].get("credentials", {})
    headless          = bool(state["config"].get("headless", True))
    record_video      = bool(state["config"].get("record_video", False))
    stealth           = bool(state["config"].get("stealth", False))
    custom_scen       = page_cfg.get("custom_scenarios") or []
    current_page_index = state.get("current_page_index", 0)

    # Resolve URL: prefer the actual URL that DOMAnalyst reached (saved in DB by
    # save_dom_meta). The in-memory config may have url_pattern="" (inherited),
    # which would collapse to start_url and make requires_auth=False for protected pages.
    url = _resolve_url(state, page_cfg)
    if current_page_index > 0:
        _pages_db = db.get_pages(session_id)
        _page_row = next((r for r in _pages_db if r["page_name"] == page_name), {})
        _db_url   = _page_row.get("url_pattern", "")
        if _db_url and _db_url.startswith("http"):
            url = _db_url  # Actual post-navigation URL from DOMAnalyst

    steps   = page_cfg.get("steps", [])
    locators = db.get_locators(session_id, page_name)

    records = db.get_pages(session_id)
    current_status = next((r["status"] for r in records if r["page_name"] == page_name), "PENDING")

    # Use enriched steps from TaskClassifier if available
    steps = state.get("enriched_steps") or steps

    all_pages_cfg = state["config"].get("pages", [])
    _run_opts = dict(
        headless=headless, record_video=record_video,
        stealth=stealth, custom_scenarios=custom_scen,
        start_url=start_url,
        page_index=current_page_index,
        prior_pages=all_pages_cfg[:current_page_index],
    )

    review_violations = state.get("review_violations", "")
    is_review_retry   = bool(review_violations)

    if current_status in ("DOM_SCANNED", "DATA_READY") or is_review_retry:
        # First-time generation OR re-generation after reviewer rejection.
        # Always call _ca.run() so the LLM sees fresh violations context.
        if is_review_retry:
            emit(session_id, "agent_start", {
                "agent": "CodeAgent", "page": page_name,
                "msg": "  ↺ Re-generating with reviewer violation context injected…",
            })
        pom, test, conftest = _ca.run(
            session_id, page_name, url, steps, locators, credentials,
            review_violations=review_violations,
            **_run_opts,
        )
    else:
        best = db.get_best_code(session_id, page_name)
        if best:
            pom, test, conftest = best.get("pom_code",""), best.get("test_code",""), best.get("conftest_code","")
            emit(session_id, "skip", {
                "agent": "CodeAgent", "page": page_name,
                "msg": "↩ Code loaded from DB (best snapshot)",
            })
        else:
            pom, test, conftest = _ca.run(
                session_id, page_name, url, steps, locators, credentials,
                **_run_opts,
            )

    return {
        "pom_code": pom, "test_code": test, "conftest_code": conftest,
        "healing_attempt": 0, "best_passed": 0,
        "no_progress_counter": 0, "critic_analysis": "",
        # Do NOT reset review_attempt here — node_review_code increments it
        # and route_after_review uses it to enforce MAX_REVIEW_ATTEMPTS.
        # Resetting here caused an infinite loop (always appeared as attempt=1/2).
        "review_violations": "",
    }


# ── Node: Review Code ─────────────────────────────────────────────────────────

def node_review_code(state: dict) -> dict:
    """
    ReviewAgent gate between CodeAgent and TestRunner.

    Validates generated POM + tests against the enterprise rule book.
    Critical violations → sends violation context back to code_gen (up to MAX_REVIEW_ATTEMPTS).
    Once approved (or max review attempts reached) → proceed to run_tests.
    """
    session_id  = state["session_id"]
    page_cfg    = _current_page_cfg(state)
    page_name   = page_cfg.get("name", "Page")
    locators    = db.get_locators(session_id, page_name)
    review_attempt = state.get("review_attempt", 0) + 1

    approved, violations, violation_ctx = _reviewer.run(
        session_id, page_name,
        state.get("pom_code", ""), state.get("test_code", ""),
        locators,
        use_llm=True,
    )

    # Persist violation summary for CodeAgent's next regeneration prompt
    db.update_page_status(session_id, page_name, "CODE_GENERATED")

    return {
        "review_attempt": review_attempt,
        "review_violations": violation_ctx,
        "review_approved": approved,
    }


def route_after_review(state: dict) -> str:
    """
    After review_code:
      - approved OR max attempts reached → run_tests
      - critical violations AND attempts remaining → code_gen (re-generate with context)
    """
    approved       = state.get("review_approved", True)
    review_attempt = state.get("review_attempt", 0)

    if approved or review_attempt >= MAX_REVIEW_ATTEMPTS:
        route = "run_tests"
    else:
        route = "code_gen"

    emit(state["session_id"], "route", {
        "agent": "LangGraph",
        "msg": (f"  ⇢ route_after_review: approved={approved} "
                f"attempt={review_attempt}/{MAX_REVIEW_ATTEMPTS} → {route}"),
        "next_node": route,
    })
    return route


# ── Node: Run Tests ───────────────────────────────────────────────────────────

def node_run_tests(state: dict) -> dict:
    session_id = state["session_id"]
    page_cfg   = _current_page_cfg(state)
    page_name  = page_cfg.get("name", "Page")
    attempt    = state.get("healing_attempt", 0) + 1

    emit(session_id, "healing_start" if attempt > 1 else "agent_start", {
        "agent": "TestRunner", "page": page_name,
        "msg": f"{'🔧 Healing attempt' if attempt>1 else '▶ First run'} #{attempt}",
        "attempt": attempt,
    })

    passed, failed, skipped, output = _runner.run_tests(session_id, page_name, attempt)

    best = max(state.get("best_passed", 0), passed)
    no_prog = state.get("no_progress_counter", 0)
    no_prog = 0 if passed > state.get("best_passed", 0) else no_prog + 1

    if passed > state.get("best_passed", 0):
        emit(session_id, "progress", {
            "agent": "TestRunner", "page": page_name,
            "msg": f"📈 Progress! {passed} passing (was {state.get('best_passed',0)}) — counter reset",
            "passed": passed,
        })

    # Save best code snapshot
    pom, test, conftest = state.get("pom_code",""), state.get("test_code",""), state.get("conftest_code","")
    db.save_best_code(session_id, page_name, passed, passed+failed+skipped, pom, test, conftest)

    return {
        "healing_attempt": attempt,
        "best_passed": best,
        "no_progress_counter": no_prog,
        "last_passed": passed, "last_failed": failed,
        "last_skipped": skipped, "last_test_output": output,
    }


# ── Node: Debug Inject ────────────────────────────────────────────────────────

def node_debug_inject(state: dict) -> dict:
    session_id = state["session_id"]
    page_cfg   = _current_page_cfg(state)
    page_name  = page_cfg.get("name", "Page")

    new_pom, new_test = _runner.debug_inject(
        session_id, page_name,
        state.get("pom_code", ""), state.get("test_code", "")
    )
    return {"pom_code": new_pom, "test_code": new_test}


# ── Node: Critic ──────────────────────────────────────────────────────────────

def node_critic(state: dict) -> dict:
    session_id = state["session_id"]
    page_cfg   = _current_page_cfg(state)
    page_name  = page_cfg.get("name", "Page")
    locators   = db.get_locators(session_id, page_name)

    analysis = _critic.run(
        session_id, page_name,
        state.get("pom_code",""), state.get("test_code",""),
        state.get("last_test_output",""), locators
    )
    return {"critic_analysis": analysis}


# ── Node: Patch ───────────────────────────────────────────────────────────────

def node_patch(state: dict) -> dict:
    session_id   = state["session_id"]
    page_cfg     = _current_page_cfg(state)
    page_name    = page_cfg.get("name", "Page")
    url          = _resolve_url(state, page_cfg)
    locators     = db.get_locators(session_id, page_name)
    original_pom = state.get("pom_code", "")

    new_pom, new_test = _patch.run(
        session_id, page_name, url,
        original_pom, state.get("test_code",""),
        state.get("critic_analysis",""),
        locators, state.get("conftest_code",""),
        state.get("review_violations","")
    )

    # Rule H3: validate patch before accepting it
    valid, patch_violations = _reviewer.validate_patch(
        session_id, page_name,
        original_pom, new_pom, new_test, locators,
    )
    if not valid:
        # Patch failed gate — keep original code and let next healing attempt try again
        terminal_log(session_id, "ReviewAgent",
                     f"  ⚠ Patch rejected by gate — keeping original POM for re-attempt",
                     level="WARN", page=page_name)
        emit(session_id, "warn", {
            "agent": "ReviewAgent", "page": page_name,
            "msg": "⚠ PatchValidator rejected patch — original POM preserved",
            "violations": [f"[{v.rule_id}] {v.detail[:80]}" for v in patch_violations],
        })
        # Return original pom_code so the next healing loop attempt starts fresh
        return {"pom_code": original_pom, "test_code": state.get("test_code", "")}

    return {"pom_code": new_pom, "test_code": new_test}


# ── Node: Next Page ───────────────────────────────────────────────────────────

def node_next_page(state: dict) -> dict:
    session_id = state["session_id"]
    page_cfg   = _current_page_cfg(state)
    page_name  = page_cfg.get("name", "Page")
    attempt    = state.get("healing_attempt", 0)
    best       = state.get("best_passed", 0)
    failed     = state.get("last_failed", 1)

    if failed == 0 and state.get("last_passed", 0) > 0:
        db.update_page_status(session_id, page_name, "VALIDATED")
        emit(session_id, "page_validated", {
            "agent": "PagePlanner", "page": page_name,
            "msg": f"✅ {page_name} VALIDATED — {state.get('last_passed',0)} tests passing",
            "passed": state.get("last_passed", 0),
        })
    else:
        db.update_page_status(session_id, page_name, "FAILED_MAX")
        emit(session_id, "page_failed", {
            "agent": "PagePlanner", "page": page_name,
            "msg": f"⚠ {page_name} hit max attempts ({attempt}). Best: {best} passing. Continuing.",
            "best_passed": best,
        })

    next_idx = state.get("current_page_index", 0) + 1
    return {
        "current_page_index": next_idx,
        "healing_attempt": 0, "best_passed": 0, "no_progress_counter": 0,
        "pom_code": "", "test_code": "", "conftest_code": "",
        "critic_analysis": "", "last_test_output": "",
        "last_passed": 0, "last_failed": 0, "last_skipped": 0,
        "enriched_steps": [],
        "review_attempt": 0, "review_violations": "", "review_approved": False,
    }


# ── Node: Report ──────────────────────────────────────────────────────────────

def node_report(state: dict) -> dict:
    session_id = state["session_id"]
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
    return {"pipeline_status": "COMPLETE", "report_path": report_path}


# ── Routing Functions ─────────────────────────────────────────────────────────

def route_after_tests(state: dict) -> str:
    """After run_tests: go to next_page if done, else heal."""
    passed  = state.get("last_passed", 0)
    failed  = state.get("last_failed", 0)
    skipped = state.get("last_skipped", 0)
    attempt = state.get("healing_attempt", 0)

    # Determine next node BEFORE emitting so log is accurate
    if failed == 0 and passed > 0:
        next_node = "next_page"
    elif attempt >= MAX_HEALING_ATTEMPTS:
        next_node = "next_page"
    else:
        next_node = "debug_inject"

    emit(state["session_id"], "route", {
        "agent": "LangGraph",
        "msg": (f"  ⇢ route_after_tests: passed={passed} failed={failed} "
                f"skipped={skipped} attempt={attempt}/{MAX_HEALING_ATTEMPTS} → {next_node}"),
        "next_node": next_node,
    })
    return next_node


def route_after_next_page(state: dict) -> str:
    """After next_page: go to dom_scan for next page, or report if all done."""
    idx   = state.get("current_page_index", 0)
    total = len(state.get("execution_order", []))
    route = "dom_scan" if idx < total else "report"
    emit(state["session_id"], "route", {
        "agent": "LangGraph",
        "msg": f"  ⇢ route_after_next_page: page {idx}/{total} → {route}",
        "next_node": route,
    })
    return route
