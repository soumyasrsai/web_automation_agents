"""Layer 4: Native scripting APIs — SAP COM, Office COM, PowerShell."""
from __future__ import annotations
from typing import Optional
from framework.core.element import Element, BoundingBox, ControlType, DetectionLayer
from framework.core.context import AppContext, AppType
from framework.utils.logger import get_logger

log = get_logger("agentui.layer.native")


class NativeAPILayer:
    """Dispatches to the correct native scripting layer based on app_type."""

    def find(self, target: str, action: str, context: AppContext) -> Optional[Element]:
        if context.is_sap:
            return self._find_sap(target, context)
        if context.app_type == AppType.EXCEL:
            return self._find_excel(target, context)
        if context.app_type == AppType.WORD:
            return self._find_word(target, context)
        return None

    # ── SAP GUI Scripting ──────────────────────────────────────────────────

    def _find_sap(self, target: str, context: AppContext) -> Optional[Element]:
        session = context.sap.session_object if context.sap else None
        if not session:
            session = self._get_sap_session()
        if not session:
            return None

        # If target looks like a SAP technical ID, use it directly
        if target.startswith("wnd["):
            try:
                el = session.findById(target)
                return self._sap_element(el, target, target)
            except Exception:
                return None

        # Otherwise scan the UI tree for matching elements
        return self._scan_sap_window(session, target)

    @staticmethod
    def _get_sap_session():
        try:
            import win32com.client
            sap_gui = win32com.client.GetObject("SAPGUI")
            engine = sap_gui.GetScriptingEngine
            connection = engine.Children(0)
            return connection.Children(0)
        except Exception:
            return None

    def _scan_sap_window(self, session, target: str) -> Optional[Element]:
        """Recursively scan SAP window controls for a matching element."""
        target_lower = target.lower()
        try:
            window = session.findById("wnd[0]")
            return self._scan_sap_container(window, target_lower)
        except Exception:
            return None

    def _scan_sap_container(self, container, target_lower: str, depth: int = 0) -> Optional[Element]:
        if depth > 5:
            return None
        try:
            for i in range(container.Children.Count):
                child = container.Children(i)
                name = ""
                try:
                    name = str(child.Text or child.Name or "").lower()
                except Exception:
                    pass
                if target_lower in name or (child.Id and target_lower in child.Id.lower()):
                    return self._sap_element(child, child.Id, target_lower)
                result = self._scan_sap_container(child, target_lower, depth + 1)
                if result:
                    return result
        except Exception:
            pass
        return None

    @staticmethod
    def _sap_element(el, sap_id: str, name: str) -> Element:
        bbox = None
        try:
            left = el.ScreenLeft
            top = el.ScreenTop
            w = el.Width
            h = el.Height
            bbox = BoundingBox(left, top, w, h)
        except Exception:
            pass
        return Element(
            name=name,
            detection_layer=DetectionLayer.NATIVE_API,
            control_type=ControlType.INPUT,
            bbox=bbox,
            sap_id=sap_id,
            raw={"sap_id": sap_id},
        )

    # ── Excel COM ──────────────────────────────────────────────────────────

    def _find_excel(self, target: str, context: AppContext) -> Optional[Element]:
        """Find a cell or named range in the active Excel workbook."""
        try:
            import win32com.client
            xl = win32com.client.GetActiveObject("Excel.Application")
            ws = xl.ActiveSheet

            # Try named range
            try:
                rng = ws.Range(target)
                return Element(
                    name=target,
                    detection_layer=DetectionLayer.NATIVE_API,
                    control_type=ControlType.INPUT,
                    raw={"excel_range": target, "value": str(rng.Value or "")},
                )
            except Exception:
                pass

            # Try finding by cell content
            try:
                found = ws.Cells.Find(What=target)
                if found:
                    addr = found.Address
                    return Element(
                        name=target,
                        detection_layer=DetectionLayer.NATIVE_API,
                        control_type=ControlType.INPUT,
                        raw={"excel_address": addr},
                    )
            except Exception:
                pass
        except Exception as e:
            log.debug(f"Excel COM search failed: {e}")
        return None

    # ── Word COM ───────────────────────────────────────────────────────────

    def _find_word(self, target: str, context: AppContext) -> Optional[Element]:
        """Find a bookmark or text in the active Word document."""
        try:
            import win32com.client
            word = win32com.client.GetActiveObject("Word.Application")
            doc = word.ActiveDocument

            # Check bookmarks
            try:
                bm = doc.Bookmarks(target)
                return Element(
                    name=target,
                    detection_layer=DetectionLayer.NATIVE_API,
                    control_type=ControlType.TEXT,
                    raw={"word_bookmark": target},
                )
            except Exception:
                pass

            # Find text
            try:
                find = doc.Content.Find
                find.Text = target
                if find.Execute():
                    return Element(
                        name=target,
                        detection_layer=DetectionLayer.NATIVE_API,
                        control_type=ControlType.TEXT,
                        raw={"word_find_text": target},
                    )
            except Exception:
                pass
        except Exception as e:
            log.debug(f"Word COM search failed: {e}")
        return None
