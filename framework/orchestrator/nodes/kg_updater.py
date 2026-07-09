"""Node: persist knowledge graph updates at end of session."""
from __future__ import annotations
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.node.kg_updater")


def kg_updater_node(state: AgentState) -> AgentState:
    app_name = state.get("app_name") or state.get("app_type", "default")
    completed = state.get("completed_steps", [])

    try:
        from framework.memory.knowledge_graph import KGRegistry
        kg = KGRegistry.get(app_name)
        page_url = state.get("page_url", "") or state.get("page_title", "")

        for step_result in completed:
            target = step_result.get("target", "")
            layer = step_result.get("detection_layer", "")
            success = step_result.get("success", False)
            if target and layer:
                if success:
                    kg.record_win(page_url, target, layer, "")
                else:
                    kg.record_loss(page_url, target, layer, "")

        log.info(f"KG updated for '{app_name}': {len(completed)} steps recorded")
    except Exception as e:
        log.warning(f"KG update failed: {e}")

    return {**state, "route_signal": ""}
