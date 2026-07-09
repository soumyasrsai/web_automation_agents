"""Database Agent: SQLAlchemy multi-DB with NL→SQL via LLM."""
from __future__ import annotations
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.database")


class DatabaseAgent:
    def __init__(self, db_url: str = "", dry_run: bool = False):
        self.db_url = db_url
        self.dry_run = dry_run  # if True: show SQL but don't execute
        self._engine = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "query":           self.execute_query,
            "select":          self.execute_query,
            "insert":          self.execute_nonquery,
            "update":          self.execute_nonquery,
            "delete":          self.execute_nonquery,
            "nonquery":        self.execute_nonquery,
            "scalar":          self.execute_scalar,
            "natural_language": self.nl_query,
            "nl":              self.nl_query,
            "bulk_insert":     self.bulk_insert,
            "get_tables":      self.get_tables,
            "get_schema":      self.get_schema,
            "call_sp":         self.call_stored_proc,
            "begin":           lambda t, v: self._transaction("begin"),
            "commit":          lambda t, v: self._transaction("commit"),
            "rollback":        lambda t, v: self._transaction("rollback"),
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown database action: {action}"}

    @staticmethod
    def _parse_params(raw) -> dict:
        # executor.py's "$ref:varname" dispatch syntax hands structured data
        # through as a live dict — only fall back to json.loads for a plain
        # JSON-string value.
        import json
        if isinstance(raw, dict):
            return raw
        return json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {}

    def execute_query(self, sql: str, params="") -> Dict[str, Any]:
        try:
            engine = self._get_engine()
            param_dict = self._parse_params(params)
            with engine.connect() as conn:
                from sqlalchemy import text
                result = conn.execute(text(sql), param_dict)
                rows = [dict(row._mapping) for row in result]
            return {"success": True, "extracted": rows, "row_count": len(rows)}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def execute_nonquery(self, sql: str, params="") -> Dict[str, Any]:
        if self.dry_run:
            log.info(f"DRY RUN — would execute: {sql}")
            return {"success": True, "dry_run": True, "sql": sql}
        try:
            engine = self._get_engine()
            param_dict = self._parse_params(params)
            with engine.begin() as conn:
                from sqlalchemy import text
                result = conn.execute(text(sql), param_dict)
            return {"success": True, "rows_affected": result.rowcount}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def execute_scalar(self, sql: str, params: str = "") -> Dict[str, Any]:
        result = self.execute_query(sql, params)
        if result.get("success") and result.get("extracted"):
            first_row = result["extracted"][0]
            first_val = next(iter(first_row.values()), None)
            return {"success": True, "extracted": first_val}
        return result

    def nl_query(self, question: str, context: str = "") -> Dict[str, Any]:
        """Natural language → SQL → execute → return results."""
        try:
            schema = self.get_schema("", "").get("extracted", "")
            from framework.utils.llm import call_llm
            import json
            system = (
                "You are a SQL expert. Convert the natural language question to a SQL query. "
                "Return JSON: {\"sql\": \"SELECT ...\", \"explanation\": \"...\"}. "
                "Always use parameterized queries where values are from user input."
            )
            user = f"Database schema:\n{schema}\n\nQuestion: {question}\nContext: {context}"
            raw = call_llm(system=system, user=user, json_response=True, temperature=0.0)
            result = json.loads(raw)
            sql = result.get("sql", "")
            if not sql:
                return {"success": False, "error": "LLM could not generate SQL"}
            log.info(f"NL→SQL: {sql}")
            return self.execute_query(sql)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def bulk_insert(self, table: str, json_rows) -> Dict[str, Any]:
        try:
            import json
            # "$ref:varname" hands a live list-of-dicts straight through (the
            # bulk-export use case — a scraped table going into the DB in one
            # call); a plain JSON string is still accepted as before.
            rows = json_rows if isinstance(json_rows, list) else json.loads(json_rows)
            engine = self._get_engine()
            from sqlalchemy import text
            with engine.begin() as conn:
                conn.execute(
                    text(f"INSERT INTO {table} ({','.join(rows[0].keys())}) VALUES ({','.join(':'+k for k in rows[0].keys())})"),
                    rows,
                )
            return {"success": True, "rows_inserted": len(rows)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_tables(self, _="", __="") -> Dict[str, Any]:
        try:
            from sqlalchemy import inspect
            inspector = inspect(self._get_engine())
            tables = inspector.get_table_names()
            return {"success": True, "extracted": tables}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_schema(self, _="", __="") -> Dict[str, Any]:
        try:
            from sqlalchemy import inspect, text
            inspector = inspect(self._get_engine())
            schema_parts = []
            for table in inspector.get_table_names():
                cols = inspector.get_columns(table)
                col_defs = ", ".join(f"{c['name']} {c['type']}" for c in cols)
                schema_parts.append(f"TABLE {table} ({col_defs})")
            return {"success": True, "extracted": "\n".join(schema_parts)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def call_stored_proc(self, proc_name: str, params="") -> Dict[str, Any]:
        try:
            from sqlalchemy import text
            param_dict = self._parse_params(params)
            with self._get_engine().begin() as conn:
                result = conn.execute(text(f"EXEC {proc_name}"), param_dict)
            try:
                rows = [dict(row._mapping) for row in result]
                return {"success": True, "extracted": rows}
            except Exception:
                return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _transaction(self, action: str) -> Dict[str, Any]:
        # Transaction management is handled implicitly by SQLAlchemy engine.begin()
        return {"success": True, "action": action}

    def _get_engine(self):
        if self._engine is None:
            from sqlalchemy import create_engine
            self._engine = create_engine(
                self.db_url,
                pool_size=5,
                max_overflow=10,
                pool_timeout=30,
                pool_pre_ping=True,
            )
        return self._engine
