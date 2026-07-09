"""Google Sheets Agent: gspread-based read/write, service-account auth from .env."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.google_sheets")


class GoogleSheetsAgent:
    """
    Mirrors ExcelAgent's shape so the planner can target either interchangeably.
    Auth and the target sheet are always supplied at runtime (config / value),
    never hardcoded:
      - credentials: GOOGLE_SERVICE_ACCOUNT_JSON (path to key file) or
        GOOGLE_SERVICE_ACCOUNT_JSON_INLINE (the key JSON itself) in .env
      - target sheet: `spreadsheet_id` (or full `spreadsheet_url`) passed via
        the agent constructor / config, set per-run by the orchestrator
    """

    def __init__(self, spreadsheet_id: str = "", spreadsheet_url: str = ""):
        self.spreadsheet_id = spreadsheet_id
        self.spreadsheet_url = spreadsheet_url
        self._client = None
        self._sheet = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "write_table":  self.write_table,
            "append_row":   self.append_row,
            "read_range":   self.read_range,
            "write_range":  self.write_range,
            "get_sheets":   self.get_worksheet_names,
            "add_sheet":    self.add_worksheet,
            "clear":        self.clear_worksheet,
            "export_local": self.export_local,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown Google Sheets action: {action}"}

    def _get_client(self):
        if self._client is not None:
            return self._client
        import gspread
        from google.oauth2.service_account import Credentials

        scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive.file"]
        key_path = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")
        inline_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON_INLINE", "")
        if inline_json:
            creds = Credentials.from_service_account_info(json.loads(inline_json), scopes=scopes)
        elif key_path:
            creds = Credentials.from_service_account_file(key_path, scopes=scopes)
        else:
            raise RuntimeError(
                "No Google service-account credentials configured — set "
                "GOOGLE_SERVICE_ACCOUNT_JSON (key file path) or "
                "GOOGLE_SERVICE_ACCOUNT_JSON_INLINE (key JSON) in .env"
            )
        self._client = gspread.authorize(creds)
        return self._client

    def _get_spreadsheet(self):
        client = self._get_client()
        if self.spreadsheet_id:
            return client.open_by_key(self.spreadsheet_id)
        if self.spreadsheet_url:
            return client.open_by_url(self.spreadsheet_url)
        raise RuntimeError("GoogleSheetsAgent requires spreadsheet_id or spreadsheet_url")

    def _get_or_create_worksheet(self, sheet_name: str):
        ss = self._get_spreadsheet()
        if not sheet_name:
            return ss.sheet1
        try:
            return ss.worksheet(sheet_name)
        except Exception:
            return ss.add_worksheet(title=sheet_name, rows=1000, cols=26)

    def write_table(self, sheet: str, value) -> Dict[str, Any]:
        """Bulk-write an entire table in one call — mirrors ExcelAgent.write_table
        so a single planner step can hand the whole extracted dataset (a live
        list/dict via executor.py's "$ref:" dispatch syntax, or a JSON string)
        to either an Excel file or a Google Sheet interchangeably."""
        try:
            ws = self._get_or_create_worksheet(sheet)
            data = value if isinstance(value, (list, dict)) else json.loads(value)
            if isinstance(data, dict):
                headers = data.get("headers", [])
                rows = data.get("rows", [])
            else:
                headers = list(data[0].keys()) if data and isinstance(data[0], dict) else []
                rows = [[r.get(h) for h in headers] for r in data] if headers else data
            payload = ([headers] if headers else []) + [list(r) for r in rows]
            if payload:
                ws.append_rows(payload, value_input_option="RAW")
            return {"success": True, "extracted": {"rows_written": len(rows)}}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def append_row(self, sheet: str = "", row_data="") -> Dict[str, Any]:
        try:
            ws = self._get_or_create_worksheet(sheet)
            data = row_data if isinstance(row_data, list) else json.loads(row_data) if isinstance(row_data, str) and row_data.startswith("[") else [row_data]
            ws.append_row(data, value_input_option="RAW")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def read_range(self, range_ref: str, sheet: str = "") -> Dict[str, Any]:
        try:
            ws = self._get_or_create_worksheet(sheet)
            values = ws.get(range_ref) if range_ref else ws.get_all_values()
            return {"success": True, "extracted": values}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def write_range(self, range_ref: str, value) -> Dict[str, Any]:
        try:
            ws = self._get_or_create_worksheet("")
            data = value if isinstance(value, list) else json.loads(value)
            ws.update(range_ref, data)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_worksheet_names(self, _="", __="") -> Dict[str, Any]:
        try:
            ss = self._get_spreadsheet()
            return {"success": True, "extracted": [w.title for w in ss.worksheets()]}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def add_worksheet(self, name: str, _="") -> Dict[str, Any]:
        try:
            ss = self._get_spreadsheet()
            ss.add_worksheet(title=name, rows=1000, cols=26)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def clear_worksheet(self, sheet: str, _="") -> Dict[str, Any]:
        try:
            self._get_or_create_worksheet(sheet).clear()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def export_local(self, sheet: str, output_path: str = "") -> Dict[str, Any]:
        """Snapshot a worksheet to a local .xlsx file.

        A Google Sheet has no filesystem path of its own, so without this
        there is no way to get a Sheets-backed export into a local Downloads
        folder or output/runs/<run_id> artifacts dir alongside Excel-based
        exports — both of which only know how to copy a file that exists on
        disk. Returns the written path in `extracted` so the caller can
        archive it the same way it would an Excel workbook.
        """
        try:
            import openpyxl
            values = self._get_or_create_worksheet(sheet).get_all_values()
            out = output_path or f"output/gsheet_export_{self.spreadsheet_id or 'sheet'}.xlsx"
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            wb = openpyxl.Workbook()
            ws = wb.active
            for row in values:
                ws.append(row)
            wb.save(out)
            return {"success": True, "extracted": out}
        except Exception as e:
            return {"success": False, "error": str(e)}
