"""SAP Agent: SAP GUI Scripting (COM) + vision fallback for scripting-disabled environments."""
from __future__ import annotations
import time
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.sap")


class SAPAgent:
    """
    Enterprise SAP automation agent.
    Covers: FI, CO, MM, SD, HR, PP — any T-code accessible via scripting.
    """

    def __init__(self, session=None):
        self.session = session or self._connect()
        self.scripting_enabled = self.session is not None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "navigate":      self.navigate_tcode,
            "click":         self.click,
            "type":          self.type_field,
            "fill":          self.type_field,
            "select":        self.select_item,
            "get_text":      self.get_text,
            "press_key":     self.press_key,
            "read_status":   self.read_status_bar,
            "read_table":    self.read_alv_table,
            "f4_help":       self.f4_help,
            "post":          self.post_document,
            "save":          self.save,
            "back":          lambda t, v: self._press_function_key("F3"),
            "enter":         lambda t, v: self._press_function_key("Enter"),
            "f1":            lambda t, v: self._press_function_key("F1"),
            "close_popup":   self.close_popup,
        }
        if not self.scripting_enabled:
            log.warning("SAP scripting disabled — falling back to vision")
            return self._vision_action(action, target, value)

        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown SAP action: {action}"}

    def navigate_tcode(self, tcode: str, _="") -> Dict[str, Any]:
        try:
            okcd = self.session.findById("wnd[0]/tbar[0]/okcd")
            okcd.text = f"/{tcode}" if not tcode.startswith("/") else tcode
            self._press_function_key("Enter")
            time.sleep(0.5)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def click(self, sap_id: str, _="") -> Dict[str, Any]:
        try:
            el = self.session.findById(sap_id)
            el.press()
            return {"success": True}
        except Exception as e:
            return self._find_and_click(sap_id)

    def type_field(self, sap_id: str, value: str) -> Dict[str, Any]:
        try:
            el = self._find_element(sap_id)
            if el:
                el.text = value
                return {"success": True}
            return {"success": False, "error": f"Field '{sap_id}' not found"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def select_item(self, sap_id: str, value: str) -> Dict[str, Any]:
        try:
            el = self.session.findById(sap_id)
            el.value = value
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_text(self, sap_id: str, _="") -> Dict[str, Any]:
        try:
            el = self._find_element(sap_id)
            if el:
                text = str(el.text or "")
                return {"success": True, "extracted": text}
            return {"success": False, "extracted": None}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": None}

    def press_key(self, key: str, _="") -> Dict[str, Any]:
        return self._press_function_key(key)

    def read_status_bar(self, _="", __="") -> Dict[str, Any]:
        try:
            sbar = self.session.findById("wnd[0]/sbar")
            text = sbar.text or ""
            msg_type = sbar.messageType if hasattr(sbar, "messageType") else ""
            return {"success": True, "extracted": text, "message_type": msg_type}
        except Exception as e:
            return {"success": False, "extracted": "", "error": str(e)}

    def read_alv_table(self, table_id: str, _="") -> Dict[str, Any]:
        """Extract data from an SAP ALV grid table."""
        try:
            table = self.session.findById(table_id)
            rows = []
            row_count = table.RowCount
            col_count = table.ColumnCount

            for r in range(min(row_count, 1000)):
                row = {}
                for c in range(col_count):
                    try:
                        cell = table.GetCell(r, c)
                        row[str(c)] = str(cell.text or "")
                    except Exception:
                        pass
                if any(v for v in row.values()):
                    rows.append(row)
            return {"success": True, "extracted": rows}
        except Exception as e:
            return {"success": False, "extracted": [], "error": str(e)}

    def f4_help(self, field_id: str, search_term: str = "") -> Dict[str, Any]:
        """Trigger F4 value help on a field and optionally search for a value."""
        try:
            el = self.session.findById(field_id)
            el.setFocus()
            self._press_function_key("F4")
            time.sleep(0.5)

            if search_term:
                # Try to fill the search field in the popup
                try:
                    search_field = self.session.findById("wnd[1]/usr/txtLV_FIELD")
                    search_field.text = search_term
                    self._press_function_key("Enter")
                    time.sleep(0.5)
                except Exception:
                    pass
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def post_document(self, _="", __="") -> Dict[str, Any]:
        """Post/save a document and return the document number from the status bar."""
        try:
            # Ctrl+S (save)
            self.session.findById("wnd[0]").sendVKey(11)  # Ctrl+S = VKey 11
            time.sleep(1)
            status = self.read_status_bar()
            return {"success": True, "extracted": status.get("extracted", ""), "message": status.get("extracted")}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save(self, _="", __="") -> Dict[str, Any]:
        return self.post_document()

    def close_popup(self, _="", __="") -> Dict[str, Any]:
        """Close SAP popup dialog (wnd[1])."""
        try:
            popup = self.session.findById("wnd[1]")
            # Try OK button first
            for btn_id in ["/tbar[0]/btn[0]", "/usr/btnSPOP-OPTION1", "/tbar[0]/btn[8]"]:
                try:
                    popup.findById(btn_id).press()
                    return {"success": True}
                except Exception:
                    continue
        except Exception as e:
            return {"success": False, "error": str(e)}
        return {"success": False}

    def _find_element(self, target: str):
        """Find element by SAP ID, name, or text label."""
        # Direct ID
        if target.startswith("wnd["):
            try:
                return self.session.findById(target)
            except Exception:
                pass
        # Scan window tree
        try:
            window = self.session.findById("wnd[0]")
            return self._scan(window, target.lower())
        except Exception:
            return None

    def _scan(self, container, target_lower: str, depth: int = 0):
        if depth > 5:
            return None
        try:
            for i in range(container.Children.Count):
                child = container.Children(i)
                try:
                    name = str(child.Text or child.Name or child.Id or "").lower()
                    if target_lower in name or (child.Id and target_lower in child.Id.lower()):
                        return child
                except Exception:
                    pass
                result = self._scan(child, target_lower, depth + 1)
                if result:
                    return result
        except Exception:
            pass
        return None

    def _find_and_click(self, target: str) -> Dict[str, Any]:
        el = self._find_element(target)
        if el:
            try:
                el.press()
                return {"success": True}
            except Exception as e:
                return {"success": False, "error": str(e)}
        return {"success": False, "error": f"SAP element not found: {target}"}

    def _press_function_key(self, key: str) -> Dict[str, Any]:
        key_map = {
            "Enter": 0, "F1": 1, "F2": 2, "F3": 3, "F4": 4,
            "F5": 5, "F6": 6, "F7": 7, "F8": 8, "F9": 9,
            "F10": 10, "F11": 11, "F12": 12,
        }
        vkey = key_map.get(key, 0)
        try:
            self.session.findById("wnd[0]").sendVKey(vkey)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _vision_action(self, action: str, target: str, value: str) -> Dict[str, Any]:
        """Fallback: PyAutoGUI + OmniParser when SAP scripting is disabled."""
        try:
            from framework.vision.screen_capture import capture_full_screen
            from framework.vision.omniparser_client import OmniParserClient
            import pyautogui

            img_bytes = capture_full_screen()
            client = OmniParserClient()
            elements = client.parse(img_bytes)
            el = client.find_element(elements, target, action)
            if el and el.bbox:
                x, y = el.bbox.center
                if action in ("click", "type", "fill"):
                    pyautogui.click(x, y)
                    if value and action in ("type", "fill"):
                        pyautogui.typewrite(value, interval=0.03)
                    return {"success": True, "layer": "vision_fallback"}
        except Exception as e:
            pass
        return {"success": False, "error": "SAP vision fallback failed"}

    @staticmethod
    def _connect():
        """Connect to the running SAP GUI instance."""
        try:
            import win32com.client
            sap_gui = win32com.client.GetObject("SAPGUI")
            engine = sap_gui.GetScriptingEngine
            conn = engine.Children(0)
            session = conn.Children(0)
            log.info("Connected to SAP GUI session")
            return session
        except Exception as e:
            log.warning(f"SAP GUI connection failed: {e}")
            return None


class SAPSessionPool:
    """Pool of SAP sessions for parallel processing."""

    def __init__(self, max_sessions: int = 5):
        self.max_sessions = max_sessions
        self._sessions: list = []
        self._available: list = []

    def _open_session(self):
        try:
            import win32com.client
            sap_gui = win32com.client.GetObject("SAPGUI")
            engine = sap_gui.GetScriptingEngine
            conn = engine.Children(0)
            conn.Sessions.Add()
            session = conn.Children(conn.Children.Count - 1)
            return session
        except Exception as e:
            log.error(f"Could not open new SAP session: {e}")
            return None

    def acquire(self):
        if self._available:
            return SAPSessionContext(self._available.pop(), self)
        if len(self._sessions) < self.max_sessions:
            session = self._open_session()
            if session:
                self._sessions.append(session)
                return SAPSessionContext(session, self)
        raise RuntimeError("SAP session pool exhausted")

    def release(self, session) -> None:
        self._available.append(session)


class SAPSessionContext:
    def __init__(self, session, pool: SAPSessionPool):
        self.session = session
        self._pool = pool

    def __enter__(self):
        return SAPAgent(self.session)

    def __exit__(self, *args):
        self._pool.release(self.session)
