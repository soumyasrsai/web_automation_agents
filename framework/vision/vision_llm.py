"""Vision LLM layer: ask Claude to analyse a screenshot and return action coordinates."""
from __future__ import annotations
import json
from typing import Optional, Dict, Any, List, Tuple

from framework.utils.logger import get_logger

log = get_logger("agentui.vision_llm")

_SYSTEM_PROMPT = """You are an expert UI automation agent with computer vision capabilities.
You analyse screenshots of desktop, web, SAP, and other applications.
You must return structured JSON — never plain text.

For element location requests, return:
{
  "found": true/false,
  "x": <center_x_pixel>,
  "y": <center_y_pixel>,
  "width": <approximate_width>,
  "height": <approximate_height>,
  "confidence": 0.0-1.0,
  "control_type": "button|input|checkbox|dropdown|link|text|other",
  "action_recommendation": "click|type|select|check|hover",
  "reasoning": "brief explanation"
}

For verification requests, return:
{
  "success": true/false,
  "confidence": 0.0-1.0,
  "observation": "what you see",
  "next_suggestion": "optional"
}
"""


def locate_element(
    screenshot_path: str,
    target: str,
    action: str = "click",
    context: str = "",
    model: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Ask the vision LLM to locate 'target' in the screenshot.
    Returns a dict with x, y, confidence, etc., or None if not found.
    """
    from framework.utils.llm import call_llm, _vision_model

    user = (
        f"Find this UI element in the screenshot: '{target}'\n"
        f"Intended action: {action}\n"
    )
    if context:
        user += f"Context: {context}\n"

    try:
        raw = call_llm(
            system=_SYSTEM_PROMPT,
            user=user,
            image_paths=[screenshot_path],
            json_response=True,
            max_tokens=512,
            temperature=0.0,
            model=_vision_model(model),
        )
        result = json.loads(raw)
        if result.get("found") and result.get("confidence", 0) >= 0.6:
            return result
        return None
    except Exception as e:
        log.warning(f"Vision LLM locate_element failed: {e}")
        return None


def verify_action(
    before_path: str,
    after_path: str,
    action_description: str,
    expected_outcome: str = "",
) -> Dict[str, Any]:
    """
    Compare before/after screenshots to verify an action succeeded.
    Returns {success, confidence, observation, next_suggestion}.
    """
    from framework.utils.llm import call_llm, _vision_model

    user = (
        f"I performed this action: {action_description}\n"
        f"Expected outcome: {expected_outcome}\n"
        f"First image = BEFORE, Second image = AFTER.\n"
        "Did the action succeed? Return JSON verification result."
    )
    try:
        raw = call_llm(
            system=_SYSTEM_PROMPT,
            user=user,
            image_paths=[before_path, after_path],
            json_response=True,
            max_tokens=512,
            temperature=0.0,
            model=_vision_model(),
        )
        return json.loads(raw)
    except Exception as e:
        log.warning(f"Vision LLM verify_action failed: {e}")
        return {"success": False, "confidence": 0.0, "observation": str(e)}


def plan_next_action(
    screenshot_path: str,
    goal: str,
    completed_steps: List[str],
    available_actions: List[str],
    current_url: str = "",
) -> Dict[str, Any]:
    """
    Given the current screen, goal, and history — what should the agent do next?
    Returns {action, target, value, reasoning, confidence}.
    """
    from framework.utils.llm import call_llm, _vision_model

    system = (
        "You are an AI automation planner. Look at the current screenshot, understand the goal, "
        "and return the SINGLE next action to take. Return JSON:\n"
        '{"action": "click|type|select|navigate|scroll|wait|done", '
        '"target": "element description", '
        '"value": "text to type or option to select (empty if N/A)", '
        '"reasoning": "why this step", '
        '"confidence": 0.0-1.0}\n\n'
        "CRITICAL RULES:\n"
        "- Only return action='done' when the goal is FULLY achieved AND the current URL/page confirms it.\n"
        "- If you just clicked a login/submit button, do NOT say done immediately — wait to see if the "
        "page navigated successfully (the current URL should reflect the expected post-action page).\n"
        "- The 'current_url' in the prompt tells you exactly which page the browser is on right now. "
        "Use it to verify navigation succeeded before marking done."
    )
    history = "\n".join(f"  - {s}" for s in completed_steps[-8:])  # last 8 steps
    url_line = f"Current browser URL: {current_url}\n\n" if current_url else ""
    user = (
        f"Goal: {goal}\n\n"
        f"{url_line}"
        f"Recent steps completed:\n{history}\n\n"
        f"Available actions: {', '.join(available_actions)}\n\n"
        "What is the next single action to take to progress toward the goal?"
    )
    try:
        raw = call_llm(
            system=system,
            user=user,
            image_paths=[screenshot_path],
            json_response=True,
            max_tokens=512,
            temperature=0.0,
            model=_vision_model(),
        )
        return json.loads(raw)
    except Exception as e:
        log.error(f"Vision LLM plan_next_action failed: {e}")
        return {"action": "human", "target": "", "value": "", "reasoning": str(e), "confidence": 0.0}


def detect_app_type(screenshot_path: str) -> Dict[str, Any]:
    """
    Look at a screenshot and identify what type of app is visible.
    Returns {app_type, app_name, page_title, confidence}.
    """
    from framework.utils.llm import call_llm, _vision_model

    system = (
        "You are a UI analysis expert. Identify what application is shown in the screenshot. "
        "Return JSON: {\"app_type\": \"browser|desktop|sap|excel|word|email|terminal|citrix|other\", "
        "\"app_name\": \"specific app name\", \"page_title\": \"window/page title\", "
        "\"confidence\": 0.0-1.0, \"notes\": \"any relevant observations\"}"
    )
    try:
        raw = call_llm(
            system=system,
            user="What application is shown in this screenshot? Identify app type, name, and page title.",
            image_paths=[screenshot_path],
            json_response=True,
            max_tokens=256,
            temperature=0.0,
            model=_vision_model(),
        )
        return json.loads(raw)
    except Exception as e:
        log.warning(f"App type detection failed: {e}")
        return {"app_type": "unknown", "app_name": "", "page_title": "", "confidence": 0.0}


def locate_element_dual_obs(
    screenshot_path: str,
    target: str,
    action: str = "click",
    dom_snapshot: str = "",
    page_url: str = "",
    goal: str = "",
    model: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Dual-observation element grounding — UFO²/SeeAct-V inspired approach.

    Combines:
    1. Screenshot  — what a human sees (visual context)
    2. DOM/A11Y snapshot — semantic structure (roles, labels, hierarchy)
    3. Goal + page URL — task context ("why are we clicking this?")

    This mirrors how a human automation engineer finds an element:
    they look at the screen AND know the page structure, then act.

    In addition to the standard locate_element() schema, also returns:
      "suggested_selector": optional CSS selector inferred from DOM context
    """
    from framework.utils.llm import call_llm

    _DUAL_OBS_SYSTEM = _SYSTEM_PROMPT.rstrip() + """

When page accessibility structure is provided, use it as semantic context to
confirm your visual identification.  If you can infer a reliable CSS selector
from the accessibility structure, add it as:
  "suggested_selector": "#id or .class or [attribute=value]"
Otherwise set "suggested_selector" to "".
"""

    user = (
        f"Find this UI element in the screenshot: '{target}'\n"
        f"Intended action: {action}\n"
    )
    if page_url:
        user += f"Page URL: {page_url}\n"
    if goal:
        user += f"Task goal: {goal}\n"
    if dom_snapshot:
        user += (
            f"\nPage accessibility structure (semantic context):\n"
            f"{dom_snapshot}\n"
        )
    user += "\nReturn JSON element location result."

    from framework.utils.llm import _vision_model
    try:
        raw = call_llm(
            system=_DUAL_OBS_SYSTEM,
            user=user,
            image_paths=[screenshot_path],
            json_response=True,
            max_tokens=768,
            temperature=0.0,
            model=_vision_model(model),
        )
        result = json.loads(raw)
        if result.get("found") and result.get("confidence", 0) >= 0.5:
            return result
        return None
    except Exception as e:
        log.warning(f"Vision LLM dual-obs locate failed: {e}")
        return None


def extract_data_from_screen(
    screenshot_path: str,
    fields: List[str],
) -> Dict[str, Any]:
    """
    Extract specific data fields from a screenshot using vision LLM.
    Returns a dict mapping field names to extracted values.
    """
    from framework.utils.llm import call_llm, _vision_model

    fields_str = "\n".join(f"- {f}" for f in fields)
    system = (
        "You are a data extraction expert. Extract the requested fields from the screenshot. "
        "Return JSON with field names as keys and extracted values as strings. "
        "Use null for fields not found. Be precise."
    )
    user = f"Extract these fields from the screenshot:\n{fields_str}"
    try:
        raw = call_llm(
            system=system,
            user=user,
            image_paths=[screenshot_path],
            json_response=True,
            max_tokens=1024,
            temperature=0.0,
            model=_vision_model(),
        )
        return json.loads(raw)
    except Exception as e:
        log.warning(f"Data extraction failed: {e}")
        return {f: None for f in fields}
