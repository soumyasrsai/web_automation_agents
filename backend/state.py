"""
core/state.py — LangGraph State Schema
Defines the shared TypedDict state that flows through every node in the graph.
All agents read from and write to this single state object.
"""
from __future__ import annotations
from typing import TypedDict, Optional, List, Dict, Any, Literal


PageStatus = Literal[
    "PENDING", "DOM_SCANNED", "DATA_READY",
    "CODE_GENERATED", "HEALING", "VALIDATED", "FAILED_MAX"
]

AgentStatus = Literal["idle", "running", "done", "failed", "skipped"]


class LocatorEntry(TypedDict):
    id: str
    label: str
    locator: str
    score: int
    type: str
    verified: int


class TestResult(TypedDict):
    passed: int
    failed: int
    skipped: int
    output: str
    attempt: int


class HealingRecord(TypedDict):
    attempt: int
    critic_analysis: str
    pom_changed: bool
    test_changed: bool


class PageState(TypedDict):
    """State for a single page in the pipeline."""
    name: str
    url: str
    steps: List[str]
    status: PageStatus
    locators: List[LocatorEntry]
    test_scenarios: Dict[str, Any]
    pom_code: str
    test_code: str
    conftest_code: str
    best_passed: int
    healing_attempt: int
    no_progress_counter: int
    healing_history: List[HealingRecord]
    last_test_result: Optional[TestResult]
    error: Optional[str]


class PipelineState(TypedDict):
    """
    Global LangGraph state passed between all nodes.
    Immutable by convention — each node returns a partial update dict.
    """
    # Session context
    session_id: str
    start_url: str
    credentials: Dict[str, str]
    config: Dict[str, Any]

    # Execution mode: "traditional" | "agentic" | "hybrid"
    execution_mode: str

    # DSA structures (serialized for state)
    page_graph_desc: str                # PageDependencyGraph description string
    agent_tree_dict: Dict[str, Any]     # AgentTree serialized to dict
    execution_order: List[str]          # Topologically sorted page names

    # Current page being processed
    current_page_index: int
    current_page: Optional[PageState]

    # All pages summary (keyed by page name)
    pages: Dict[str, PageState]

    # Pipeline-level flags
    llm_active: bool
    pipeline_status: Literal["STARTING", "RUNNING", "COMPLETE", "FAILED"]
    resume_from_index: int

    # Enriched steps from TaskClassifier (atomic decomposition of complex steps)
    enriched_steps: List[str]

    # Per-page healing loop state (flat, reset between pages)
    healing_attempt: int
    best_passed: int
    no_progress_counter: int

    # Code artifacts for current page (passed between code_gen/run/heal nodes)
    pom_code: str
    test_code: str
    conftest_code: str

    # Last test run results
    last_passed: int
    last_failed: int
    last_skipped: int
    last_test_output: str

    # Critic output (passed from critic → patch)
    critic_analysis: str

    # ReviewAgent output (passed from review_code → code_gen on violation)
    review_attempt: int          # how many review cycles have run for current page
    review_approved: bool        # True if last review passed
    review_violations: str       # violation context injected into CodeAgent re-generation

    # Routing decision for conditional edges
    next_node: Optional[str]

    # Final outputs
    report_path: Optional[str]
    session_summary: Optional[Dict[str, Any]]
