"""Node: capture the current screen and update state with parsed elements."""
from __future__ import annotations
import tempfile
from framework.core.state import AgentState
from framework.utils.logger import get_logger

log = get_logger("agentui.node.observer")


def screen_observer_node(state: AgentState) -> AgentState:
    app_type = state.get("app_type", "")
    config = state.get("config", {})

    screenshot_path = None
    parsed_elements = []
    uia_tree = {}
    page_title = state.get("page_title", "")
    page_url = state.get("page_url", "")

    try:
        if app_type == "browser":
            screenshot_path, page_title, page_url, parsed_elements = _observe_browser(state)
        else:
            screenshot_path, page_title = _observe_desktop(state)

        # NOTE: this node intentionally does NOT run OmniParser on every single
        # step's screenshot. It used to (unconditionally, for every step in the
        # element-to-element loop), but `parsed_elements` is never read by any
        # downstream node — executor.py's detection engine already calls
        # OmniParser itself, on demand, only when DOM/UIA misses for that one
        # element. Doing it again here was a wasted full-page vision-parse
        # round-trip before every single action (real cost when OmniParser is
        # slow/unreachable — exactly the silent per-step latency/failure risk
        # a traditional bot like UiPath avoids by only invoking computer vision
        # as a last resort, not on every activity, not before every one).
        #
        # `screen_changed` (used by verifier_node) is NOT computed here: this
        # node runs *before* executor_node in the per-step loop, so a diff
        # computed here would describe the previous step's effect, one step
        # out of phase with what verifier is checking. executor_node computes
        # it itself, immediately before/after running the action.

        log.debug(f"Screen observed: title='{page_title}'")
    except Exception as e:
        log.warning(f"Screen observer error: {e}")

    return {
        **state,
        "screenshot_path": screenshot_path,
        "parsed_elements": parsed_elements,
        "uia_tree": uia_tree,
        "page_title": page_title,
        "page_url": page_url,
        "route_signal": "",
    }


def _observe_browser(state: AgentState):
    config = state.get("config", {})
    page = config.get("_playwright_page")
    if not page:
        return None, "", "", []

    title = page.title()
    url = page.url
    screenshot_data = page.screenshot()

    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    tmp.write(screenshot_data)
    tmp.close()

    return tmp.name, title, url, []


def _observe_desktop(state: AgentState):
    from framework.vision.screen_capture import capture_full_screen, resize_for_llm
    import tempfile

    data = capture_full_screen()
    data = resize_for_llm(data)

    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    tmp.write(data)
    tmp.close()

    # Try to get window title via Win32
    title = ""
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
    except Exception:
        pass

    return tmp.name, title
