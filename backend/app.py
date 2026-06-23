"""
Flask API Server
REST + SSE endpoints for the Enterprise UI Automation Framework.
"""
import json
import re
import time
import uuid
import os
import shutil
import zipfile
from pathlib import Path

from flask import Flask, request, jsonify, Response, send_from_directory, send_file
from flask_cors import CORS
from dotenv import load_dotenv

load_dotenv()

import database as db
import pipeline as orch
from input_parser import process_user_input, build_config, validate_config

db.init_db()
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = (BASE_DIR / "../frontend").resolve()

print("BASE_DIR =", BASE_DIR)
print("FRONTEND_DIR =", FRONTEND_DIR)
print("INDEX EXISTS =", (FRONTEND_DIR / "index.html").exists())
app = Flask(
    __name__,
    static_folder=str(FRONTEND_DIR),
    static_url_path=""
)
CORS(app, origins="*")

os.makedirs("output", exist_ok=True)
os.makedirs("reports", exist_ok=True)

# ── Static files ──────────────────────────────────────────────────────────────

@app.route("/")
def index():
    print("Frontend dir:", FRONTEND_DIR)
    print("Index exists:", (FRONTEND_DIR / "index.html").exists())

    if (FRONTEND_DIR / "index.html").exists():
        return send_from_directory(FRONTEND_DIR, "index.html")

    return "<h1>UI Automation API Running</h1><p>Frontend not found — serve separately.</p>"


@app.route("/<path:path>")
def static_files(path):
    if (FRONTEND_DIR / path).exists():
        return send_from_directory(FRONTEND_DIR, path)

    if (FRONTEND_DIR / "index.html").exists():
        return send_from_directory(FRONTEND_DIR, "index.html")

    return jsonify({"error": "Not found"}), 404

# ── Health ────────────────────────────────────────────────────────────────────

@app.route("/api/health")
def health():
    return jsonify({
        "status": "ok",
        "llm": "groq" if orch.HAS_LLM else "stub",
        "version": "2.0.0"
    })


# ── Input Parsing & Validation ────────────────────────────────────────────────

@app.route("/api/parse", methods=["POST"])
def parse_input():
    """Parse user input (passage or JSON). Returns structured config."""
    body = request.json or {}
    user_input = body.get("input", "")

    if not user_input.strip():
        return jsonify({"error": "No input provided"}), 400

    config, missing, raw_data = process_user_input(user_input)

    if missing:
        return jsonify({
            "status": "incomplete",
            "missing_fields": missing,
            "partial_config": raw_data,
        })

    return jsonify({
        "status": "complete",
        "config": config.to_dict(),
        "missing_fields": [],
    })


@app.route("/api/parse/llm", methods=["POST"])
def parse_input_llm():
    """Parse free-form text using LLM — extracts URL, steps, credentials automatically."""
    body = request.json or {}
    user_input = body.get("input", "")

    if not user_input.strip():
        return jsonify({"error": "No input provided"}), 400

    from input_parser import parse_with_llm
    data = parse_with_llm(user_input)
    data, missing = validate_config(data)

    if missing:
        return jsonify({
            "status": "incomplete",
            "missing_fields": missing,
            "partial_config": data,
        })

    config = build_config(data)
    return jsonify({
        "status": "complete",
        "config": config.to_dict(),
        "missing_fields": [],
    })


@app.route("/api/parse/agent", methods=["POST"])
def parse_agent_config():
    """
    LLM-enriched planning preview for the Autonomous Agent pipeline.
    Takes: { url, goal, credentials, test_data }
    Returns: { config, enriched_goal, expected_flow, required_fields, suggested_steps, llm_used }
    """
    body        = request.json or {}
    url         = (body.get("url", "") or "").strip()
    goal        = (body.get("goal", "") or "").strip()
    credentials = body.get("credentials", {}) or {}
    test_data   = body.get("test_data", {}) or {}

    if not url:
        return jsonify({"error": "url is required"}), 400
    if not goal:
        return jsonify({"error": "goal is required"}), 400

    if not url.startswith("http"):
        url = "https://" + url

    enriched = _enrich_agent_goal(url, goal, credentials, test_data)

    config = {
        "start_url":      url,
        "credentials":    credentials,
        "goal":           enriched.get("refined_goal", goal),
        "test_data":      test_data,
        "pages":          [],
        "execution_mode": "agentic",
        "headless":       True,
    }
    return jsonify({
        "config":          config,
        "enriched_goal":   enriched.get("refined_goal", goal),
        "expected_flow":   enriched.get("expected_flow", []),
        "required_fields": enriched.get("required_fields", []),
        "suggested_steps": enriched.get("suggested_steps", []),
        "llm_used":        orch.HAS_LLM,
    })


def _enrich_agent_goal(url: str, goal: str, credentials: dict, test_data: dict) -> dict:
    """Use LLM to structure the agent goal. Falls back to heuristic."""
    _PROMPT = f"""You are a QA automation planning expert. Given a test goal, create a structured plan.

URL: {url}
GOAL: {goal}
TEST DATA KEYS: {list(test_data.keys()) if test_data else []}
HAS CREDENTIALS: {bool(credentials)}

Return ONLY a JSON object (no markdown):
{{
  "refined_goal": "<clear, concise rewrite of the goal — 1-2 sentences>",
  "expected_flow": ["<page_type_1>", "<page_type_2>"],
  "required_fields": ["<field1>", "<field2>"],
  "suggested_steps": ["<step 1>", "<step 2>", "<step 3>"]
}}

expected_flow choices: login_page, dashboard_page, register_page, checkout_page, profile_page, form_page, search_results_page
required_fields: test data keys the agent will need (e.g. username, password, email)
suggested_steps: 3-8 ordered high-level actions the agent will execute"""

    try:
        from llm import call_llm, strip_fences, HAS_LLM
        if not HAS_LLM:
            raise ValueError("no LLM")
        raw = call_llm(_PROMPT, temperature=0.2)
        raw = strip_fences(raw)
        import re as _re
        m = _re.search(r'\{.*\}', raw, _re.DOTALL)
        if m:
            return json.loads(m.group())
    except Exception:
        pass

    return _heuristic_enrich(goal, credentials, test_data)


def _heuristic_enrich(goal: str, credentials: dict, test_data: dict) -> dict:
    """Heuristic fallback enrichment when LLM is unavailable."""
    g = goal.lower()

    flow = []
    if any(w in g for w in ("login", "sign in", "log in", "signin")):
        flow += ["login_page", "dashboard_page"]
    if any(w in g for w in ("register", "sign up", "create account", "signup")):
        flow.append("register_page")
    if any(w in g for w in ("checkout", "cart", "order", "purchase", "buy")):
        flow.append("checkout_page")
    if any(w in g for w in ("profile", "account", "settings")):
        flow.append("profile_page")
    if any(w in g for w in ("search", "find", "filter")):
        flow.append("search_results_page")
    if not flow:
        flow = ["form_page"]

    fields = list(test_data.keys()) if test_data else []
    if credentials:
        for k in ("username", "password"):
            if k not in fields:
                fields.append(k)

    steps = [f"Navigate to the target page"]
    if "login" in g or credentials:
        steps += ["Enter username", "Enter password", "Click the login button"]
    if "register" in g or "sign up" in g:
        steps += ["Fill in the registration form fields", "Submit the form"]
    if "checkout" in g:
        steps += ["Add item to cart", "Proceed to checkout", "Complete order"]
    steps.append("Verify the expected result is shown")

    return {
        "refined_goal":   goal,
        "expected_flow":  flow,
        "required_fields": fields,
        "suggested_steps": steps,
    }


@app.route("/api/flow/parse", methods=["POST"])
def parse_flow():
    """
    Convert a raw multi-page goal string into a structured FlowPlan.
    Body: { url: str, goal: str, session_id?: str }
    Returns: { flow_plan: FlowPlan }
    """
    body = request.json or {}
    url  = (body.get("url", "") or "").strip()
    goal = (body.get("goal", "") or "").strip()
    sid  = (body.get("session_id", "") or "").strip()

    if not url:
        return jsonify({"error": "url is required"}), 400
    if not goal:
        return jsonify({"error": "goal is required"}), 400
    if not url.startswith("http"):
        url = "https://" + url

    from agents.agentic.flow_parser import parse_flow as _parse_flow
    flow_plan = _parse_flow(goal, url, session_id=sid)

    db.save_flow_plan(flow_plan, session_id=sid or None)
    return jsonify({"flow_plan": flow_plan})


@app.route("/api/flows", methods=["GET"])
def list_flows():
    """List all saved flow plans (summary, newest first)."""
    plans = db.list_flow_plans(limit=200)
    return jsonify({"flows": plans})


@app.route("/api/flow/<flow_id>", methods=["GET"])
def get_flow(flow_id):
    """Return a full saved FlowPlan by flow_id (for loading into the composer)."""
    flow_plan = db.get_flow_plan(flow_id)
    if not flow_plan:
        return jsonify({"error": f"FlowPlan {flow_id!r} not found"}), 404
    return jsonify({"flow_plan": flow_plan})


@app.route("/api/flow/<flow_id>/node/<node_id>", methods=["PATCH"])
def update_flow_node(flow_id, node_id):
    """
    Edit a single node inside a persisted FlowPlan.
    Body: partial node fields to merge (steps, name, description, test_data, url_signal, etc.)
    Returns: { flow_plan: updated FlowPlan }
    """
    flow_plan = db.get_flow_plan(flow_id)
    if not flow_plan:
        return jsonify({"error": f"FlowPlan {flow_id!r} not found"}), 404

    updates = request.json or {}
    nodes = flow_plan.get("nodes", [])
    matched = False
    for node in nodes:
        if node.get("id") == node_id:
            node.update({k: v for k, v in updates.items() if k != "id"})
            matched = True
            break

    if not matched:
        return jsonify({"error": f"Node {node_id!r} not found in flow {flow_id!r}"}), 404

    flow_plan["nodes"] = nodes
    db.save_flow_plan(flow_plan)
    return jsonify({"flow_plan": flow_plan})


@app.route("/api/flow/<flow_id>/node/<node_id>", methods=["DELETE"])
def delete_flow_node(flow_id, node_id):
    """
    Remove a node from a FlowPlan.
    Returns: { flow_plan: updated FlowPlan }
    """
    flow_plan = db.get_flow_plan(flow_id)
    if not flow_plan:
        return jsonify({"error": f"FlowPlan {flow_id!r} not found"}), 404

    nodes = flow_plan.get("nodes", [])
    original_len = len(nodes)
    nodes = [n for n in nodes if n.get("id") != node_id]
    if len(nodes) == original_len:
        return jsonify({"error": f"Node {node_id!r} not found"}), 404

    flow_plan["nodes"] = nodes
    db.save_flow_plan(flow_plan)
    return jsonify({"flow_plan": flow_plan})


@app.route("/api/flow/<flow_id>/add_node", methods=["POST"])
def add_flow_node(flow_id):
    """
    Append a new page or linker node to the FlowPlan.
    Body: { type: "page"|"linker", after_id?: str }
    Returns: { flow_plan: updated FlowPlan }
    """
    flow_plan = db.get_flow_plan(flow_id)
    if not flow_plan:
        return jsonify({"error": f"FlowPlan {flow_id!r} not found"}), 404

    body     = request.json or {}
    ntype    = (body.get("type") or "page").lower()
    after_id = (body.get("after_id") or "").strip()
    nodes    = flow_plan.get("nodes", [])

    # Determine next sequential numbers
    page_nums   = [int(re.sub(r'\D', '', n["id"])) for n in nodes
                   if n.get("type") == "page" and re.search(r'\d+', n.get("id",""))]
    linker_nums = [int(re.sub(r'\D', '', n["id"].split("_")[-1]))
                   for n in nodes if n.get("type") == "linker"
                   and re.search(r'\d+', n.get("id",""))]

    next_page   = (max(page_nums)   + 1) if page_nums   else len(nodes) + 1
    next_linker = (max(linker_nums) + 1) if linker_nums else 1
    prev_linker = next_linker - 1

    if ntype == "page":
        new_node = {
            "id":          f"page_{next_page}",
            "type":        "page",
            "name":        f"Page {next_page}",
            "url_pattern": None,
            "description": "Describe actions on this page",
            "steps":       [{"action": "click", "target": "target element", "value": "", "expected_after": ""}],
            "test_data":   {},
            "scenarios":   [],
        }
    else:
        new_node = {
            "id":          f"linker_{prev_linker}_{next_linker}",
            "type":        "linker",
            "name":        "Navigate to Next",
            "from_page":   f"page_{prev_linker}",
            "to_page":     f"page_{next_linker}",
            "description": "Navigation steps between pages",
            "steps":       [{"action": "click", "target": "navigation element", "value": "", "expected_after": ""}],
            "url_signal":  "/",
        }

    # Insert after the given node, or append to end
    if after_id:
        insert_idx = next((i + 1 for i, n in enumerate(nodes) if n.get("id") == after_id), len(nodes))
        nodes.insert(insert_idx, new_node)
    else:
        nodes.append(new_node)

    flow_plan["nodes"] = nodes
    db.save_flow_plan(flow_plan)
    return jsonify({"flow_plan": flow_plan, "new_node_id": new_node["id"]})


def _save_flow_artifacts(session_id: str, flow_plan: dict, config: dict) -> None:
    """
    Persist run artifacts under output/<session_id>/ so any tester can inspect,
    reload, or re-run the exact same flow without rebuilding from scratch.

    Layout:
      output/<session_id>/
        flow_plan.json      — the FlowPlan (nodes, start_url, raw_goal)
        run_config.json     — the pipeline config sent to the orchestrator
        run_manifest.json   — lightweight index (flow_id, session, page count, timestamp)
    """
    out_dir = Path(BASE_DIR) / "output" / session_id
    out_dir.mkdir(parents=True, exist_ok=True)

    def _write(name: str, data: dict) -> None:
        try:
            with open(out_dir / name, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, default=str)
        except Exception as exc:
            print(f"[artifact] warn: could not write {name}: {exc}")

    # Strip credentials from the stored config (security)
    safe_config = {k: v for k, v in config.items() if k != "credentials"}

    _write("flow_plan.json", flow_plan)
    _write("run_config.json", safe_config)
    _write("run_manifest.json", {
        "flow_id":      flow_plan.get("flow_id"),
        "session_id":   session_id,
        "raw_goal":     flow_plan.get("raw_goal", ""),
        "start_url":    flow_plan.get("start_url", ""),
        "page_count":   len([n for n in flow_plan.get("nodes", []) if n.get("type") == "page"]),
        "node_count":   len(flow_plan.get("nodes", [])),
        "created_at":   time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })


@app.route("/api/flow/<flow_id>/run", methods=["POST"])
def run_flow(flow_id):
    """
    Convert a persisted FlowPlan into a pipeline config and launch it.
    Body: { test_data?: {}, credentials?: {}, headless?: bool, session_id?: str }
    Returns: { session_id, status }
    """
    flow_plan = db.get_flow_plan(flow_id)
    if not flow_plan:
        return jsonify({"error": f"FlowPlan {flow_id!r} not found"}), 404

    body         = request.json or {}
    test_data    = body.get("test_data", {}) or {}
    credentials  = body.get("credentials", {}) or {}
    headless     = bool(body.get("headless", True))
    record_video = bool(body.get("record_video", False))
    e2e_only     = bool(body.get("e2e_only", False))   # positive scenarios only
    session_id   = (body.get("session_id", "") or "").strip() or str(uuid.uuid4())[:8]

    config = _flow_plan_to_config(flow_plan, test_data, credentials, headless, session_id)

    if record_video:
        config["record_video"] = True
    if e2e_only:
        # Skip security/boundary/negative — run only positive scenarios
        config["skip_security"] = True
        config["auto_scenarios"] = False   # only the golden-path row

    # ── Persist run artifacts so any tester can reload or re-run this flow ────
    _save_flow_artifacts(session_id, flow_plan, config)

    orch.run_pipeline_async(session_id, config)
    return jsonify({
        "session_id": session_id,
        "status":     "started",
        "flow_id":    flow_id,
        "record_video": record_video,
        "e2e_only":   e2e_only,
    })


def _flow_plan_to_config(flow_plan: dict, test_data: dict, credentials: dict,
                          headless: bool, session_id: str) -> dict:
    """
    Convert a FlowPlan into a pipeline config dict that the existing orchestrator
    understands.  PageNodes become pages[]; LinkerNodes are embedded as transition
    steps on the preceding page.
    """
    pages = []
    nodes = flow_plan.get("nodes", [])

    i = 0
    while i < len(nodes):
        node = nodes[i]
        if node.get("type") != "page":
            i += 1
            continue

        page_steps = list(node.get("steps", []))
        linker_steps: list = []

        # Separate linker navigation steps — run ONCE after all scenarios for this page,
        # not inside every scenario loop (which creates duplicate screenshots).
        if i + 1 < len(nodes) and nodes[i + 1].get("type") == "linker":
            linker_steps = list(nodes[i + 1].get("steps", []))

        # Detect whether this page follows a linker (browser already navigated there)
        # OR follows another page directly (modal/popup sub-page pattern — no URL change).
        # In both cases the browser stays where it was; we don't navigate to start_url.
        prev_node       = nodes[i - 1] if i > 0 else None
        is_after_linker = (prev_node is not None and prev_node.get("type") == "linker")
        is_after_page   = (prev_node is not None and prev_node.get("type") == "page")
        _continue_flow  = is_after_linker or is_after_page

        pages.append({
            "name":             node.get("name", node["id"]),
            "url_pattern":      node.get("url_pattern") or ("FLOW" if _continue_flow else None),
            "steps":            page_steps,       # page's own steps (run per scenario)
            "linker_steps":     linker_steps,     # navigation steps (run once after all scenarios)
            "test_data":        {**test_data, **node.get("test_data", {})},
            "scenarios":        node.get("scenarios", []),
            "node_type":        "page",
            "continue_flow":    _continue_flow,
            # Per-page user-defined scenarios (optional; run before AI-generated ones)
            "custom_scenarios": node.get("custom_scenarios") or [],
            "custom_test_data": node.get("custom_test_data") or {},
        })
        i += 1

    return {
        "session_id":     session_id,
        "start_url":      flow_plan.get("start_url", ""),
        "pages":          pages,
        "credentials":    credentials,
        "test_data":      test_data,
        "execution_mode": "agentic",
        "headless":       headless,
        "flow_id":        flow_plan.get("flow_id"),
    }


@app.route("/api/parse/fill", methods=["POST"])
def fill_missing():
    """Merge user-filled missing fields with partial config."""
    body = request.json or {}
    partial = body.get("partial_config", {})
    fills = body.get("fills", {})

    for key, value in fills.items():
        if key in ("pages", "start_url", "credentials"):
            partial[key] = value
        else:
            partial[key] = value

    cleaned, missing = validate_config(partial)

    if missing:
        return jsonify({
            "status": "incomplete",
            "missing_fields": missing,
            "partial_config": cleaned
        })

    config = build_config(cleaned)
    return jsonify({
        "status": "complete",
        "config": config.to_dict(),
        "missing_fields": []
    })


# ── Session Management ────────────────────────────────────────────────────────

@app.route("/api/sessions", methods=["GET"])
def list_sessions():
    return jsonify(db.list_sessions())


@app.route("/api/sessions/<session_id>", methods=["GET"])
def get_session(session_id):
    summary = db.get_session_summary(session_id)
    if not summary:
        return jsonify({"error": "Session not found"}), 404
    return jsonify(summary)


@app.route("/api/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    db.delete_session(session_id)
    out_dir = Path(f"output/{session_id}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    return jsonify({"status": "deleted"})


@app.route("/api/sessions/<session_id>/logs", methods=["GET"])
def get_logs(session_id):
    limit = int(request.args.get("limit", 100))
    return jsonify(db.get_logs(session_id, limit))


@app.route("/api/sessions/<session_id>/results", methods=["GET"])
def get_results(session_id):
    page = request.args.get("page")
    return jsonify(db.get_test_results(session_id, page))


@app.route("/api/sessions/<session_id>/code/<page_name>", methods=["GET"])
def get_code(session_id, page_name):
    code = db.get_best_code(session_id, page_name)
    if not code:
        return jsonify({"error": "No code found"}), 404
    return jsonify(code)


@app.route("/api/sessions/<session_id>/locators/<page_name>", methods=["GET"])
def get_locators(session_id, page_name):
    return jsonify(db.get_locators(session_id, page_name))


@app.route("/api/sessions/<session_id>/healing/<page_name>", methods=["GET"])
def get_healing(session_id, page_name):
    return jsonify(db.get_healing_log(session_id, page_name))


# ── Pipeline Control ──────────────────────────────────────────────────────────

@app.route("/api/run", methods=["POST"])
def run_pipeline():
    """Start a new pipeline run."""
    body = request.json or {}
    config = body.get("config")
    if not config:
        return jsonify({"error": "No config provided"}), 400

    session_id = config.get("session_id") or str(uuid.uuid4())[:8]
    config["session_id"] = session_id
    orch.run_pipeline_async(session_id, config)

    return jsonify({"session_id": session_id, "status": "started"})


@app.route("/api/sessions/<session_id>/page/<page_name>/rerun", methods=["POST"])
def rerun_page(session_id, page_name):
    """
    Re-run the full automation pipeline for a single page within an existing session.

    Body (all optional — merges on top of the original session config):
      headless      bool   — override headed/headless for this re-run
      record_video  bool   — capture video on failure
      e2e_only      bool   — run only happy_path scenario
      stealth       bool   — enable stealth browser mode
      selected_scenarios  list[str] — restrict to specific scenario names
    """
    session = db.get_session(session_id)
    if not session:
        return jsonify({"error": "Session not found"}), 404

    overrides = {}
    body = request.json or {}
    for flag in ("headless", "record_video", "e2e_only", "stealth"):
        if flag in body:
            overrides[flag] = bool(body[flag])
    if "selected_scenarios" in body:
        overrides["selected_scenarios"] = body["selected_scenarios"]

    try:
        orch.run_single_page_async(session_id, page_name, overrides or None)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404

    return jsonify({
        "session_id": session_id,
        "page": page_name,
        "status": "rerun_started",
        "overrides": overrides,
    })


@app.route("/api/resume/<session_id>", methods=["POST"])
def resume_pipeline(session_id):
    """Resume an existing session from last checkpoint."""
    session = db.get_session(session_id)
    if not session:
        return jsonify({"error": "Session not found"}), 404

    config = json.loads(session["input_json"])
    resume_idx, resume_name = db.get_resume_point(session_id)

    if resume_idx is None:
        return jsonify({"status": "already_complete", "msg": "All pages validated"})

    orch.run_pipeline_async(session_id, config)
    return jsonify({
        "session_id": session_id,
        "status": "resumed",
        "resuming_from": resume_name,
        "skipping_pages": resume_idx
    })


# ── SSE Stream ────────────────────────────────────────────────────────────────

@app.route("/api/stream/<session_id>")
def stream(session_id):
    """Server-Sent Events — real-time pipeline updates."""
    def generate():
        q = orch.subscribe(session_id)
        try:
            yield f"data: {json.dumps({'event':'connected','session_id':session_id})}\n\n"
            # Replay recent history
            for log_entry in db.get_logs(session_id, 30)[::-1]:
                payload = {"event": "history", "data": log_entry}
                yield f"data: {json.dumps(payload)}\n\n"

            while True:
                if q:
                    event = q.pop(0)
                    yield f"data: {json.dumps(event)}\n\n"
                else:
                    time.sleep(0.15)
                    yield ": keepalive\n\n"
        except GeneratorExit:
            orch.unsubscribe(session_id, q)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
    )


# ── Saved Config Templates ────────────────────────────────────────────────────

@app.route("/api/templates", methods=["GET"])
def list_templates():
    """Return all saved pipeline config templates (summary, newest first)."""
    return jsonify({"templates": db.list_templates()})


@app.route("/api/templates", methods=["POST"])
def create_template():
    """
    Save the current pipeline config as a reusable template.
    Body: { name: str, config: dict, description?: str }
    Credentials are stripped before storage and must be re-supplied at run time.
    """
    body = request.json or {}
    name   = (body.get("name") or "").strip()
    config = body.get("config")
    if not name:
        return jsonify({"error": "name is required"}), 400
    if not config or not isinstance(config, dict):
        return jsonify({"error": "config dict is required"}), 400

    description  = (body.get("description") or "").strip()
    template_id  = db.save_template(name, config, description)
    return jsonify({"template_id": template_id, "name": name, "status": "saved"}), 201


@app.route("/api/templates/<template_id>", methods=["GET"])
def get_template(template_id):
    """Return a single template (including its full config)."""
    tpl = db.get_template(template_id)
    if not tpl:
        return jsonify({"error": "Template not found"}), 404
    return jsonify(tpl)


@app.route("/api/templates/<template_id>", methods=["PUT"])
def update_template(template_id):
    """
    Partial-update a template.
    Body: { name?: str, description?: str, config?: dict }
    """
    body = request.json or {}
    ok   = db.update_template(
        template_id,
        name        = body.get("name"),
        description = body.get("description"),
        config      = body.get("config"),
    )
    if not ok:
        return jsonify({"error": "Template not found"}), 404
    return jsonify({"status": "updated", "template_id": template_id})


@app.route("/api/templates/<template_id>", methods=["DELETE"])
def delete_template(template_id):
    """Delete a saved template."""
    ok = db.delete_template(template_id)
    if not ok:
        return jsonify({"error": "Template not found"}), 404
    return jsonify({"status": "deleted", "template_id": template_id})


@app.route("/api/templates/<template_id>/run", methods=["POST"])
def run_template(template_id):
    """
    Launch a pipeline run from a saved template.
    Body: { credentials?: dict, session_id?: str, headless?: bool,
            record_video?: bool, e2e_only?: bool, stealth?: bool }
    Overrides in the body are merged on top of the stored template config.
    """
    tpl = db.get_template(template_id)
    if not tpl:
        return jsonify({"error": "Template not found"}), 404

    body       = request.json or {}
    config     = dict(tpl["config"])

    # Re-attach credentials (never stored in template)
    if "credentials" in body:
        config["credentials"] = body["credentials"]

    # Apply any run-time overrides
    for flag in ("headless", "record_video", "e2e_only", "stealth"):
        if flag in body:
            config[flag] = bool(body[flag])
    if "selected_scenarios" in body:
        config["selected_scenarios"] = body["selected_scenarios"]

    session_id = (body.get("session_id") or "").strip() or str(uuid.uuid4())[:8]
    config["session_id"] = session_id

    orch.run_pipeline_async(session_id, config)
    return jsonify({
        "session_id": session_id,
        "template_id": template_id,
        "status": "started",
    })


# ── Download & Export ─────────────────────────────────────────────────────────

@app.route("/api/download/<session_id>/<page_name>/<file_type>")
def download_file(session_id, page_name, file_type):
    """Download individual POM or test file."""
    code = db.get_best_code(session_id, page_name)
    if not code:
        return jsonify({"error": "No code found"}), 404

    file_map = {
        "pom": ("pom_code", f"{page_name}_pom.py"),
        "test": ("test_code", f"{page_name}_test.py"),
        "conftest": ("conftest_code", "conftest.py"),
    }
    if file_type not in file_map:
        return jsonify({"error": "file_type must be pom|test|conftest"}), 400

    field, filename = file_map[file_type]
    content = code.get(field, "") or ""
    return Response(
        content,
        mimetype="text/plain",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@app.route("/api/export/<session_id>")
def export_session(session_id):
    """Export entire session as a downloadable ZIP."""
    out_dir = Path(f"output/{session_id}")
    if not out_dir.exists():
        return jsonify({"error": "Session output not found"}), 404

    zip_path = Path(f"output/{session_id}_export.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in out_dir.rglob("*"):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(out_dir.parent))

    return send_file(str(zip_path), as_attachment=True,
                     download_name=f"session_{session_id}.zip")


@app.route("/api/report/<session_id>")
def get_report(session_id):
    """Serve the HTML report for a session."""
    report_path = Path(f"output/{session_id}/report.html")
    if not report_path.exists():
        return jsonify({"error": "Report not generated yet"}), 404
    return send_file(str(report_path), mimetype="text/html")


if __name__ == "__main__":
    print("🚀 Enterprise UI Automation Server running at http://localhost:5000")
    print(f"   LLM: {'Groq llama-3.3-70b (active)' if orch.HAS_LLM else 'Stub mode (set GROQ_API_KEY in .env)'}")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
