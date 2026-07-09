"""AgentState: the LangGraph state TypedDict that flows through every graph node."""
from __future__ import annotations
from typing import TypedDict, List, Dict, Optional, Any
from datetime import datetime


class StepResult(TypedDict):
    """Result of a single executed step."""
    step_index: int
    action: str
    target: str
    value: str
    success: bool
    detection_layer: str
    heal_stage: int
    duration_ms: int
    screenshot_path: str
    timestamp: str
    error: str


class PlanStep(TypedDict):
    """A single planned action step."""
    index: int
    action: str           # click | type | select | navigate | extract | wait | verify | ...
    target: str           # element name / selector / description
    value: str            # text to type, option to select, etc.
    app: str              # which app handles this step
    description: str      # human-readable description
    optional: bool        # if True: failure here does not abort the workflow
    timeout_ms: int       # step-specific timeout override (0 = use global default)
    verify_after: bool    # take screenshot and verify success after this step
    data_key: str         # if set: store extracted value in test_data[data_key]


class ErrorRecord(TypedDict):
    """A recorded error with full context."""
    step_index: int
    error_type: str
    message: str
    target: str
    detection_layers_tried: int
    heal_stages_tried: int
    screenshot_path: str
    timestamp: str
    resolved: bool
    resolution: str


class AgentState(TypedDict):
    """
    Complete state flowing through the LangGraph StateGraph.

    Every field is overwritten by whatever the latest node returns — including
    list fields below. Node functions are responsible for concatenating onto
    the existing list themselves (e.g. executor_node does
    `state.get("completed_steps", []) + [result]`) before returning it. These
    were previously declared `Annotated[List, operator.add]` to mark them as
    LangGraph reducer channels, but every node returns `{**state, ...}`, which
    resubmits the full (already-concatenated) list as that node's "delta" on
    every single hop — operator.add then added it to the existing list AGAIN,
    doubling completed_steps on every node transition (not just the ones that
    actually appended a step). Over a handful of steps this blew up
    exponentially (observed: a 5-step run reporting "18724/18724 steps OK"
    and kg_updater looping 9362 times, adding tens of seconds of dead time
    from redundant KG file rewrites). Plain (non-reducer) fields don't have
    this failure mode since LangGraph just overwrites them outright.
    """
    # ── Task identity ──────────────────────────────────────────────────────
    task_id: str
    session_id: str
    worker_id: int
    goal: str
    config: Dict[str, Any]

    # ── App routing ────────────────────────────────────────────────────────
    app_type: str           # browser / desktop / sap / email / excel / ...
    app_name: str
    app_path: str

    # ── Execution plan ─────────────────────────────────────────────────────
    plan: List[PlanStep]
    current_step_index: int
    total_steps: int

    # ── Step/error/result history (nodes append by returning a new list) ────
    completed_steps: List[StepResult]
    errors: List[ErrorRecord]
    results: List[Dict[str, Any]]

    # ── Screen state ───────────────────────────────────────────────────────
    screenshot_path: Optional[str]        # path to latest screenshot
    screenshot_base64: Optional[str]      # base64 for LLM vision calls
    parsed_elements: List[Dict[str, Any]] # OmniParser output
    uia_tree: Dict[str, Any]              # Windows UIA accessibility snapshot
    page_title: str
    page_url: str
    screen_changed: bool                  # diff result after last action

    # ── Data ───────────────────────────────────────────────────────────────
    input_data: Dict[str, Any]
    extracted_data: Dict[str, Any]
    credentials: Dict[str, str]           # fetched at runtime from vault

    # ── Self-healing ───────────────────────────────────────────────────────
    heal_attempts: int
    current_heal_stage: int
    last_error: str

    # ── Human-in-the-loop ──────────────────────────────────────────────────
    hitl_required: bool
    hitl_reason: str
    hitl_response: Optional[Dict[str, Any]]   # filled after human responds

    # ── Knowledge graph reference ──────────────────────────────────────────
    kg_snapshot: Dict[str, Any]           # copy of KG at session start; updated by kg_updater

    # ── Dynamic multi-tab navigation (nested child-tab loops) ───────────────
    tab_stack: List[Any]                  # parent Playwright pages pushed by open_in_child_tab
    loop_context: Dict[str, Any]          # current for_each_link progress: {index, total, data_key}
    run_id: str                           # output/runs/<run_id> this task's artifacts are written to

    # ── Routing signals (set by nodes, read by conditional edge functions) ─
    route_signal: str       # "next_step" | "heal" | "done" | "human" | "retry" | "replan"

    # ── Report ─────────────────────────────────────────────────────────────
    report: Optional[Dict[str, Any]]

    # ── Timestamps ─────────────────────────────────────────────────────────
    started_at: str
    finished_at: str


def make_initial_state(
    task_id: str,
    goal: str,
    input_data: Optional[Dict[str, Any]] = None,
    config: Optional[Dict[str, Any]] = None,
    session_id: str = "",
    worker_id: int = 0,
    run_id: str = "",
) -> AgentState:
    """Factory function that creates a properly initialized AgentState."""
    import uuid
    now = datetime.utcnow().isoformat()
    return AgentState(
        task_id=task_id,
        session_id=session_id or str(uuid.uuid4()),
        worker_id=worker_id,
        goal=goal,
        config=config or {},
        app_type="unknown",
        app_name="",
        app_path="",
        plan=[],
        current_step_index=0,
        total_steps=0,
        completed_steps=[],
        errors=[],
        results=[],
        screenshot_path=None,
        screenshot_base64=None,
        parsed_elements=[],
        uia_tree={},
        page_title="",
        page_url="",
        screen_changed=False,
        input_data=input_data or {},
        extracted_data={},
        credentials={},
        heal_attempts=0,
        current_heal_stage=0,
        last_error="",
        hitl_required=False,
        hitl_reason="",
        hitl_response=None,
        kg_snapshot={},
        tab_stack=[],
        loop_context={},
        run_id=run_id,
        route_signal="",
        report=None,
        started_at=now,
        finished_at="",
    )
