"""Excel Agent: openpyxl (file) + xlwings (live COM) + pandas (data processing)."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.excel")


class ExcelAgent:
    def __init__(self, file_path: str = "", use_com: bool = False):
        self.file_path = file_path
        self.use_com = use_com

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "read_range":       self.read_range,
            "write_range":      self.write_range,
            "write_table":      self.write_table,
            "read_cell":        self.read_cell,
            "write_cell":       self.write_cell,
            "append_row":       self.append_row,
            "get_last_row":     self.get_last_row,
            # canonical keys used internally
            "filter":           self.filter_range,
            "get_sheets":       self.get_sheet_names,
            # aliases matching _WORKFLOW_TYPE_MAP action strings (fix dispatch mismatch)
            "filter_range":     self.filter_range,
            "get_sheet_names":  self.get_sheet_names,
            "clear_sheet":      self.clear_sheet,
            "sort":             self.sort_range,
            "run_macro":        self.run_macro,
            "save":             self.save,
            "export_pdf":       self.export_pdf,
            "add_sheet":        self.add_sheet,
            "delete_sheet":     self.delete_sheet,
            "rename_sheet":     self.rename_sheet,
            "protect_sheet":    self.protect_sheet,
            "format_cell":      self.format_cell,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown Excel action: {action}"}

    def _load_or_create_workbook(self):
        # Every method below used to call openpyxl.load_workbook(self.file_path)
        # unconditionally, assuming the target file pre-exists — the very first
        # write into a brand-new export (the common case for a generated report)
        # crashed with FileNotFoundError before a single cell was written.
        import openpyxl
        if Path(self.file_path).exists():
            return openpyxl.load_workbook(self.file_path)
        Path(self.file_path).parent.mkdir(parents=True, exist_ok=True)
        return openpyxl.Workbook()

    @staticmethod
    def _get_or_create_sheet(wb, sheet: str):
        if not sheet:
            return wb.active
        if sheet in wb.sheetnames:
            return wb[sheet]
        if wb.sheetnames == ["Sheet"]:
            # _load_or_create_workbook() only ever constructs a brand-new
            # openpyxl.Workbook() when the target file doesn't exist yet, which
            # is guaranteed pristine — so this is safe to rename outright,
            # rather than leaving a stray empty "Sheet" tab next to the one the
            # caller actually wanted. (Deliberately avoids reading any cell to
            # check "is it really empty" — touching ws["A1"] would itself
            # allocate that cell and shift row 1 from blank to "used".)
            ws = wb["Sheet"]
            ws.title = sheet
            return ws
        return wb.create_sheet(sheet)

    def _load_dataframe(self, sheet: str = ""):
        """Load file as a DataFrame — handles both Excel (.xlsx/.xls) and CSV."""
        import pandas as pd
        fp = Path(self.file_path)
        if fp.suffix.lower() == ".csv":
            return pd.read_csv(fp)
        return pd.read_excel(fp, sheet_name=sheet if sheet else 0)

    def read_range(self, range_ref: str, sheet: str = "") -> Dict[str, Any]:
        try:
            fp = Path(self.file_path)
            if fp.suffix.lower() == ".csv":
                # CSV has no range concept — return all rows as list of lists
                df = self._load_dataframe()
                data = [df.columns.tolist()] + df.values.tolist()
                return {"success": True, "extracted": data}
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path, data_only=True)
            ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.active
            data = []
            for row in ws[range_ref]:
                data.append([cell.value for cell in row])
            return {"success": True, "extracted": data}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def write_range(self, range_ref: str, value) -> Dict[str, Any]:
        try:
            import json
            wb = self._load_or_create_workbook()
            ws = wb.active
            if isinstance(value, list):
                data = value
            elif isinstance(value, str) and value.startswith("["):
                data = json.loads(value)
            else:
                data = [[value]]
            cells = ws[range_ref]
            # ws["A1"] (no colon) returns a single Cell; any real range
            # ("A1:C5", "A1:A5", "A1:E1") returns a tuple of row-tuples even
            # when it's only one row/column wide. The old code called
            # .offset() on the result of ws[range_ref] unconditionally, which
            # only exists on a single Cell — every multi-cell range raised
            # AttributeError and the write silently failed (success=False,
            # swallowed before the Gap-4 raise-on-failure fix existed).
            rows = [[cells]] if hasattr(cells, "value") else cells
            for r_idx, row in enumerate(rows):
                row_data = data[r_idx] if r_idx < len(data) else []
                for c_idx, cell in enumerate(row):
                    if c_idx < len(row_data):
                        cell.value = row_data[c_idx]
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def write_table(self, sheet: str, value) -> Dict[str, Any]:
        """Bulk-write an entire table in one step: value is either a list of
        flat dicts (column name -> cell value, header row inferred from the
        first record) or {"headers": [...], "rows": [[...], ...]}.

        This exists because the planner generates the whole step plan in a
        single upfront LLM call — there is no way to express "emit one
        write_cell/append_row step per extracted row" when the row count is
        only known at runtime (e.g. a 250-row scraped table). One bulk action
        that takes the entire dataset (passed live via the dispatcher's
        "$ref:varname" syntax, or as a JSON string) replaces what would
        otherwise require N planner-authored steps.
        """
        try:
            import json
            wb = self._load_or_create_workbook()
            ws = self._get_or_create_sheet(wb, sheet)
            data = value if isinstance(value, (list, dict)) else json.loads(value)
            if isinstance(data, dict):
                headers = data.get("headers", [])
                rows = data.get("rows", [])
            else:
                headers = list(data[0].keys()) if data and isinstance(data[0], dict) else []
                rows = [[r.get(h) for h in headers] for r in data] if headers else data
            if headers:
                ws.append(headers)
            for row in rows:
                ws.append(row)
            wb.save(self.file_path)
            return {"success": True, "extracted": {"rows_written": len(rows)}}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def read_cell(self, cell_ref: str, sheet: str = "") -> Dict[str, Any]:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path, data_only=True)
            ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.active
            value = ws[cell_ref].value
            return {"success": True, "extracted": value}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": None}

    def write_cell(self, cell_ref: str, value) -> Dict[str, Any]:
        try:
            wb = self._load_or_create_workbook()
            ws = wb.active
            ws[cell_ref] = value
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def append_row(self, sheet: str = "", row_data="") -> Dict[str, Any]:
        try:
            import json
            wb = self._load_or_create_workbook()
            ws = self._get_or_create_sheet(wb, sheet)
            if isinstance(row_data, list):
                data = row_data
            elif isinstance(row_data, str) and row_data.startswith("["):
                data = json.loads(row_data)
            else:
                data = [row_data]
            ws.append(data)
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_last_row(self, sheet: str = "", _="") -> Dict[str, Any]:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.active
            return {"success": True, "extracted": ws.max_row}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def filter_range(self, range_ref: str, criteria: str) -> Dict[str, Any]:
        try:
            df = self._load_dataframe()
            col, val = criteria.split("=", 1) if "=" in criteria else (criteria, "")
            filtered = df[df[col.strip()] == val.strip()]
            return {"success": True, "extracted": filtered.to_dict(orient="records")}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def sort_range(self, column: str, order: str = "asc") -> Dict[str, Any]:
        try:
            fp = Path(self.file_path)
            df = self._load_dataframe()
            df.sort_values(column, ascending=(order.lower() == "asc"), inplace=True)
            if fp.suffix.lower() == ".csv":
                df.to_csv(fp, index=False)
            else:
                df.to_excel(fp, index=False)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def run_macro(self, macro_name: str, _="") -> Dict[str, Any]:
        try:
            import xlwings as xw
            wb = xw.Book(self.file_path)
            wb.macro(macro_name)()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save(self, _="", __="") -> Dict[str, Any]:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def export_pdf(self, output_path: str = "", _="") -> Dict[str, Any]:
        try:
            import xlwings as xw
            out = output_path or self.file_path.replace(".xlsx", ".pdf")
            wb = xw.Book(self.file_path)
            wb.sheets.active.to_pdf(out)
            return {"success": True, "extracted": out}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def add_sheet(self, name: str, _="") -> Dict[str, Any]:
        try:
            wb = self._load_or_create_workbook()
            wb.create_sheet(name)
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_sheet(self, name: str, _="") -> Dict[str, Any]:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            del wb[name]
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def rename_sheet(self, old_name: str, new_name: str) -> Dict[str, Any]:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            wb[old_name].title = new_name
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_sheet_names(self, _="", __="") -> Dict[str, Any]:
        try:
            fp = Path(self.file_path)
            if fp.suffix.lower() == ".csv":
                return {"success": True, "extracted": [fp.stem]}
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            return {"success": True, "extracted": wb.sheetnames}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def clear_sheet(self, sheet: str = "", _="") -> Dict[str, Any]:
        """Erase all cell values in a sheet (leaves structure intact for re-writing)."""
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.active
            for row in ws.iter_rows():
                for cell in row:
                    cell.value = None
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def protect_sheet(self, sheet: str, password: str = "") -> Dict[str, Any]:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            ws = wb[sheet] if sheet in wb.sheetnames else wb.active
            ws.protection.sheet = True
            ws.protection.password = password
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def format_cell(self, cell_ref: str, format_str: str) -> Dict[str, Any]:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self.file_path)
            ws = wb.active
            ws[cell_ref].number_format = format_str
            wb.save(self.file_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
