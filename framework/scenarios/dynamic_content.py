"""Dynamic Content Handler: waits for AJAX, spinners, lazy-loads, pagination."""
from __future__ import annotations
import time
from typing import Any, Callable, Dict, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.scenario.dynamic")

LOADING_INDICATORS = [
    "loading", "spinner", "please wait", "processing", "skeleton",
    "buffering", "fetching", "refreshing", "updating",
]


class DynamicContentHandler:
    def __init__(self, timeout: int = 30, poll_interval: float = 0.5):
        self.timeout = timeout
        self.poll_interval = poll_interval

    def wait_for_page_ready(self, page) -> bool:
        """Wait for Playwright page to reach 'networkidle' + document.readyState."""
        try:
            page.wait_for_load_state("networkidle", timeout=self.timeout * 1000)
            page.wait_for_function("document.readyState === 'complete'", timeout=self.timeout * 1000)
            return True
        except Exception as e:
            log.warning("wait_page_ready_timeout", error=str(e))
            return False

    def wait_for_element_visible(self, page, selector: str) -> bool:
        try:
            page.wait_for_selector(selector, state="visible", timeout=self.timeout * 1000)
            return True
        except Exception:
            return False

    def wait_for_element_hidden(self, page, selector: str) -> bool:
        try:
            page.wait_for_selector(selector, state="hidden", timeout=self.timeout * 1000)
            return True
        except Exception:
            return False

    def wait_for_text(self, page, text: str) -> bool:
        try:
            page.wait_for_selector(f"text={text}", timeout=self.timeout * 1000)
            return True
        except Exception:
            return False

    def wait_for_spinner_gone(self, page) -> bool:
        """Wait until loading spinners disappear from DOM."""
        spinner_selectors = [
            ".spinner", ".loading", "[data-loading]", ".sk-spinner",
            ".loader", "[aria-busy='true']", ".progress-bar:not(.complete)",
            "svg.animate-spin", ".shimmer",
        ]
        for sel in spinner_selectors:
            try:
                if page.query_selector(sel):
                    page.wait_for_selector(sel, state="hidden", timeout=self.timeout * 1000)
                    log.info("spinner_gone", selector=sel)
            except Exception:
                pass
        return True

    def scroll_to_load(self, page, max_scrolls: int = 10) -> int:
        """Scroll to bottom repeatedly to trigger infinite scroll loading."""
        loaded_count = 0
        prev_height = page.evaluate("document.body.scrollHeight")
        for _ in range(max_scrolls):
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            time.sleep(1.5)
            new_height = page.evaluate("document.body.scrollHeight")
            if new_height == prev_height:
                break
            prev_height = new_height
            loaded_count += 1
        log.info("infinite_scroll_loaded", extra_loads=loaded_count)
        return loaded_count

    def paginate_and_collect(self, page, row_selector: str, next_btn_selector: str,
                             max_pages: int = 100) -> list:
        """Click 'Next' until no more pages, collecting rows each time."""
        all_rows = []
        for page_num in range(max_pages):
            rows = page.query_selector_all(row_selector)
            all_rows.extend([r.inner_text() for r in rows])
            try:
                next_btn = page.query_selector(next_btn_selector)
                if not next_btn or not next_btn.is_enabled():
                    break
                next_btn.click()
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                break
        log.info("pagination_complete", pages=page_num + 1, rows=len(all_rows))
        return all_rows

    def wait_for_condition(self, condition_fn: Callable[[], bool]) -> bool:
        """Poll condition_fn until True or timeout."""
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            try:
                if condition_fn():
                    return True
            except Exception:
                pass
            time.sleep(self.poll_interval)
        return False

    def wait_for_value_change(self, page, selector: str, current_value: str) -> str:
        """Wait until element value changes from current_value."""
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            try:
                el = page.query_selector(selector)
                if el:
                    new_val = el.input_value() or el.inner_text()
                    if new_val and new_val != current_value:
                        return new_val
            except Exception:
                pass
            time.sleep(self.poll_interval)
        return current_value

    def handle_file_download(self, page, trigger_action: Callable, save_dir: str = ".") -> Dict[str, Any]:
        """Click a download button and capture the downloaded file."""
        try:
            with page.expect_download(timeout=60000) as download_info:
                trigger_action()
            download = download_info.value
            path = f"{save_dir}/{download.suggested_filename}"
            download.save_as(path)
            return {"success": True, "extracted": path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def detect_loading_screen(self, screenshot_path: str) -> bool:
        """Vision-detect loading indicators in a screenshot."""
        try:
            import pytesseract
            from PIL import Image
            text = pytesseract.image_to_string(Image.open(screenshot_path)).lower()
            return any(ind in text for ind in LOADING_INDICATORS)
        except Exception:
            return False
