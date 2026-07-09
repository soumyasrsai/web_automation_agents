"""Node: parse the goal and optionally detect app type from input data."""
from __future__ import annotations
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.node.goal_parser")

_APP_KEYWORDS = {
    "browser": ["web", "browser", "chrome", "firefox", "url", "http", "website", "portal"],
    "sap": ["sap", "s/4", "t-code", "transaction", "fb60", "va01", "mm01"],
    "excel": ["excel", "spreadsheet", ".xlsx", ".xls", "workbook"],
    "word": ["word", "docx", ".doc", "document", "template"],
    "email": ["email", "outlook", "imap", "inbox", "mail"],
    "pdf": ["pdf", "invoice", "scan", "ocr", "document extract"],
    "database": ["sql", "database", "query", "db", "table"],
    "api": ["api", "rest", "http", "endpoint", "json", "webhook"],
    "file": ["file", "folder", "directory", "copy", "move", "zip"],
    "terminal": ["terminal", "mainframe", "ssh", "3270", "unix"],
    "sharepoint": ["sharepoint", "site_url", "document library", "sp list"],
    "m365": ["m365", "teams", "onedrive", "outlook calendar", "office 365"],
    "doc_understanding": ["classify document", "redact", "doc understanding", "contract extract"],
}


def _detect_app_type(goal: str, config: dict, input_data: dict | None = None) -> str:
    if "app_type" in config:
        return config["app_type"]
    # WorkflowExecutor puts the page's declared app type into input_data
    # (merged_input["app_type"]), not config — check it before falling back
    # to keyword-sniffing the synthesized goal text, which has no coverage
    # at all for sharepoint/m365/doc_understanding without the buckets above.
    if input_data and "app_type" in input_data:
        return input_data["app_type"]
    goal_lower = goal.lower()
    for app_type, keywords in _APP_KEYWORDS.items():
        if any(kw in goal_lower for kw in keywords):
            return app_type
    return "desktop"


def goal_parser_node(state: AgentState) -> AgentState:
    goal = state.get("goal", "")
    config = state.get("config", {})
    input_data = state.get("input_data", {})

    app_type = _detect_app_type(goal, config, input_data)
    log.info(f"Goal parsed: app_type={app_type}", task_id=state.get("task_id"))

    return {
        **state,
        "app_type": app_type,
        "app_name": config.get("app_name", ""),
        "app_path": config.get("app_path", ""),
        "route_signal": "",
        "last_error": "",
    }
