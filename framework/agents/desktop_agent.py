"""Desktop Agent: Windows UIA + PyAutoGUI for any native application."""
from __future__ import annotations
import time
from typing import Any, Dict, Optional, Tuple
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.desktop")


class DesktopAgent:
    """
    Universal Windows desktop automation agent.
    Uses UIA first (precise, reliable), falls back to PyAutoGUI coordinates.
    """

    def __init__(self, app_name: str = "", timeout_s: float = 10.0):
        self.app_name = app_name
        self.timeout_s = timeout_s

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "click":         self.click,
            "double_click":  self.double_click,
            "right_click":   self.right_click,
            "type":          self.type_text,
            "set_text":      self.set_text,
            "get_text":      self.get_text,
            "select":        self.select_item,
            "check":         self.check,
            "scroll":        self.scroll,
            "drag":          self.drag_to,
            "hotkey":        self.send_hotkey,
            "screenshot":    self.take_screenshot,
            "focus":         self.focus_element,
            "wait":          self.wait_for_element,
            "launch":        self.launch_app,
            "close":         self.close_app,
            "maximize":      lambda t, v: self._window_action("maximize"),
            "minimize":      lambda t, v: self._window_action("minimize"),
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown desktop action: {action}"}

    def click(self, target: str, button: str = "left") -> Dict[str, Any]:
        # Try UIA first
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                ctrl.click_input()
                return {"success": True, "layer": "uia"}
            except Exception:
                pass
        # Fallback: OmniParser + PyAutoGUI
        return self._vision_click(target)

    def double_click(self, target: str, _="") -> Dict[str, Any]:
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                ctrl.double_click_input()
                return {"success": True, "layer": "uia"}
            except Exception:
                pass
        return self._vision_click(target, double=True)

    def right_click(self, target: str, _="") -> Dict[str, Any]:
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                ctrl.right_click_input()
                return {"success": True, "layer": "uia"}
            except Exception:
                pass
        return self._vision_click(target, button="right")

    def type_text(self, target: str, text: str) -> Dict[str, Any]:
        if target:
            ctrl = self._find_uia(target)
            if ctrl:
                try:
                    ctrl.set_focus()
                    ctrl.type_keys(text, with_spaces=True)
                    return {"success": True, "layer": "uia"}
                except Exception:
                    pass
        # Fallback: focus then type
        try:
            import pyautogui
            pyautogui.typewrite(text, interval=0.03)
            return {"success": True, "layer": "pyautogui"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def set_text(self, target: str, text: str) -> Dict[str, Any]:
        """Set text without simulating keystrokes (faster)."""
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                ctrl.set_text(text)
                return {"success": True, "layer": "uia"}
            except Exception:
                pass
        return self.type_text(target, text)

    def get_text(self, target: str, _="") -> Dict[str, Any]:
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                text = ctrl.window_text()
                return {"success": True, "extracted": text}
            except Exception:
                pass
        return {"success": False, "extracted": None}

    def select_item(self, target: str, item: str) -> Dict[str, Any]:
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                ctrl.select(item)
                return {"success": True, "layer": "uia"}
            except Exception:
                pass
        return {"success": False, "error": f"Could not select '{item}' from '{target}'"}

    def check(self, target: str, state: str = "check") -> Dict[str, Any]:
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                current = ctrl.get_check_state()
                if state == "check" and not current:
                    ctrl.check()
                elif state == "uncheck" and current:
                    ctrl.uncheck()
                return {"success": True, "layer": "uia"}
            except Exception:
                pass
        return {"success": False}

    def scroll(self, direction: str, amount: str = "3") -> Dict[str, Any]:
        try:
            import pyautogui
            clicks = int(amount) if amount.isdigit() else 3
            if direction == "down":
                pyautogui.scroll(-clicks)
            else:
                pyautogui.scroll(clicks)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def drag_to(self, source: str, dest: str) -> Dict[str, Any]:
        try:
            import pyautogui
            src_ctrl = self._find_uia(source)
            dst_ctrl = self._find_uia(dest)
            if src_ctrl and dst_ctrl:
                sr = src_ctrl.rectangle()
                dr = dst_ctrl.rectangle()
                sx, sy = (sr.left + sr.right) // 2, (sr.top + sr.bottom) // 2
                dx, dy = (dr.left + dr.right) // 2, (dr.top + dr.bottom) // 2
                pyautogui.moveTo(sx, sy)
                pyautogui.dragTo(dx, dy, duration=0.5)
                return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
        return {"success": False}

    def send_hotkey(self, keys: str, _="") -> Dict[str, Any]:
        """Send keyboard shortcut. keys format: 'ctrl+c', 'alt+f4', 'f5', etc."""
        try:
            import pyautogui
            parts = [k.strip() for k in keys.split("+")]
            pyautogui.hotkey(*parts)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def take_screenshot(self, path: str = "", _="") -> Dict[str, Any]:
        from framework.vision.screen_capture import capture_full_screen
        try:
            data = capture_full_screen()
            if path:
                with open(path, "wb") as f:
                    f.write(data)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def focus_element(self, target: str, _="") -> Dict[str, Any]:
        ctrl = self._find_uia(target)
        if ctrl:
            try:
                ctrl.set_focus()
                return {"success": True}
            except Exception:
                pass
        return {"success": False}

    def wait_for_element(self, target: str, timeout: str = "10") -> Dict[str, Any]:
        deadline = time.time() + float(timeout)
        while time.time() < deadline:
            ctrl = self._find_uia(target)
            if ctrl:
                return {"success": True}
            time.sleep(0.5)
        return {"success": False, "error": f"Element '{target}' not found within {timeout}s"}

    def launch_app(self, path: str, _="") -> Dict[str, Any]:
        try:
            from pywinauto import Application
            app = Application(backend="uia").start(path)
            return {"success": True}
        except Exception as e:
            try:
                import subprocess
                subprocess.Popen(path)
                return {"success": True}
            except Exception as e2:
                return {"success": False, "error": str(e2)}

    def close_app(self, target: str, _="") -> Dict[str, Any]:
        try:
            from pywinauto import Application
            app = Application(backend="uia").connect(title_re=f".*{target}.*")
            app.kill()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _window_action(self, action: str) -> Dict[str, Any]:
        try:
            from pywinauto import Application
            app = Application(backend="uia").connect(title_re=f".*{self.app_name}.*")
            win = app.top_window()
            if action == "maximize":
                win.maximize()
            elif action == "minimize":
                win.minimize()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _find_uia(self, target: str):
        try:
            from pywinauto import Application, Desktop
            desktop = Desktop(backend="uia")
            # Try by title
            try:
                return desktop.window(title=target)
            except Exception:
                pass
            # Try best match
            if self.app_name:
                app = Application(backend="uia").connect(title_re=f".*{self.app_name}.*")
                win = app.top_window()
                return win.child_window(best_match=target)
        except Exception:
            return None

    def execute_at_coords(self, action: str, x: float, y: float, value: str = "") -> Dict[str, Any]:
        """Act on a screen point produced by the ElementDetectionEngine (UIA bbox center,
        OmniParser/Vision LLM/OCR hit) when no UIA control handle is available."""
        try:
            import pyautogui
            if action == "click":
                pyautogui.click(x, y)
            elif action == "double_click":
                pyautogui.doubleClick(x, y)
            elif action == "right_click":
                pyautogui.rightClick(x, y)
            elif action in ("type", "set_text"):
                pyautogui.click(x, y)
                pyautogui.typewrite(value, interval=0.03)
            elif action == "focus":
                pyautogui.click(x, y)
            else:
                return {"success": False, "error": f"coord-based action '{action}' not supported"}
            return {"success": True, "layer": "detection_engine"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _vision_click(self, target: str, double: bool = False, button: str = "left") -> Dict[str, Any]:
        """Last resort: OmniParser + PyAutoGUI coordinate click."""
        try:
            from framework.vision.screen_capture import capture_full_screen
            from framework.vision.omniparser_client import OmniParserClient
            import pyautogui

            img_bytes = capture_full_screen()
            client = OmniParserClient()
            elements = client.parse(img_bytes)
            el = client.find_element(elements, target, "click")
            if el and el.bbox:
                x, y = el.bbox.center
                if double:
                    pyautogui.doubleClick(x, y)
                elif button == "right":
                    pyautogui.rightClick(x, y)
                else:
                    pyautogui.click(x, y)
                return {"success": True, "layer": "omniparser+pyautogui"}
        except Exception as e:
            pass
        return {"success": False, "error": f"Vision click failed for '{target}'"}
