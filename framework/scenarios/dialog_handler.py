"""Dialog Handler: smart handler for file dialogs, save-as, print, confirm dialogs."""
from __future__ import annotations
import os
import time
from typing import Any, Dict, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.scenario.dialog")


class DialogHandler:
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}

    def handle_file_open_dialog(self, file_path: str, timeout: int = 10) -> bool:
        """Type a file path into a Windows Open File dialog using pywinauto."""
        try:
            import pywinauto
            deadline = time.time() + timeout
            while time.time() < deadline:
                for title_kw in ("Open", "Choose File", "Select File", "Browse"):
                    try:
                        dlg = pywinauto.Desktop(backend="uia").window(title_re=f".*{title_kw}.*")
                        if dlg.exists(timeout=0.5):
                            # Type path into the filename field
                            fname_edit = dlg.child_window(auto_id="1148", control_type="Edit")
                            if not fname_edit.exists(timeout=0.5):
                                fname_edit = dlg.child_window(title="File name:", control_type="Edit")
                            fname_edit.set_text(file_path)
                            dlg.child_window(title="Open", control_type="Button").click_input()
                            log.info("file_open_dialog_handled", path=file_path)
                            return True
                    except Exception:
                        pass
                time.sleep(0.5)
            return False
        except Exception as e:
            log.error("file_open_dialog_error", error=str(e))
            return False

    def handle_save_dialog(self, save_path: str, timeout: int = 10) -> bool:
        """Handle Windows Save As dialog."""
        try:
            import pywinauto
            deadline = time.time() + timeout
            while time.time() < deadline:
                for title_kw in ("Save As", "Save File", "Export"):
                    try:
                        dlg = pywinauto.Desktop(backend="uia").window(title_re=f".*{title_kw}.*")
                        if dlg.exists(timeout=0.5):
                            fname_edit = dlg.child_window(auto_id="1148", control_type="Edit")
                            if not fname_edit.exists(timeout=0.5):
                                fname_edit = dlg.child_window(title="File name:", control_type="Edit")
                            fname_edit.set_text(save_path)
                            dlg.child_window(title="Save", control_type="Button").click_input()
                            log.info("save_dialog_handled", path=save_path)
                            return True
                    except Exception:
                        pass
                time.sleep(0.5)
            return False
        except Exception as e:
            log.error("save_dialog_error", error=str(e))
            return False

    def handle_playwright_filechooser(self, page, file_path: str, trigger_selector: str) -> bool:
        """Handle Playwright file chooser when clicking an upload input."""
        try:
            with page.expect_file_chooser(timeout=10000) as fc_info:
                page.click(trigger_selector)
            fc_info.value.set_files(file_path)
            log.info("playwright_filechooser_handled", path=file_path)
            return True
        except Exception as e:
            log.error("playwright_filechooser_error", error=str(e))
            return False

    def handle_confirm_dialog(self, page, accept: bool = True) -> bool:
        """Pre-register handler for browser confirm/alert/prompt dialogs."""
        try:
            page.on("dialog", lambda d: d.accept() if accept else d.dismiss())
            return True
        except Exception:
            return False

    def handle_print_dialog(self, save_as_pdf: bool = True, pdf_path: str = "output.pdf") -> bool:
        """Dismiss print dialog, optionally saving as PDF via pywin32."""
        try:
            import pywinauto
            dlg = pywinauto.Desktop(backend="uia").window(title_re=".*Print.*")
            if dlg.exists(timeout=5):
                if save_as_pdf:
                    try:
                        printer_combo = dlg.child_window(auto_id="printerName", control_type="ComboBox")
                        printer_combo.select("Microsoft Print to PDF")
                    except Exception:
                        pass
                dlg.child_window(title="Print", control_type="Button").click_input()
                # Handle subsequent save dialog
                time.sleep(1)
                self.handle_save_dialog(pdf_path)
                log.info("print_dialog_handled", pdf=pdf_path)
                return True
            return False
        except Exception as e:
            log.error("print_dialog_error", error=str(e))
            return False

    def handle_uac_prompt(self, admin_password: str = "") -> bool:
        """Handle Windows UAC (User Account Control) elevation prompt."""
        try:
            import pywinauto
            dlg = pywinauto.Desktop(backend="uia").window(title_re=".*User Account Control.*")
            if dlg.exists(timeout=3):
                if admin_password:
                    try:
                        pwd_field = dlg.child_window(control_type="Edit")
                        pwd_field.type_keys(admin_password)
                    except Exception:
                        pass
                dlg.child_window(title="Yes", control_type="Button").click_input()
                log.info("uac_prompt_accepted")
                return True
            return False
        except Exception as e:
            log.warning("uac_prompt_error", error=str(e))
            return False

    def detect_and_handle_any_dialog(self, screenshot_path: str = "") -> Dict[str, Any]:
        """Auto-detect dialog type via vision and apply appropriate handler."""
        try:
            from framework.vision.vision_llm import extract_data_from_screen
            result = extract_data_from_screen(
                screenshot_path or self._take_screenshot(),
                ["dialog_type", "dialog_title", "confirm_button", "cancel_button"]
            )
            dtype = result.get("dialog_type", "").lower()
            if dtype in ("file_open", "file_browser"):
                return {"type": dtype, "handler": "handle_file_open_dialog"}
            elif dtype in ("save_as", "save"):
                return {"type": dtype, "handler": "handle_save_dialog"}
            elif dtype in ("confirm", "alert", "error"):
                return {"type": dtype, "handler": "popup_handler"}
            elif dtype == "uac":
                return {"type": dtype, "handler": "handle_uac_prompt"}
            return {"type": dtype or "unknown", "handler": None}
        except Exception as e:
            return {"type": "unknown", "error": str(e)}

    def _take_screenshot(self) -> str:
        from framework.vision.screen_capture import capture_full_screen
        import tempfile, os
        path = os.path.join(tempfile.gettempdir(), "dialog_detect.png")
        capture_full_screen(path)
        return path
