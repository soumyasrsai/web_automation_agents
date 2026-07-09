"""
LangGraph StateGraph — the master orchestration graph.

Nodes:
  goal_parser → app_detector → planner → screen_observer →
  element_finder (alias: screen_observer loop) → executor → verifier
  → conditional: next_step | heal | done | human
  → self_healer → conditional: retry | replan | human
  → human_escalator → kg_updater → reporter → END
"""
from __future__ import annotations
import asyncio
from typing import Any, Dict, List

from langgraph.graph import StateGraph, END

from framework.core.state import AgentState, make_initial_state
from framework.orchestrator.routing import route_after_verify, route_after_heal
from framework.orchestrator.nodes.goal_parser import goal_parser_node
from framework.orchestrator.nodes.planner import planner_node
from framework.orchestrator.nodes.screen_observer import screen_observer_node
from framework.orchestrator.nodes.executor import executor_node
from framework.orchestrator.nodes.verifier import verifier_node
from framework.orchestrator.nodes.kg_updater import kg_updater_node
from framework.orchestrator.nodes.reporter import reporter_node
from framework.orchestrator.nodes.human_escalator import human_escalator_node
from framework.orchestrator.nodes.dynamic_replanner import dynamic_replanner_node
from framework.healing.self_healer import self_healer_node
from framework.utils.logger import get_logger

log = get_logger("agentui.graph")


def build_agent_graph() -> Any:
    """Build and compile the LangGraph StateGraph."""
    graph = StateGraph(AgentState)

    # ── Register all nodes ─────────────────────────────────────────────────
    graph.add_node("goal_parser",       goal_parser_node)
    graph.add_node("planner",           planner_node)
    graph.add_node("screen_observer",   screen_observer_node)
    graph.add_node("executor",          executor_node)
    graph.add_node("verifier",          verifier_node)
    graph.add_node("self_healer",       self_healer_node)
    graph.add_node("dynamic_replanner", dynamic_replanner_node)
    graph.add_node("human_escalator",   human_escalator_node)
    graph.add_node("kg_updater",        kg_updater_node)
    graph.add_node("reporter",          reporter_node)

    # ── Entry point ────────────────────────────────────────────────────────
    graph.set_entry_point("goal_parser")

    # ── Linear edges ──────────────────────────────────────────────────────
    graph.add_edge("goal_parser",     "planner")
    graph.add_edge("planner",         "screen_observer")
    graph.add_edge("screen_observer", "executor")
    graph.add_edge("executor",        "verifier")

    # ── Conditional: after verifier ────────────────────────────────────────
    graph.add_conditional_edges(
        "verifier",
        route_after_verify,
        {
            "next_step": "screen_observer",
            "heal":      "self_healer",
            "done":      "kg_updater",
            "human":     "human_escalator",
        },
    )

    # ── Conditional: after self-healer ─────────────────────────────────────
    graph.add_conditional_edges(
        "self_healer",
        route_after_heal,
        {
            "retry":          "executor",
            "replan":         "planner",
            "dynamic_replan": "dynamic_replanner",
            "human":          "human_escalator",
        },
    )

    # ── Dynamic re-planner: success → executor, failure → human ─────────────
    graph.add_conditional_edges(
        "dynamic_replanner",
        lambda s: s.get("route_signal", "executor"),
        {
            "executor": "executor",
            "human":    "human_escalator",
        },
    )

    # ── After human escalation ─────────────────────────────────────────────
    graph.add_conditional_edges(
        "human_escalator",
        lambda s: s.get("route_signal", "retry"),
        {
            "retry":      "executor",
            "next_step":  "screen_observer",
            "done":       "kg_updater",
        },
    )

    # ── Terminal edges ─────────────────────────────────────────────────────
    graph.add_edge("kg_updater", "reporter")
    graph.add_edge("reporter",   END)

    return graph.compile()


# ── Module-level compiled graph (singleton) ────────────────────────────────

_compiled_graph = None


def get_graph():
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_agent_graph()
    return _compiled_graph


# ── High-level run functions ───────────────────────────────────────────────

def run_task(
    goal: str,
    input_data: Optional[Dict[str, Any]] = None,
    config: Optional[Dict[str, Any]] = None,
    task_id: Optional[str] = None,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Synchronously run a task and return the final report."""
    import uuid
    tid = task_id or str(uuid.uuid4())
    initial_state = make_initial_state(
        task_id=tid,
        goal=goal,
        input_data=input_data,
        config=config,
        run_id=run_id or "",
    )
    graph = get_graph()
    final_state = graph.invoke(initial_state)
    return final_state.get("report", {})


async def arun_task(
    goal: str,
    input_data: Optional[Dict[str, Any]] = None,
    config: Optional[Dict[str, Any]] = None,
    task_id: Optional[str] = None,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Async version of run_task."""
    import uuid
    tid = task_id or str(uuid.uuid4())
    initial_state = make_initial_state(
        task_id=tid,
        goal=goal,
        input_data=input_data,
        config=config,
        run_id=run_id or "",
    )
    graph = get_graph()
    final_state = await graph.ainvoke(initial_state)
    return final_state.get("report", {})


async def run_parallel_tasks(
    tasks: List[Dict[str, Any]],
    max_workers: int = 10,
) -> List[Dict[str, Any]]:
    """
    Run N tasks in parallel.

    Each task dict: {goal, input_data, config, task_id (optional)}
    Returns list of report dicts.
    """
    semaphore = asyncio.Semaphore(max_workers)

    async def worker(task_def: Dict[str, Any], idx: int) -> Dict[str, Any]:
        async with semaphore:
            return await arun_task(
                goal=task_def.get("goal", ""),
                input_data=task_def.get("input_data"),
                config=task_def.get("config"),
                task_id=task_def.get("task_id"),
            )

    results = await asyncio.gather(
        *[worker(t, i) for i, t in enumerate(tasks)],
        return_exceptions=True,
    )

    return [
        r if not isinstance(r, Exception) else {"error": str(r), "status": "error"}
        for r in results
    ]


from typing import Optional  # noqa: E402 (needed at module level)
