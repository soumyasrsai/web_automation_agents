"""
graph.py — LangGraph StateGraph Definition

Full graph topology (with ReviewAgent added between code_gen and run_tests):

  START → grand_planner → dom_scan → task_classify → test_data → code_gen → review_code
                ↑                                                      ↑           |
                |          [all pass / max attempts]          [critical violations] |
                └── next_page ◄──────────────────────────────  (max 2 retries)    |
                         |          [failures remain]                              ↓
                         |                                                     run_tests
                       report              debug_inject → critic → patch ──►(validates patch)
                                                                   ↑              |
                                                                   └──────────────┘

Nodes:
  grand_planner   — build DSA graph+tree, persist pages, find resume point
  dom_scan        — StepNavigator + DOM sweep + LocatorOptimizer + LiveVerifier
  task_classify   — TaskClassifier + SubTaskPlanner (atomic step decomposition)
  test_data       — 8-scenario test data generation
  code_gen        — POM + tests (syntax validated) + conftest (pytest-playwright safe)
  review_code     — ReviewAgent: rule book validation before first test run [NEW]
  run_tests       — pytest with screenshots on failure
  debug_inject    — debug print injection
  critic          — full-context failure analysis + rule book context injection
  patch           — targeted fix + PatchValidator gate (Rule H3) [ENHANCED]
  next_page       — advance page index, reset per-page state
  report          — HTML report generation
"""
from __future__ import annotations

try:
    from langgraph.graph import StateGraph, END
    from langgraph.checkpoint.memory import MemorySaver
    _LANGGRAPH_OK = True
except ImportError:
    _LANGGRAPH_OK = False

from state import PipelineState
from nodes import (
    node_grand_planner, node_dom_scan, node_task_classify,
    node_test_data, node_code_gen, node_review_code,
    node_run_tests, node_debug_inject, node_critic, node_patch,
    node_next_page, node_report,
    route_after_tests, route_after_next_page, route_after_review,
)


def build_graph():
    """Build and compile the LangGraph StateGraph."""
    if not _LANGGRAPH_OK:
        raise ImportError("langgraph not installed. Run: pip install langgraph")

    builder = StateGraph(PipelineState)

    # ── Register all nodes ─────────────────────────────────────────────────────
    builder.add_node("grand_planner",  node_grand_planner)
    builder.add_node("dom_scan",       node_dom_scan)
    builder.add_node("task_classify",  node_task_classify)
    builder.add_node("test_data",      node_test_data)
    builder.add_node("code_gen",       node_code_gen)
    builder.add_node("review_code",    node_review_code)          # NEW
    builder.add_node("run_tests",      node_run_tests)
    builder.add_node("debug_inject",   node_debug_inject)
    builder.add_node("critic",         node_critic)
    builder.add_node("patch",          node_patch)
    builder.add_node("next_page",      node_next_page)
    builder.add_node("report",         node_report)

    # ── Linear forward flow ───────────────────────────────────────────────────
    builder.set_entry_point("grand_planner")
    builder.add_edge("grand_planner", "dom_scan")
    builder.add_edge("dom_scan",      "task_classify")
    builder.add_edge("task_classify", "test_data")
    builder.add_edge("test_data",     "code_gen")
    builder.add_edge("code_gen",      "review_code")              # NEW: code_gen → review

    # ── Conditional: after review_code ───────────────────────────────────────
    # approved / max attempts → run_tests; critical violations → code_gen (retry)
    builder.add_conditional_edges(
        "review_code",
        route_after_review,
        {
            "run_tests": "run_tests",
            "code_gen":  "code_gen",
        }
    )

    # ── Conditional: after run_tests ─────────────────────────────────────────
    builder.add_conditional_edges(
        "run_tests",
        route_after_tests,
        {
            "next_page":    "next_page",
            "debug_inject": "debug_inject",
        }
    )

    # ── Self-healing loop (patch now includes PatchValidator gate) ─────────────
    builder.add_edge("debug_inject", "critic")
    builder.add_edge("critic",       "patch")
    builder.add_edge("patch",        "run_tests")

    # ── Conditional: after next_page ─────────────────────────────────────────
    builder.add_conditional_edges(
        "next_page",
        route_after_next_page,
        {
            "dom_scan": "dom_scan",
            "report":   "report",
        }
    )

    builder.add_edge("report", END)

    checkpointer = MemorySaver()
    return builder.compile(checkpointer=checkpointer)


_compiled_graph = None


def get_graph():
    """Return the compiled graph singleton (built once per process)."""
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_graph()
    return _compiled_graph
