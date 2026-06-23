"""
SQLite Database Manager — Checkpoint & Resume Engine
Every page status, locator, test result, and healing attempt is persisted here.
Resume a session at any time with the same session_id.
"""
import sqlite3
import json
import os
from datetime import datetime
from contextlib import contextmanager

DB_PATH = os.environ.get("DB_PATH", "automation.db")


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema Migration Registry ─────────────────────────────────────────────────
# Each entry: (table, column, sql_type, default)
# Any column missing from an existing DB is added automatically on startup.
_MIGRATIONS: list[tuple] = [
    ("page_flow",       "page_title",        "TEXT",    None),
    ("dom_registry",    "element_type",      "TEXT",    "'unknown'"),
    ("dom_registry",    "verified",          "INTEGER", "0"),
    ("best_code",       "conftest_code",     "TEXT",    None),
    ("dom_registry",    "all_locators_json", "TEXT",    None),
    ("dom_registry",    "snapshot_json",     "TEXT",    None),
    # Scenario enrichment: title, description, expected outcome, type stored as JSON
    ("scenario_results", "meta_json",        "TEXT",    None),
    # FlowPlan session linkage
    ("flow_plans",       "session_id",       "TEXT",    None),
]


def _apply_schema_migrations(conn):
    """Add any columns that exist in _MIGRATIONS but are missing from the live DB."""
    for table, column, col_type, default in _MIGRATIONS:
        # PRAGMA table_info returns rows: (cid, name, type, notnull, dflt_value, pk)
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            default_clause = f" DEFAULT {default}" if default is not None else ""
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}{default_clause}")
            print(f"[DB migrate] Added column {table}.{column} {col_type}{default_clause}")


def init_db():
    """Create all tables if they don't exist."""
    with get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                start_url  TEXT NOT NULL,
                input_json TEXT NOT NULL,
                status     TEXT DEFAULT 'RUNNING',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS page_flow (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id   TEXT NOT NULL,
                page_index   INTEGER NOT NULL,
                page_name    TEXT NOT NULL,
                url_pattern  TEXT,
                page_title   TEXT,
                steps_json   TEXT,
                status       TEXT DEFAULT 'PENDING',
                validated_at TEXT,
                UNIQUE(session_id, page_index)
            );

            CREATE TABLE IF NOT EXISTS dom_registry (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id   TEXT NOT NULL,
                page_name    TEXT NOT NULL,
                element_id   TEXT,
                label        TEXT,
                locator      TEXT,
                score        INTEGER,
                element_type TEXT,
                verified     INTEGER DEFAULT 0,
                created_at   TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS test_data (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  TEXT NOT NULL,
                page_name   TEXT NOT NULL,
                scenario    TEXT,
                data_json   TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS best_code (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id   TEXT NOT NULL,
                page_name    TEXT NOT NULL,
                passed_count INTEGER DEFAULT 0,
                total_tests  INTEGER DEFAULT 0,
                pom_code     TEXT,
                test_code    TEXT,
                conftest_code TEXT,
                saved_at     TEXT DEFAULT (datetime('now')),
                UNIQUE(session_id, page_name)
            );

            CREATE TABLE IF NOT EXISTS test_results (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  TEXT NOT NULL,
                page_name   TEXT NOT NULL,
                attempt     INTEGER,
                passed      INTEGER DEFAULT 0,
                failed      INTEGER DEFAULT 0,
                skipped     INTEGER DEFAULT 0,
                output      TEXT,
                ran_at      TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS healing_log (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id    TEXT NOT NULL,
                page_name     TEXT NOT NULL,
                attempt       INTEGER,
                errors_found  TEXT,
                fixes_applied TEXT,
                created_at    TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS locator_history (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                locator_value  TEXT NOT NULL UNIQUE,
                success_count  INTEGER DEFAULT 0,
                failure_count  INTEGER DEFAULT 0,
                last_used      TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS agent_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                agent      TEXT,
                page_name  TEXT,
                message    TEXT,
                level      TEXT DEFAULT 'INFO',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS defects (
                id                   INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id           TEXT NOT NULL,
                page_name            TEXT NOT NULL,
                bug_id               TEXT NOT NULL,
                title                TEXT,
                severity             TEXT,
                root_cause           TEXT,
                confidence           REAL,
                is_real_defect       INTEGER DEFAULT 1,
                historical_occurrences INTEGER DEFAULT 0,
                error_type           TEXT,
                error_message        TEXT,
                failed_selector      TEXT,
                screenshot_path      TEXT,
                evidence_json        TEXT,
                report_json          TEXT,
                created_at           TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS defect_history (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                signature    TEXT NOT NULL UNIQUE,
                bug_id       TEXT,
                severity     TEXT,
                hit_count    INTEGER DEFAULT 1,
                last_seen    TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS flow_plans (
                flow_id      TEXT PRIMARY KEY,
                session_id   TEXT,
                raw_goal     TEXT NOT NULL,
                start_url    TEXT NOT NULL,
                nodes_json   TEXT NOT NULL,
                created_at   TEXT DEFAULT (datetime('now')),
                updated_at   TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS scenario_results (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id   TEXT NOT NULL,
                page_name    TEXT NOT NULL,
                attempt      INTEGER DEFAULT 1,
                test_name    TEXT NOT NULL,
                scenario     TEXT,
                result       TEXT,
                duration_s   REAL DEFAULT 0,
                test_data_json TEXT,
                error_detail TEXT,
                created_at   TEXT DEFAULT (datetime('now'))
            );

            -- Saved Config Templates --

            CREATE TABLE IF NOT EXISTS saved_templates (
                template_id  TEXT PRIMARY KEY,
                name         TEXT NOT NULL,
                description  TEXT DEFAULT '',
                config_json  TEXT NOT NULL,
                created_at   TEXT DEFAULT (datetime('now')),
                updated_at   TEXT DEFAULT (datetime('now'))
            );

            -- Agentic Pipeline Tables --

            CREATE TABLE IF NOT EXISTS app_knowledge_graph (
                app_domain  TEXT PRIMARY KEY,
                graph_json  TEXT NOT NULL,
                updated_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS agentic_step_results (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  TEXT NOT NULL,
                page_name   TEXT NOT NULL,
                row_idx     INTEGER DEFAULT 0,
                step_num    INTEGER DEFAULT 0,
                action      TEXT,
                target      TEXT,
                success     INTEGER DEFAULT 0,
                heal_stage  INTEGER DEFAULT 0,
                error_type  TEXT,
                error_msg   TEXT,
                selector    TEXT,
                strategy    TEXT,
                ran_at      TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS agentic_defects (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id   TEXT NOT NULL,
                page_name    TEXT NOT NULL,
                defect_id    TEXT NOT NULL UNIQUE,
                fingerprint  TEXT NOT NULL,
                severity     TEXT,
                confidence   REAL,
                error_type   TEXT,
                root_cause   TEXT,
                action       TEXT,
                target       TEXT,
                auto_report  INTEGER DEFAULT 0,
                heal_stages  INTEGER DEFAULT 0,
                evidence_json TEXT,
                created_at   TEXT DEFAULT (datetime('now'))
            );
        """)
        # Apply any column additions that postdate the current DB file
        _apply_schema_migrations(conn)


# ── Session ──────────────────────────────────────────────────────────────────

def create_session(session_id: str, start_url: str, input_data: dict):
    with get_conn() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO sessions(session_id,start_url,input_json,status,updated_at)
               VALUES(?,?,?,'RUNNING',datetime('now'))""",
            (session_id, start_url, json.dumps(input_data))
        )


def update_session_status(session_id: str, status: str):
    with get_conn() as conn:
        conn.execute(
            "UPDATE sessions SET status=?, updated_at=datetime('now') WHERE session_id=?",
            (status, session_id)
        )


def get_session(session_id: str):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id=?", (session_id,)
        ).fetchone()
        return dict(row) if row else None


def list_sessions():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT session_id,start_url,status,created_at,updated_at FROM sessions ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def delete_session(session_id: str):
    with get_conn() as conn:
        for table in ["sessions", "page_flow", "dom_registry", "test_data",
                       "best_code", "test_results", "healing_log", "agent_log"]:
            conn.execute(f"DELETE FROM {table} WHERE session_id=?", (session_id,))


# ── Page Flow ─────────────────────────────────────────────────────────────────

def upsert_page(session_id, page_index, page_name, url_pattern, steps):
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO page_flow(session_id,page_index,page_name,url_pattern,steps_json,status)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(session_id,page_index) DO UPDATE SET
              page_name=excluded.page_name,
              url_pattern=excluded.url_pattern,
              steps_json=excluded.steps_json
        """, (session_id, page_index, page_name, url_pattern, json.dumps(steps), "PENDING"))


def get_pages(session_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM page_flow WHERE session_id=? ORDER BY page_index",
            (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def update_page_status(session_id, page_name, status):
    with get_conn() as conn:
        validated_at = datetime.now().isoformat() if status == "VALIDATED" else None
        conn.execute("""
            UPDATE page_flow SET status=?, validated_at=?
            WHERE session_id=? AND page_name=?
        """, (status, validated_at, session_id, page_name))


def update_page_steps(session_id, page_name, steps: list):
    """Persist enriched (decomposed) steps back to page_flow."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE page_flow SET steps_json=? WHERE session_id=? AND page_name=?",
            (json.dumps(steps), session_id, page_name)
        )


def save_dom_meta(session_id, page_name, final_url, page_title):
    """Store the URL and title actually reached during DOM scan."""
    with get_conn() as conn:
        conn.execute("""
            UPDATE page_flow SET url_pattern=?, page_title=?
            WHERE session_id=? AND page_name=?
        """, (final_url, page_title, session_id, page_name))


def get_resume_point(session_id):
    """Return index of first non-VALIDATED page."""
    pages = get_pages(session_id)
    for p in pages:
        if p["status"] != "VALIDATED":
            return p["page_index"], p["page_name"]
    return None, None


# ── DOM Registry ──────────────────────────────────────────────────────────────

def save_locators(session_id, page_name, locators: list):
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM dom_registry WHERE session_id=? AND page_name=?",
            (session_id, page_name)
        )
        for loc in locators:
            conn.execute("""
                INSERT INTO dom_registry
                  (session_id,page_name,element_id,label,locator,score,element_type,verified,
                   all_locators_json,snapshot_json)
                VALUES(?,?,?,?,?,?,?,?,?,?)
            """, (session_id, page_name,
                  loc.get("id"), loc.get("label"), loc.get("locator"),
                  loc.get("score", 0), loc.get("type", "unknown"), loc.get("verified", 0),
                  json.dumps(loc.get("all_locators", [])),
                  json.dumps(loc.get("snapshot", {}))))


def get_locators(session_id, page_name):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM dom_registry WHERE session_id=? AND page_name=? ORDER BY score DESC",
            (session_id, page_name)
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            # Normalize: agents use 'type'; DB column is 'element_type'. Expose both.
            d.setdefault("type", d.get("element_type", "unknown"))
            # Parse ranked locator list for the Execution + Fallback Engine
            raw_all = d.get("all_locators_json")
            try:
                d["all_locators"] = json.loads(raw_all) if raw_all else []
            except Exception:
                d["all_locators"] = []
            # Parse element snapshot for the Self-Healing Engine
            raw_snap = d.get("snapshot_json")
            try:
                d["snapshot"] = json.loads(raw_snap) if raw_snap else {}
            except Exception:
                d["snapshot"] = {}
            result.append(d)
        return result


# ── Locator History (Historical Success Tracking) ────────────────────────────

def record_locator_use(locator_value: str, success: bool) -> None:
    """
    Update the historical success/failure counter for a locator selector.
    Called by the execution engine each time a locator is tried in a real test.
    """
    with get_conn() as conn:
        if success:
            conn.execute("""
                INSERT INTO locator_history(locator_value, success_count, failure_count, last_used)
                VALUES(?, 1, 0, datetime('now'))
                ON CONFLICT(locator_value) DO UPDATE SET
                  success_count = success_count + 1,
                  last_used     = datetime('now')
            """, (locator_value,))
        else:
            conn.execute("""
                INSERT INTO locator_history(locator_value, success_count, failure_count, last_used)
                VALUES(?, 0, 1, datetime('now'))
                ON CONFLICT(locator_value) DO UPDATE SET
                  failure_count = failure_count + 1,
                  last_used     = datetime('now')
            """, (locator_value,))


def get_locator_success_rate(locator_value: str) -> float:
    """
    Return the historical success rate for a locator selector (0.0 – 1.0).
    Returns 0.5 (neutral) when no history exists yet.
    Used by enhanced_score() in locator_engine to weight historical_success.
    """
    with get_conn() as conn:
        row = conn.execute(
            "SELECT success_count, failure_count FROM locator_history WHERE locator_value=?",
            (locator_value,)
        ).fetchone()
    if not row:
        return 0.5   # no history — neutral score
    total = row["success_count"] + row["failure_count"]
    if total == 0:
        return 0.5
    return row["success_count"] / total


# ── Test Data ─────────────────────────────────────────────────────────────────

def save_test_data(session_id, page_name, scenario, data):
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO test_data(session_id,page_name,scenario,data_json)
            VALUES(?,?,?,?)
        """, (session_id, page_name, scenario, json.dumps(data)))


def get_test_data(session_id, page_name):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM test_data WHERE session_id=? AND page_name=? ORDER BY id",
            (session_id, page_name)
        ).fetchall()
        return [dict(r) for r in rows]


# ── Best Code ─────────────────────────────────────────────────────────────────

def save_best_code(session_id, page_name, passed, total, pom_code, test_code, conftest_code=""):
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT passed_count FROM best_code WHERE session_id=? AND page_name=?",
            (session_id, page_name)
        ).fetchone()
        if existing is None or passed > existing["passed_count"]:
            conn.execute("""
                INSERT INTO best_code
                  (session_id,page_name,passed_count,total_tests,pom_code,test_code,conftest_code,saved_at)
                VALUES(?,?,?,?,?,?,?,datetime('now'))
                ON CONFLICT(session_id,page_name) DO UPDATE SET
                  passed_count=excluded.passed_count,
                  total_tests=excluded.total_tests,
                  pom_code=excluded.pom_code,
                  test_code=excluded.test_code,
                  conftest_code=excluded.conftest_code,
                  saved_at=excluded.saved_at
            """, (session_id, page_name, passed, total, pom_code, test_code, conftest_code))
            return True
    return False


def get_best_code(session_id, page_name):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM best_code WHERE session_id=? AND page_name=?",
            (session_id, page_name)
        ).fetchone()
        return dict(row) if row else None


def get_all_best_code(session_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM best_code WHERE session_id=? ORDER BY page_name",
            (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


# ── Test Results ──────────────────────────────────────────────────────────────

def save_test_result(session_id, page_name, attempt, passed, failed, skipped, output):
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO test_results(session_id,page_name,attempt,passed,failed,skipped,output)
            VALUES(?,?,?,?,?,?,?)
        """, (session_id, page_name, attempt, passed, failed, skipped, output))


def get_test_results(session_id, page_name=None):
    with get_conn() as conn:
        if page_name:
            rows = conn.execute(
                "SELECT * FROM test_results WHERE session_id=? AND page_name=? ORDER BY attempt",
                (session_id, page_name)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM test_results WHERE session_id=? ORDER BY page_name,attempt",
                (session_id,)
            ).fetchall()
        return [dict(r) for r in rows]


# ── Healing Log ───────────────────────────────────────────────────────────────

def save_healing_log(session_id, page_name, attempt, errors, fixes):
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO healing_log(session_id,page_name,attempt,errors_found,fixes_applied)
            VALUES(?,?,?,?,?)
        """, (session_id, page_name, attempt, json.dumps(errors), json.dumps(fixes)))


def get_healing_log(session_id, page_name=None):
    with get_conn() as conn:
        if page_name:
            rows = conn.execute(
                "SELECT * FROM healing_log WHERE session_id=? AND page_name=? ORDER BY attempt",
                (session_id, page_name)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM healing_log WHERE session_id=? ORDER BY page_name,attempt",
                (session_id,)
            ).fetchall()
        return [dict(r) for r in rows]


# ── Agent Log ─────────────────────────────────────────────────────────────────

def log(session_id, agent, message, page_name=None, level="INFO"):
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO agent_log(session_id,agent,page_name,message,level)
            VALUES(?,?,?,?,?)
        """, (session_id, agent, page_name, message, level))


def get_logs(session_id, limit=200):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT agent,page_name,message,level,created_at
            FROM agent_log WHERE session_id=?
            ORDER BY created_at DESC LIMIT ?
        """, (session_id, limit)).fetchall()
        return [dict(r) for r in rows]


# ── Full Summary ──────────────────────────────────────────────────────────────

def get_session_summary(session_id):
    session = get_session(session_id)
    if not session:
        return None
    pages = get_pages(session_id)
    total_passed = 0
    total_tests = 0
    summary_pages = []
    for p in pages:
        results = get_test_results(session_id, p["page_name"])
        best = get_best_code(session_id, p["page_name"])
        healing = get_healing_log(session_id, p["page_name"])
        bp = best["passed_count"] if best else 0
        bt = best["total_tests"] if best else 0
        total_passed += bp
        total_tests += bt
        summary_pages.append({
            "page_name": p["page_name"],
            "page_index": p["page_index"],
            "status": p["status"],
            "validated_at": p["validated_at"],
            "total_attempts": len(results),
            "healing_attempts": len(healing),
            "best_passed": bp,
            "best_total": bt,
            "pass_rate": round(bp / bt * 100, 1) if bt > 0 else 0,
        })
    health = round(total_passed / total_tests * 100, 1) if total_tests > 0 else 0
    return {
        "session": session,
        "pages": summary_pages,
        "total_passed": total_passed,
        "total_tests": total_tests,
        "health_score": health,
    }


# ── Defect Analysis ────────────────────────────────────────────────────────────

def save_defect(session_id: str, page_name: str, report: dict) -> None:
    """Persist a full defect report. Upserts by bug_id."""
    ev = report.get("evidence", {})
    with get_conn() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO defects
              (session_id, page_name, bug_id, title, severity, root_cause,
               confidence, is_real_defect, historical_occurrences,
               error_type, error_message, failed_selector, screenshot_path,
               evidence_json, report_json, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            session_id, page_name,
            report.get("bug_id") or "",
            (report.get("title") or "")[:200],
            report.get("severity") or "",
            report.get("root_cause") or "",
            report.get("confidence") or 0.0,
            int(report.get("is_real_defect") or True),
            report.get("historical_occurrences") or 0,
            report.get("error_type") or "",
            (report.get("error_message") or "")[:500],
            (report.get("failed_selector") or "")[:200],
            (ev.get("visual") or {}).get("screenshot_path") or "",
            json.dumps(ev),
            json.dumps(report),
            report.get("created_at") or datetime.now().isoformat(),
        ))


def get_defects(session_id: str, page_name: str = None) -> list:
    """Return all defect reports for a session (optionally filtered by page)."""
    with get_conn() as conn:
        if page_name:
            rows = conn.execute(
                "SELECT * FROM defects WHERE session_id=? AND page_name=? ORDER BY severity DESC, confidence DESC",
                (session_id, page_name)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM defects WHERE session_id=? ORDER BY severity DESC, confidence DESC",
                (session_id,)
            ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        try:
            parsed = json.loads(d.get("report_json") or "{}")
            d["report"] = parsed if isinstance(parsed, dict) else {}
        except Exception:
            d["report"] = {}
        try:
            parsed = json.loads(d.get("evidence_json") or "{}")
            d["evidence"] = parsed if isinstance(parsed, dict) else {}
        except Exception:
            d["evidence"] = {}
        result.append(d)
    return result


def increment_defect_history(signature: str, bug_id: str, severity: str) -> None:
    """Upsert defect signature hit count."""
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO defect_history (signature, bug_id, severity, hit_count, last_seen)
            VALUES (?, ?, ?, 1, datetime('now'))
            ON CONFLICT(signature) DO UPDATE SET
              hit_count = hit_count + 1,
              last_seen = datetime('now')
        """, (signature, bug_id, severity))


def get_defect_history_count(signature: str) -> int:
    """Return how many times this defect signature has been seen before."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT hit_count FROM defect_history WHERE signature=?", (signature,)
        ).fetchone()
    return row["hit_count"] if row else 0


# ── Scenario Results ───────────────────────────────────────────────────────────

def save_scenario_results(session_id: str, page_name: str,
                           attempt: int, results: list) -> None:
    """Persist per-test-function scenario results including rich metadata."""
    with get_conn() as conn:
        for r in results:
            meta = {
                "title":            r.get("title", ""),
                "description":      r.get("description", ""),
                "expected_outcome": r.get("expected_outcome", ""),
                "scenario_type":    r.get("scenario_type", ""),
                "fields_to_target": r.get("fields_to_target", []),
                "priority":         r.get("priority", 3),
            }
            conn.execute("""
                INSERT INTO scenario_results
                  (session_id, page_name, attempt, test_name, scenario,
                   result, duration_s, test_data_json, error_detail, meta_json)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                session_id, page_name, attempt,
                r.get("test_name", ""),
                r.get("scenario", ""),
                r.get("result", "UNKNOWN"),
                r.get("duration_s", 0.0),
                json.dumps(r.get("test_data", {})),
                r.get("error_detail", ""),
                json.dumps(meta),
            ))


# ── Knowledge Graph (Agentic) ─────────────────────────────────────────────────

def upsert_knowledge_graph(app_domain: str, payload: dict) -> None:
    """Persist the Application Knowledge Graph for a domain."""
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO app_knowledge_graph (app_domain, graph_json, updated_at)
            VALUES (?, ?, datetime('now'))
            ON CONFLICT(app_domain) DO UPDATE SET
              graph_json = excluded.graph_json,
              updated_at = datetime('now')
        """, (app_domain, json.dumps(payload)))


def get_knowledge_graph(app_domain: str):
    """Return the knowledge graph payload dict, or None if not found."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT graph_json FROM app_knowledge_graph WHERE app_domain=?",
            (app_domain,)
        ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["graph_json"])
    except Exception:
        return None


# ── Agentic Step Results ──────────────────────────────────────────────────────

def save_agentic_step(session_id: str, page_name: str, row_idx: int,
                       step: dict) -> None:
    """Persist a single agentic step result."""
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO agentic_step_results
              (session_id, page_name, row_idx, step_num, action, target,
               success, heal_stage, error_type, error_msg, selector, strategy)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            session_id, page_name, row_idx,
            step.get("step", 0), step.get("action", ""), step.get("target", ""),
            int(step.get("success", False)),
            step.get("_heal_stage", 0),
            step.get("error_type", ""), step.get("error", "")[:300],
            step.get("_selector", ""), step.get("_strategy", ""),
        ))


# ── Agentic Defects ───────────────────────────────────────────────────────────

def save_agentic_defect(session_id: str, page_name: str, defect) -> None:
    """Persist an AgenticDefect."""
    with get_conn() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO agentic_defects
              (session_id, page_name, defect_id, fingerprint, severity, confidence,
               error_type, root_cause, action, target, auto_report, heal_stages,
               evidence_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            session_id, page_name,
            defect.defect_id, defect.fingerprint,
            defect.severity, defect.confidence,
            defect.error_type, defect.root_cause,
            defect.action, defect.target,
            int(defect.auto_report), defect.heal_stages,
            json.dumps(defect.evidence),
        ))


def get_agentic_defects(session_id: str, page_name: str = None) -> list:
    with get_conn() as conn:
        if page_name:
            rows = conn.execute(
                "SELECT * FROM agentic_defects WHERE session_id=? AND page_name=? "
                "ORDER BY confidence DESC",
                (session_id, page_name)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agentic_defects WHERE session_id=? ORDER BY confidence DESC",
                (session_id,)
            ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        try:
            d["evidence"] = json.loads(d.get("evidence_json") or "[]")
        except Exception:
            d["evidence"] = []
        result.append(d)
    return result


# ── Flow Plans ────────────────────────────────────────────────────────────────

def save_flow_plan(flow_plan: dict, session_id: str = None) -> None:
    """Persist a FlowPlan dict (upsert by flow_id)."""
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO flow_plans (flow_id, session_id, raw_goal, start_url, nodes_json, updated_at)
            VALUES (?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(flow_id) DO UPDATE SET
              session_id  = excluded.session_id,
              raw_goal    = excluded.raw_goal,
              start_url   = excluded.start_url,
              nodes_json  = excluded.nodes_json,
              updated_at  = datetime('now')
        """, (
            flow_plan["flow_id"],
            session_id or flow_plan.get("session_id"),
            flow_plan.get("raw_goal", ""),
            flow_plan.get("start_url", ""),
            json.dumps(flow_plan.get("nodes", [])),
        ))


def get_flow_plan(flow_id: str) -> dict | None:
    """Return a FlowPlan dict by flow_id, or None if not found."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM flow_plans WHERE flow_id=?", (flow_id,)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["nodes"] = json.loads(d.get("nodes_json") or "[]")
    except Exception:
        d["nodes"] = []
    return d


def list_flow_plans(limit: int = 100) -> list:
    """
    Return summary rows for all saved flow plans, newest first.
    Each row: {flow_id, session_id, raw_goal, start_url, node_count, updated_at}
    """
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT flow_id, session_id, raw_goal, start_url,
                   json_array_length(nodes_json) AS node_count,
                   updated_at
            FROM flow_plans
            ORDER BY updated_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
    return [dict(r) for r in rows]


# ── Saved Config Templates ────────────────────────────────────────────────────

def save_template(name: str, config: dict, description: str = "") -> str:
    """
    Persist a pipeline config as a reusable template.
    Credentials are stripped before storage — callers must re-supply them at run time.

    Returns the generated template_id.
    """
    import uuid as _uuid
    template_id = str(_uuid.uuid4())[:8]
    safe_config = {k: v for k, v in config.items() if k != "credentials"}
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO saved_templates (template_id, name, description, config_json)
            VALUES (?, ?, ?, ?)
        """, (template_id, name.strip()[:120], description.strip()[:500],
              json.dumps(safe_config)))
    return template_id


def get_template(template_id: str) -> dict | None:
    """Return a template dict, or None if not found."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM saved_templates WHERE template_id=?", (template_id,)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["config"] = json.loads(d.get("config_json") or "{}")
    except Exception:
        d["config"] = {}
    return d


def list_templates() -> list:
    """Return summary rows for all saved templates, newest first."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT template_id, name, description,
                   json_extract(config_json, '$.start_url') AS start_url,
                   json_array_length(json_extract(config_json, '$.pages')) AS page_count,
                   created_at, updated_at
            FROM saved_templates
            ORDER BY updated_at DESC
        """).fetchall()
    return [dict(r) for r in rows]


def update_template(template_id: str, name: str = None,
                    description: str = None, config: dict = None) -> bool:
    """Partial update — only supplied fields are changed. Returns True if found."""
    tpl = get_template(template_id)
    if not tpl:
        return False
    new_name   = (name.strip()[:120]  if name        is not None else tpl["name"])
    new_desc   = (description.strip()[:500] if description is not None else tpl["description"])
    merged_cfg = tpl["config"]
    if config is not None:
        safe = {k: v for k, v in config.items() if k != "credentials"}
        merged_cfg.update(safe)
    with get_conn() as conn:
        conn.execute("""
            UPDATE saved_templates
               SET name=?, description=?, config_json=?, updated_at=datetime('now')
             WHERE template_id=?
        """, (new_name, new_desc, json.dumps(merged_cfg), template_id))
    return True


def delete_template(template_id: str) -> bool:
    """Delete a template. Returns True if a row was removed."""
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM saved_templates WHERE template_id=?", (template_id,)
        )
    return cur.rowcount > 0


def get_scenario_results(session_id: str, page_name: str = None) -> list:
    """Return scenario results, latest attempt per test_name."""
    with get_conn() as conn:
        if page_name:
            rows = conn.execute("""
                SELECT sr.* FROM scenario_results sr
                INNER JOIN (
                  SELECT test_name, page_name, MAX(attempt) as max_att
                  FROM scenario_results WHERE session_id=? AND page_name=?
                  GROUP BY test_name, page_name
                ) latest ON sr.test_name=latest.test_name
                         AND sr.page_name=latest.page_name
                         AND sr.attempt=latest.max_att
                WHERE sr.session_id=? AND sr.page_name=?
                ORDER BY sr.result DESC, sr.test_name
            """, (session_id, page_name, session_id, page_name)).fetchall()
        else:
            rows = conn.execute("""
                SELECT sr.* FROM scenario_results sr
                INNER JOIN (
                  SELECT test_name, page_name, MAX(attempt) as max_att
                  FROM scenario_results WHERE session_id=?
                  GROUP BY test_name, page_name
                ) latest ON sr.test_name=latest.test_name
                         AND sr.page_name=latest.page_name
                         AND sr.attempt=latest.max_att
                WHERE sr.session_id=?
                ORDER BY sr.page_name, sr.result DESC, sr.test_name
            """, (session_id, session_id)).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        try:
            d["test_data"] = json.loads(d.get("test_data_json") or "{}")
        except Exception:
            d["test_data"] = {}
        try:
            meta = json.loads(d.get("meta_json") or "{}")
            d["title"]            = meta.get("title", "")
            d["description"]      = meta.get("description", "")
            d["expected_outcome"] = meta.get("expected_outcome", "")
            d["scenario_type"]    = meta.get("scenario_type", d.get("scenario", ""))
            d["fields_to_target"] = meta.get("fields_to_target", [])
            d["priority"]         = meta.get("priority", 3)
        except Exception:
            d.setdefault("title", "")
            d.setdefault("description", "")
            d.setdefault("expected_outcome", "")
            d.setdefault("scenario_type", "")
            d.setdefault("fields_to_target", [])
            d.setdefault("priority", 3)
        result.append(d)
    return result
