"""Layer 2: Windows UI Automation (UIA) via pywinauto / uiautomation."""
from __future__ import annotations
from typing import Optional, List
from framework.core.element import Element, BoundingBox, ControlType, DetectionLayer
from framework.core.context import AppContext
from framework.utils.logger import get_logger

log = get_logger("agentui.layer.uia")

_CONTROL_TYPE_MAP = {
    "Button": ControlType.BUTTON,
    "Edit": ControlType.INPUT,
    "CheckBox": ControlType.CHECKBOX,
    "RadioButton": ControlType.RADIO,
    "ComboBox": ControlType.COMBOBOX,
    "ListBox": ControlType.LISTBOX,
    "List": ControlType.LISTBOX,
    "Hyperlink": ControlType.LINK,
    "Text": ControlType.TEXT,
    "ToolBar": ControlType.TOOLBAR,
    "Tab": ControlType.TAB,
    "Menu": ControlType.MENU,
    "MenuItem": ControlType.MENU,
    "Tree": ControlType.TREE,
    "Table": ControlType.TABLE,
    "Image": ControlType.IMAGE,
    "Dialog": ControlType.DIALOG,
    "ScrollBar": ControlType.SCROLLBAR,
}


def _to_control_type(uia_type: str) -> ControlType:
    return _CONTROL_TYPE_MAP.get(uia_type, ControlType.UNKNOWN)


class UIALayer:
    """Windows UIA detection using pywinauto (primary) or uiautomation (fallback)."""

    def find(self, target: str, action: str, context: AppContext) -> Optional[Element]:
        # Try pywinauto first
        el = self._find_pywinauto(target, context)
        if el:
            return el
        # Try uiautomation as fallback
        return self._find_uiautomation(target, context)

    def find_all(self, context: AppContext) -> List[Element]:
        """Dump the full UIA tree of the focused window."""
        elements = []
        try:
            import uiautomation as auto
            root = auto.GetFocusedControl()
            if root:
                for ctrl in root.GetChildren():
                    el = self._ctrl_to_element(ctrl)
                    if el:
                        elements.append(el)
        except Exception:
            pass
        return elements

    # ── pywinauto ──────────────────────────────────────────────────────────

    def _find_pywinauto(self, target: str, context: AppContext) -> Optional[Element]:
        try:
            from pywinauto import Application, Desktop
            from pywinauto.findwindows import ElementNotFoundError as PWError

            app = None
            if context.window and context.window.handle:
                app = Application(backend="uia").connect(handle=context.window.handle)
            elif context.app_path:
                app = Application(backend="uia").connect(path=context.app_path)
            elif context.app_name:
                app = Application(backend="uia").connect(title_re=f".*{context.app_name}.*")

            if app:
                win = app.top_window()
                # Try AutomationId match
                try:
                    ctrl = win.child_window(auto_id=target)
                    ctrl.wait("exists", timeout=2)
                    return self._pywinauto_ctrl_to_element(ctrl)
                except Exception:
                    pass
                # Try title/name match
                try:
                    ctrl = win.child_window(title=target, found_index=0)
                    ctrl.wait("exists", timeout=2)
                    return self._pywinauto_ctrl_to_element(ctrl)
                except Exception:
                    pass
                # Try best_match (fuzzy)
                try:
                    ctrl = win.child_window(best_match=target)
                    return self._pywinauto_ctrl_to_element(ctrl)
                except Exception:
                    pass
        except ImportError:
            pass
        except Exception as e:
            log.debug(f"pywinauto search failed: {e}")
        return None

    @staticmethod
    def _pywinauto_ctrl_to_element(ctrl) -> Optional[Element]:
        try:
            rect = ctrl.rectangle()
            bbox = BoundingBox(rect.left, rect.top, rect.width(), rect.height())
            props = ctrl.get_properties()
            return Element(
                name=props.get("name", "") or props.get("title", ""),
                detection_layer=DetectionLayer.UIA,
                control_type=_to_control_type(props.get("control_type", "")),
                bbox=bbox,
                automation_id=str(props.get("auto_id", "")),
                class_name=props.get("class_name", ""),
                is_enabled=props.get("is_enabled", True),
                is_visible=props.get("visible", True),
                value=str(props.get("value", "") or ""),
                raw=props,
            )
        except Exception:
            return None

    # ── uiautomation ──────────────────────────────────────────────────────

    def _find_uiautomation(self, target: str, context: AppContext) -> Optional[Element]:
        try:
            import uiautomation as auto

            depth = 8
            # Search by AutomationId
            ctrl = auto.Control(AutomationId=target, searchDepth=depth)
            if ctrl.Exists(0, 0):
                return self._ctrl_to_element(ctrl)

            # Search by Name
            ctrl = auto.Control(Name=target, searchDepth=depth)
            if ctrl.Exists(0, 0):
                return self._ctrl_to_element(ctrl)

            # Partial name search
            ctrl = auto.Control(SubName=target, searchDepth=depth)
            if ctrl.Exists(0, 0):
                return self._ctrl_to_element(ctrl)

        except ImportError:
            pass
        except Exception as e:
            log.debug(f"uiautomation search failed: {e}")
        return None

    @staticmethod
    def _ctrl_to_element(ctrl) -> Optional[Element]:
        try:
            rect = ctrl.BoundingRectangle
            bbox = BoundingBox(rect.left, rect.top, rect.width(), rect.height())
            return Element(
                name=ctrl.Name or "",
                detection_layer=DetectionLayer.UIA,
                control_type=_to_control_type(ctrl.ControlTypeName),
                bbox=bbox,
                automation_id=ctrl.AutomationId or "",
                class_name=ctrl.ClassName or "",
                is_enabled=ctrl.IsEnabled,
                is_visible=ctrl.IsOffscreen is False,
                native_handle=ctrl.NativeWindowHandle,
            )
        except Exception:
            return None
