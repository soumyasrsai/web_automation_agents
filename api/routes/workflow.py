"""
Workflow Designer API — LLM generation with two-pass verify-and-refine loop.
"""
from __future__ import annotations
import json
import uuid
import re
import logging
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()
log = logging.getLogger("agentui.workflow.generate")


class GenerateRequest(BaseModel):
    prompt: str
    context: str = ""
    existing_workflow: dict | None = None
    execution_mode: str = "dom"  # dom | vision | hybrid


class RunWorkflowRequest(BaseModel):
    workflow: dict
    variables: dict = {}


class VerifyRequest(BaseModel):
    prompt: str
    workflow: dict


# ── System Prompts ─────────────────────────────────────────────────────────────

GENERATION_SYSTEM = """You are an enterprise automation workflow architect. Convert step-by-step natural language instructions into COMPLETE, PRODUCTION-READY workflow JSON that handles any application: browser, email, Excel, SAP, REST API, database, file system, and more.

═══════════════════════════════════════════════════════════════════
CRITICAL RULES (violating any of these causes runtime failures)
═══════════════════════════════════════════════════════════════════
1. Map EVERY SINGLE step the user describes — no skipping, no combining two steps into one.
2. Add wait_element after every navigation to confirm the page/screen loaded.
3. Add screenshot steps at every major checkpoint.
4. FLAT ARCHITECTURE — ONLY the main page may use invoke_workflow. Sub-pages MUST contain ONLY execution steps. NEVER put invoke_workflow inside a sub-page.
5. ONE RESPONSIBILITY PER PAGE — each sub-page does one logical job.
6. NEVER hardcode dynamic values (IDs, product slugs, order numbers) into selectors or step configs. Use variables and text={var} instead.
7. For data extraction from pages/emails/documents where format is unknown or dynamic → use extract_with_llm NOT get_text/get_attribute.
8. For branching on extracted variable values (supplier name, status, ID type) → use if_branch with variable_contains or variable_equals condition.

═══════════════════════════════════════════════════════════════════
PAGE ARCHITECTURE — FLAT ORCHESTRATION (MANDATORY)
═══════════════════════════════════════════════════════════════════

  CORRECT:
  ┌── main (isMain:true) ───────────────────────────────────┐
  │  invoke_workflow → read_email  (extract IDs)           │
  │  invoke_workflow → portal_login                        │
  │  invoke_workflow → extract_data (pass id vars)         │
  │  invoke_workflow → branch_vendor (pass supplier_name)  │
  │  invoke_workflow → write_report (pass extracted rows)  │
  │  invoke_workflow → send_notification                   │
  │  end_workflow                                          │
  └────────────────────────────────────────────────────────┘

  WRONG (NEVER):
  ✗ email page has invoke_workflow → portal_login  ← only main may invoke
  ✗ portal page has invoke_workflow → vendor_branch ← only main may invoke

═══════════════════════════════════════════════════════════════════
WORKFLOW JSON SCHEMA
═══════════════════════════════════════════════════════════════════
{
  "name": "Descriptive Workflow Name",
  "pages": {
    "main": {"id":"main","name":"Main","isMain":true,"steps":[...]},
    "page_id": {
      "id":"page_id",
      "name":"Human Readable Name",
      "app_type":"browser",
      "goal":"Concise one-sentence goal with {variable} references",
      "url_pattern":"regex e.g. /inventory\\.html",
      "steps":[...],
      "input_vars":["var1","var2"]
    }
  },
  "variables": [
    {"name":"var","type":"String","value":"default","scope":"Global|Input|Output|Local|Loop"}
  ]
}

app_type values: browser | email | excel | sap | api | database | file | pdf | sharepoint | m365 | terminal | desktop

═══════════════════════════════════════════════════════════════════
STEP REFERENCE — EVERY ACTIVITY TYPE WITH EXACT CONFIG
═══════════════════════════════════════════════════════════════════

── BROWSER: Navigation & Interaction ──────────────────────────────

navigate:     {"url": "https://site.com"}
click:        {"selector": "#btn"}
type_text:    {"selector": "#field", "text": "{variable}"}
fill:         {"selector": "#field", "value": "{variable}"}
select_option:{"selector": "#dropdown", "value": "Option Text"}
scroll:       {"direction": "down", "amount": "50%"}
wait_element: {"selector": "#element", "state": "visible"}
hover:        {"selector": ".menu-item"}
close_overlay:{"selector": ".modal-close"}
wait_overlay: {"selector": ".loading-spinner"}
press_key:    {"key": "Enter|Tab|Escape|F5|Control+a|ArrowDown", "selector": "#input-field"}
upload_file:  {"selector": "input[type=file]", "file_path": "{file_path_variable}"}
open_new_tab: {"url": "https://site.com"}
click_nth_row:{"table_selector": "table.results", "row_index": "1"}  ← use when hyperlink text is unknown at design time
go_back:      {}
refresh_page: {}
open_in_child_tab: {"selector": "a.result-link"}  ← opens link in new tab, remembers parent
return_to_parent:  {}  ← close child tab, return to parent

── BROWSER: Popup Windows (new browser windows, NOT modal overlays) ─────

wait_for_popup: {"trigger_selector": "#related-docs-btn", "variable": "popup_url"}
  ← clicks the trigger, waits for browser to open a NEW window, switches to it
  ← the original page is saved on a stack; close_popup restores it
  ← if trigger is empty, just waits for the next popup without clicking

close_popup:    {}
  ← closes the current popup window and returns focus to the parent page

── BROWSER: Session Persistence (skip MFA on repeated runs) ─────────────

save_session:   {"path": "{session_file_path}"}
  ← saves cookies + localStorage to disk after a successful MFA login
  ← session_file_path is a workflow variable (e.g. "output/sessions/verizon.json")

load_session:   {"path": "{session_file_path}"}
  ← restores saved session before navigating — bot skips MFA if session is valid
  ← returns success=False if file not found (use if_branch to decide whether to login)

MFA HANDLING PATTERN (NO hardcoding):
  Step 1: load_session → {session_file_path} → variable_not_empty → skip login
  Step 2 (if session missing): navigate → login → [MFA branch below] → save_session

  If MFA = email/SMS OTP:
    get_otp → reads inbox automatically, returns OTP
    type_text → OTP field
  If MFA = Okta push notification:
    hitl_review → "Approve the Okta push on your phone, then click Continue"
  After successful login:
    save_session → {session_file_path} → for next run

── BROWSER: Data Extraction ───────────────────────────────────────

get_text:     {"selector": "#status-badge", "variable": "status_text"}  ← use when selector is known and format is fixed
get_table:    {"selector": "table.results", "variable": "table_data"}   ← returns list of row dicts
get_attribute:{"selector": "a.order-link", "variable": "href_value"}
count_elements:{"selector": ".result-row", "variable": "result_count"}

extract_with_llm:  ← USE THIS for dynamic/unknown content, emails, PDFs, any text whose format varies
  {"selector": "", "variable": "extracted_data",
   "config": {
     "selector": ".order-details-panel",  ← CSS selector (leave empty for full page)
     "prompt": "Extract: po_number (10-digit), supplier_name, all line items as array of {material_id, description, quantity}. Return JSON.",
     "variable": "extracted_data"
   }}
  The LLM returns structured JSON. Fields are merged into input_data automatically.
  Reference fields downstream as: {{extracted_data}} (whole object) or use set_variable to flatten.

get_current_url: {"variable": "current_url"}
wait_for_download: {"trigger_selector": "#download-btn", "variable": "downloaded_file_path"}
screenshot:    {"path": ""}

── BROWSER: JavaScript ────────────────────────────────────────────

js: {"script": "return document.title;"}

── FLOW CONTROL ───────────────────────────────────────────────────

if_branch — TWO modes:

  MODE 1: DOM/page condition (checks live browser state):
  {"id":"b1","type":"if_branch","name":"Check element","config":{
    "condition":"element_exists",
    "selector":"#success-message"
  },"yes_steps":[...],"no_steps":[...]}
  DOM conditions: element_exists, element_visible, element_not_exists, element_not_visible,
                  url_contains, url_matches, text_contains

  MODE 2: Variable condition (compares a variable value — NO browser needed):
  {"id":"b2","type":"if_branch","name":"Route by supplier","config":{
    "condition":"variable_contains",
    "variable_ref":"{supplier_name}",
    "match":"KGP"
  },"yes_steps":[
    {"id":"b2y1","type":"invoke_workflow",...}  ← only in main; use execution steps in sub-pages
  ],"no_steps":[...]}

  Variable conditions (use in config.condition):
    variable_equals          → exact match (case-sensitive)
    variable_not_equals      → not exact match
    variable_contains        → substring match (case-insensitive)
    variable_not_contains    → does not contain substring
    variable_not_empty       → variable has a non-empty value
    variable_empty           → variable is blank/missing
    variable_matches         → config.match is a regex pattern
    variable_greater_than    → numeric comparison
    variable_less_than       → numeric comparison

  For variable conditions: config.variable_ref = "{variable_name}" (substituted at runtime)
                           config.match = the comparison value (literal string or number)

set_variable: {"name": "supplier_key", "value": "extracted from {supplier_name}"}
  ← use to store a computed or formatted value for later use

append_list: {"list_variable": "results_list", "value": "{current_item}"}
  ← add items to a list variable during loops

format_string: {"output_variable": "email_subject", "template": "Order {po_number} processed — {status}"}
  ← build strings from template + variables

log_message: {"message": "Processing PO {po_number} for supplier {supplier_name}"}

loop_for_each: ← iterate over a list variable (e.g. table rows extracted by get_table or extract_with_llm)
  {"id":"l1","type":"loop_for_each","name":"Process each row","config":{
    "items_variable":"table_rows",
    "item_variable":"current_row"
  },"children":[
    {"id":"l1c1","type":"log_message","config":{"message":"Row: {current_row}"}},
    ...
  ]}

loop_count: {"count":"{n_items}","children":[...]}
  ← count supports variable substitution: use a literal number OR a {variable} reference
  ← loop index available as {_loop_index} inside children (0-based)
  ← preferred over loop_for_each when you are repeating a fixed operation N times
    rather than iterating over a collection

loop_for_each: ← preferred when iterating over an extracted JSON array
  {"items_variable":"line_items","item_variable":"current_row","children":[...]}

try_catch:  {"children":[...],"on_error":"log"}
hitl_review: {"question":"Cannot find order {po_number} — please verify and press Continue", "output_variable":"human_response"}

── EMAIL ─────────────────────────────────────────────────────────

Page must have app_type: "email"
Page config credentials (all from variables — never hardcoded):
  Plain auth (App Password): email_address, email_password, imap_host, smtp_host, smtp_port
  Gmail OAuth2:  auth_type: "oauth2_gmail",  + one of:
                   oauth2_access_token (pre-generated)
                   oauth2_service_account_json / oauth2_service_account_file (service account)
                   oauth2_refresh_token + oauth2_client_id + oauth2_client_secret (user OAuth2)
  Outlook OAuth2: auth_type: "oauth2_outlook", oauth2_tenant_id, oauth2_client_id, oauth2_client_secret

read_email: {"folder": "INBOX", "filters": "unread", "variable": "emails"}
  ← returns list: [{subject, from, to, body, uid, has_attachments}]
  filters:
    "unread"                   → UNSEEN emails
    "today"                    → emails since today
    "subject:CCR"              → emails with CCR in subject
    "subject:CCR OR subject:NFID"  ← OR syntax for multiple keywords (two IMAP calls merged)
    "from:boss@company.com"    → filter by sender
    "body:PO Number"           → filter by body content
    ""                         → all emails

After read_email, use extract_with_llm on the email body to extract structured data:
  extract_with_llm: {"selector": "", "variable": "email_data",
    "config": {"prompt": "Extract from email: id_value (CCR or NFID alphanumeric code), id_type (CCR or NFID), requester_email. Return JSON.", "variable": "email_data"}}
  Then: set_variable name="order_id" value="{email_data.id_value}"

send_email: {"to": "{requester_email}", "subject_body": "Subject | Body text with {variables}"}
  ← subject and body separated by " | "
  ← attach a file: add a new line "ATTACHMENT:{file_path_variable}" in the body:
    "subject_body": "Report Ready | Processing complete for {id_value}.\nATTACHMENT:{excel_output_path}"
  ← multiple attachments: one ATTACHMENT: line per file

email_download_attachments: {"uid": "{email_uid}", "save_dir": "{downloads_dir}"}
email_move:   {"uid": "{email_uid}", "folder": "Processed"}
get_otp: {}  ← reads inbox, extracts OTP/verification code → extracted.otp

── EXCEL ─────────────────────────────────────────────────────────

Page must have app_type: "excel"
Page config must include: {"excel_file": "{excel_file_path}"}

excel_read:       {"range": "A1:Z100", "sheet": "Sheet1", "variable": "table_data"}
excel_write:      {"range": "A1", "value": "{data_variable}"}
excel_write_table:{"sheet": "KGP_Data", "value": "{kgp_rows}"}
  ← value can be: list of dicts (auto-creates headers), or {"headers":[...],"rows":[[...]]}
excel_append:     {"sheet": "Log", "value": "{row_data}"}
excel_filter:     {"range": "A:Z", "criteria": "PO Number={po_number}", "variable": "filtered_rows"}
excel_read_cell:  {"cell": "B2", "sheet": "Summary", "variable": "cell_value"}
excel_write_cell: {"cell": "B2", "value": "{status}"}
excel_save:       {}
excel_get_sheets: {"variable": "sheet_names"}
excel_add_sheet:  {"name": "New_Sheet"}

── REST API ──────────────────────────────────────────────────────

Page must have app_type: "api"

api_call:  {"endpoint": "/api/orders", "body": "{request_payload}", "variable": "api_response"}
api_get:   {"endpoint": "/api/status/{po_number}", "variable": "order_status"}
api_post:  {"endpoint": "/api/submit", "body": "{form_data}", "variable": "submit_response"}

── DATABASE ──────────────────────────────────────────────────────

Page must have app_type: "database"

db_query:   {"sql": "SELECT * FROM orders WHERE po_number = '{po_number}'", "variable": "db_rows"}
db_execute: {"sql": "UPDATE orders SET status='{status}' WHERE po_number='{po_number}'"}

── SAP ───────────────────────────────────────────────────────────

Page must have app_type: "sap"

sap_navigate: {"transaction": "ME23N"}
sap_get_text: {"field_id": "EKKO-LIFNR", "variable": "vendor_id"}
sap_set_text: {"field_id": "MATNR", "value": "{material_id}"}
sap_action:   {"action_id": "ENTER", "value": ""}

── FILE ──────────────────────────────────────────────────────────

Page must have app_type: "file"

file_read:   {"path": "{file_path}", "variable": "file_content"}
file_write:  {"path": "{output_path}", "content": "{data_variable}"}
file_copy:   {"source": "{src_path}", "destination": "{dst_path}"}
file_move:   {"source": "{src_path}", "destination": "{dst_path}"}
file_delete: {"path": "{file_path}"}
file_list:   {"path": "{folder_path}", "variable": "file_list"}
file_exists: {"path": "{file_path}", "variable": "file_exists_bool"}

── INVOKE_WORKFLOW (MAIN PAGE ONLY) ─────────────────────────────

{
  "target_page": "page_id",
  "goal": "COPY the target page goal verbatim",
  "input_data_json": "{\"var1\":\"{var1}\",\"var2\":\"{var2}\"}",
  "in_args": "var1,var2",
  "out_args": "output_var"
}

═══════════════════════════════════════════════════════════════════
MULTI-APP WORKFLOW PATTERNS
═══════════════════════════════════════════════════════════════════

PATTERN: Email-Triggered Data Collection Bot
  read_email page (app_type:email) → extract_with_llm to get ID →
  portal_login page (browser) → extract_data page (browser, uses get_table + extract_with_llm) →
  branch_by_vendor page (browser, uses if_branch variable_contains) →
  vendor_kgp page (browser) OR vendor_gofoton page (browser) OR vendor_eplus page (browser) →
  write_excel page (app_type:excel) →
  send_report page (app_type:email)

PATTERN: Dynamic data extraction (unknown format)
  Instead of: get_text → rigid selector
  Use: extract_with_llm → "Extract PO number and supplier name from this page" → JSON result
  Then: set_variable to flatten fields from the JSON object
  Then: if_branch with variable_contains to route by supplier

PATTERN: Loop over extracted rows
  get_table → "order_rows"  (or extract_with_llm for unstructured)
  loop_for_each over "order_rows", item_variable = "current_order"
    type_text using "{current_order}"  (or access nested field)
    extract_with_llm → "Get tracking number from this row: {current_order}"
    append_list → tracking_numbers

PATTERN: Browser popup window (Related Documents / secondary window)
  click → "Related Documents" button
  wait_for_popup trigger_selector="#related-docs-btn" → popup_url
    (bot switches focus to the new window automatically)
  extract_with_llm → extract PO number and supplier from popup table
  close_popup → returns to parent page
  set_variable → store extracted fields

PATTERN: Session reuse (skip MFA on every run)
  load_session path="{session_file}" →
    if success=True  → skip login, navigate directly to post-login page
    if success=False → run full login + MFA flow, then save_session
  Main page structure:
    invoke_workflow → try_load_session (load_session + if_branch)
    invoke_workflow → portal_login    (only if session missing)
    invoke_workflow → ...rest of workflow...

PATTERN: Email OR trigger (CCR or NFID)
  read_email filters="subject:CCR OR subject:NFID" → emails
  (framework makes two IMAP calls and merges results automatically)
  loop_for_each over "emails" → process each trigger email independently

═══════════════════════════════════════════════════════════════════
SELECTOR BEST PRACTICES (apply to ANY site)
═══════════════════════════════════════════════════════════════════
- Prefer: #id, [data-test="value"], [data-testid="value"], [aria-label="value"]
- Use text={variable} to click by visible text — generic, works without knowing element ID
- Use [data-test^="prefix"] for dynamic-slug elements (e.g. [data-test^="add-to-cart"])
- NEVER embed order numbers, product slugs, or user-specific values in selectors
- For dynamic results tables: use click_nth_row instead of clicking by unknown link text

═══════════════════════════════════════════════════════════════════
SUB-PAGE RULES
═══════════════════════════════════════════════════════════════════
- MUST include "goal": concise sentence with {variable} references
- MUST include "app_type": browser|email|excel|sap|api|database|file|etc.
- Browser pages SHOULD include "url_pattern": regex for expected URL
- Pages receiving data MUST include "input_vars": ["var1","var2"]
- Page IDs: lowercase_underscored (e.g. read_email, portal_login, extract_kgp, write_report)
- Step IDs: m1/m2 for main; e1/e2 for email; b1/b2 for browser; x1/x2 for excel

Return ONLY raw valid JSON. No markdown fences, no explanation."""

VERIFICATION_SYSTEM = """You are a workflow completeness and architecture auditor. Given original requirements and a generated workflow JSON summary, verify:
1. Every described step is correctly represented
2. Page structure is architecturally sound
3. Correct step types are used for each scenario
4. No hardcoded dynamic values in selectors or configs

Return JSON:
{
  "completeness_score": 0-100,
  "complete": true,
  "needs_refinement": false,
  "total_required_steps": 25,
  "steps_matched": 25,
  "steps_missing": [],
  "issues": [],
  "refinement_instructions": ""
}

══ STRUCTURAL CHECKS (highest priority — 25 pts each) ══
- Sub-page (non-main) contains invoke_workflow → CRITICAL: "[STRUCTURAL] Sub-page 'X' contains invoke_workflow — only main may invoke pages"
- invoke_workflow references target_page that doesn't exist → "[STRUCTURAL] invoke_workflow target 'X' not found"
- Logout steps embedded in checkout/products instead of dedicated logout page → "[STRUCTURAL] Logout steps in wrong page"

══ MULTI-APP CHECKS (15 pts each) ══
- Email page missing app_type:"email" → "[APP_TYPE] Email page 'X' must have app_type: email"
- Excel page missing app_type:"excel" → "[APP_TYPE] Excel page 'X' must have app_type: excel"
- API page missing app_type:"api" → "[APP_TYPE] API page 'X' must have app_type: api"
- Email/Excel page missing app_type entirely → same issue

══ EXTRACTION CHECKS (10 pts each) ══
- Dynamic/unknown content extracted with get_text instead of extract_with_llm → "[EXTRACTION] Use extract_with_llm for dynamic content where format is unknown — not get_text/get_attribute"
  (flag when: content from email body, unstructured page text, or any text whose format can vary)
- If user described email-based triggering and workflow has no read_email step → "[MISSING] Email trigger requires read_email step"

══ BRANCHING CHECKS (10 pts each) ══
- if_branch with variable condition missing config.match field → "[IF_BRANCH] variable_contains/variable_equals condition requires a 'match' field in config"
- if_branch with variable condition but no config.variable_ref → "[IF_BRANCH] variable condition requires 'variable_ref' field"

══ CONTENT CHECKS (2-5 pts each) ══
- Browser page missing url_pattern → "[url_pattern=MISSING]" (2 pts)
- if_branch DOM condition missing selector → "[IF_BRANCH] Missing selector" (3 pts)
- scroll missing amount → "[scroll] Missing amount" (1 pt)
- User-described step entirely absent → "[MISSING] Step: X" (5 pts per missing)
- Hardcoded order/product IDs in selectors → "[HARDCODED] Selector embeds dynamic value" (5 pts)

══ SCORING GUIDE ══
- 95-100: All steps present, correct app_types, extract_with_llm for dynamic content, flat architecture
- 80-94: Nearly complete — minor gaps (missing url_pattern, scroll amount, etc.)
- 60-79: Significant steps missing, wrong extraction approach, or sub-structural issues
- <60: Major phases missing, critical structural violations, or entirely wrong approach

For refinement_instructions:
1. Lead with any STRUCTURAL violations first
2. Then extraction issues (get_text vs extract_with_llm)
3. Then missing steps
4. Keep instructions actionable: name the page and step to fix

Return ONLY valid JSON."""


# ── Helpers ────────────────────────────────────────────────────────────────────

def _clean_llm_json(raw: str) -> str:
    raw = raw.strip()
    # Strip markdown fences
    raw = re.sub(r'^```(?:json)?\s*', '', raw, flags=re.IGNORECASE)
    raw = re.sub(r'\s*```$', '', raw)
    # Find first { and last }
    start = raw.find('{')
    end = raw.rfind('}')
    if start >= 0 and end > start:
        raw = raw[start:end+1]
    # Groq sometimes emits literal newlines / tabs / CRs inside JSON string values,
    # which is invalid per the JSON spec (RFC 8259 §7).  Scan every string token
    # and replace any bare control characters with their JSON escape sequences.
    def _fix_str(m: re.Match) -> str:
        s = m.group(0)
        s = s.replace('\r\n', '\\n').replace('\r', '\\n').replace('\n', '\\n')
        s = s.replace('\t', '\\t')
        return s
    raw = re.sub(r'"(?:[^"\\]|\\.)*"', _fix_str, raw, flags=re.DOTALL)
    return raw


def _apply_execution_mode(wf: dict, mode: str) -> None:
    """Stamp execution_mode onto browser sub-pages only (never the main orchestration page)."""
    if mode == "dom":
        return
    for page in wf.get("pages", {}).values():
        if page.get("isMain"):
            continue  # Main page always uses invoke_workflow steps — never vision/hybrid
        if page.get("app_type", "browser") == "browser":
            page["execution_mode"] = mode
            if mode == "vision":
                page.setdefault("vision_max_steps", 30)


_INVOKE_KEYS = {"target_page", "goal", "in_args", "out_args", "input_data_json"}


def _fix_invoke_steps(steps: list) -> None:
    """Recursively move invoke_workflow config fields from step root into step.config."""
    for step in steps:
        if step.get("type") == "invoke_workflow":
            cfg = step.setdefault("config", {})
            for k in _INVOKE_KEYS:
                if k in step and k not in cfg:
                    cfg[k] = step.pop(k)
        for child_key in ("children", "yes_steps", "no_steps"):
            if step.get(child_key):
                _fix_invoke_steps(step[child_key])


def _normalize(wf: dict) -> None:
    """Ensure workflow has required keys, main page, and correct step structure."""
    if "pages" not in wf:
        wf["pages"] = {}
    if "variables" not in wf:
        wf["variables"] = []
    if "name" not in wf:
        wf["name"] = "Generated Workflow"
    if "main" not in wf["pages"]:
        pages = wf["pages"]
        if pages:
            first_key = next(iter(pages))
            pages["main"] = {**pages[first_key], "id": "main", "isMain": True}
            if first_key != "main":
                del pages[first_key]
    if "main" in wf["pages"]:
        wf["pages"]["main"]["isMain"] = True
    # LLM sometimes emits invoke_workflow fields (target_page, goal, in_args, out_args)
    # at the step root instead of inside step.config — fix that here so the executor
    # always reads from step["config"]["target_page"] without surprises.
    for page in wf.get("pages", {}).values():
        _fix_invoke_steps(page.get("steps", []))


def _summarize(wf: dict) -> str:
    lines = [f"Workflow: {wf.get('name','')}"]
    for page_id, page in wf.get("pages", {}).items():
        is_main = page_id == "main" or bool(page.get("isMain"))
        url_pat = page.get("url_pattern", "")
        app_type = page.get("app_type", "browser")
        url_note = f" [url_pattern={url_pat}]" if url_pat else (" [main — no url_pattern needed]" if is_main else " [url_pattern=MISSING]")
        page_label = "MAIN" if is_main else "sub-page"
        lines.append(f"\nPage '{page.get('name', page_id)}' ({page_label}) app_type={app_type}{url_note}:")
        def _steps(steps, indent=2, page_is_main=is_main):
            for s in steps:
                prefix = " " * indent
                cfg = s.get("config", {})
                sel = cfg.get("selector") or cfg.get("url") or cfg.get("direction") or ""
                extra = ""
                stype = s.get("type", "")
                if stype == "if_branch":
                    cond = cfg.get("condition", "")
                    if cond.startswith("variable_"):
                        extra = f" cond={cond} var={cfg.get('variable_ref','MISSING')} match={cfg.get('match','MISSING')}"
                    else:
                        extra = f" cond={cond} sel={cfg.get('selector','MISSING')}"
                elif stype == "scroll":
                    extra = f" dir={cfg.get('direction','')} amount={cfg.get('amount','MISSING')}"
                elif stype == "invoke_workflow" and not page_is_main:
                    extra = f" *** STRUCTURAL VIOLATION: invoke_workflow in sub-page — ILLEGAL ***"
                elif stype == "extract_with_llm":
                    extra = f" prompt={str(cfg.get('config',{}).get('prompt',''))[:60]}"
                elif stype == "loop_for_each":
                    extra = f" items={cfg.get('items_variable','')} item={cfg.get('item_variable','')}"
                lines.append(f"{prefix}[{stype}] {s.get('name','')} — {sel}{extra}")
                for child_key in ("children", "yes_steps", "no_steps"):
                    if s.get(child_key):
                        _steps(s[child_key], indent + 2, page_is_main)
        _steps(page.get("steps", []))
    return "\n".join(lines)[:5000]


def _count_steps(wf: dict) -> int:
    n = [0]
    def _r(steps):
        for s in steps:
            n[0] += 1
            _r(s.get("children", []))
            _r(s.get("yes_steps", []))
            _r(s.get("no_steps", []))
    for page in wf.get("pages", {}).values():
        _r(page.get("steps", []))
    return n[0]


# ── Routes ─────────────────────────────────────────────────────────────────────

@router.post("/generate")
async def generate_workflow(req: GenerateRequest):
    """
    Two-pass pipeline (three on non-Groq providers):
    1. Generate full workflow from prompt
    2. Verify completeness against original requirements
    3. Refine if completeness_score < 85 (skipped on Groq free tier to avoid rate limits)
    """
    import asyncio as _aio
    # Track raw LLM responses so they can be included in error messages
    _raw: dict = {"p1": "", "p2": "", "p3": ""}

    try:
        from framework.utils.llm import acall_llm
        import os as _os
        _provider = (_os.getenv("LLM_PROVIDER") or "anthropic").lower()
        _is_groq = _provider == "groq"
        _gen_tokens  = 5000 if _is_groq else 8192
        _inter_delay = 3.0  if _is_groq else 0.0

        log.info(f"Generation starting — provider={_provider} exec_mode={req.execution_mode} "
                 f"max_tokens={_gen_tokens} prompt_len={len(req.prompt)}")

        # ── PASS 1: GENERATE ────────────────────────────────────────
        _exec_note = {
            "vision": (
                "\n\nEXECUTION MODE: Vision AI — generate ALL steps normally (same as DOM mode) "
                "so the canvas is fully populated. ADDITIONALLY, write a rich, self-contained `goal` "
                "field for every browser sub-page that includes the URL to navigate to, credentials "
                "or field values to enter, and the expected outcome — because at runtime the agent "
                "uses the `goal` to drive a screenshot-based loop instead of the CSS selector steps."
            ),
            "hybrid": (
                "\n\nEXECUTION MODE: Hybrid — generate ALL steps normally AND write a detailed "
                "`goal` field for every browser page (include URL, credentials, field values, "
                "expected outcomes) so Vision AI can take over if DOM steps fail."
            ),
        }.get(req.execution_mode, "")

        gen_user = (
            "Generate a COMPLETE workflow where EVERY step the user describes becomes an activity.\n"
            "Do not skip any step. Map each described action to the correct activity type.\n\n"
            f"REQUIREMENTS:\n{req.prompt}{_exec_note}"
        )
        if req.existing_workflow:
            gen_user += f"\n\nREFINE this existing workflow:\n{json.dumps(req.existing_workflow)[:3000]}"

        log.info(f"Pass 1 — sending to LLM ({len(gen_user)} chars)")
        _raw["p1"] = await acall_llm(system=GENERATION_SYSTEM, user=gen_user, json_response=True, max_tokens=_gen_tokens, temperature=0.05)
        log.info(f"Pass 1 — LLM replied ({len(_raw['p1'])} chars): {_raw['p1'][:300]}")

        workflow = json.loads(_clean_llm_json(_raw["p1"]))
        _normalize(workflow)
        _apply_execution_mode(workflow, req.execution_mode)
        log.info(f"Pass 1 — parsed OK: {len(workflow.get('pages', {}))} pages, {_count_steps(workflow)} steps")

        if _inter_delay:
            await _aio.sleep(_inter_delay)

        # ── PASS 2: VERIFY ──────────────────────────────────────────
        ver_user = (
            f"ORIGINAL REQUIREMENTS:\n{req.prompt[:3000]}\n\n"
            f"GENERATED WORKFLOW SUMMARY:\n{_summarize(workflow)}"
        )
        log.info("Pass 2 — verifying completeness")
        _raw["p2"] = await acall_llm(system=VERIFICATION_SYSTEM, user=ver_user, json_response=True, max_tokens=1024, temperature=0.0)
        log.info(f"Pass 2 — LLM replied: {_raw['p2'][:200]}")
        audit = json.loads(_clean_llm_json(_raw["p2"]))
        log.info(f"Pass 2 — completeness_score={audit.get('completeness_score')} needs_refinement={audit.get('needs_refinement')}")

        if _inter_delay:
            await _aio.sleep(_inter_delay)

        # ── PASS 3: REFINE IF NEEDED (skipped on Groq to avoid rate limits) ─
        if not _is_groq and not audit.get("complete") and (
            audit.get("needs_refinement") or audit.get("completeness_score", 100) < 85
        ):
            missing = audit.get("steps_missing", [])
            issues  = audit.get("issues", [])
            refine_user = (
                f"FIX this workflow. The following steps are MISSING or WRONG:\n"
                f"Missing: {json.dumps(missing)}\n"
                f"Issues: {json.dumps(issues)}\n"
                f"Instructions: {audit.get('refinement_instructions', '')}\n\n"
                f"ORIGINAL REQUIREMENTS:\n{req.prompt[:2000]}\n\n"
                f"CURRENT WORKFLOW (fix this):\n{json.dumps(workflow)[:4000]}"
            )
            log.info("Pass 3 — refining gaps")
            _raw["p3"] = await acall_llm(system=GENERATION_SYSTEM, user=refine_user, json_response=True, max_tokens=_gen_tokens, temperature=0.05)
            log.info(f"Pass 3 — LLM replied ({len(_raw['p3'])} chars): {_raw['p3'][:200]}")
            workflow2 = json.loads(_clean_llm_json(_raw["p3"]))
            _normalize(workflow2)
            _apply_execution_mode(workflow2, req.execution_mode)

            _raw["p2b"] = await acall_llm(
                system=VERIFICATION_SYSTEM,
                user=f"ORIGINAL REQUIREMENTS:\n{req.prompt[:3000]}\n\nGENERATED WORKFLOW:\n{_summarize(workflow2)}",
                json_response=True, max_tokens=512, temperature=0.0,
            )
            audit2 = json.loads(_clean_llm_json(_raw["p2b"]))
            if audit2.get("completeness_score", 0) >= audit.get("completeness_score", 0):
                workflow = workflow2
                audit = audit2

        pages_count = len(workflow.get("pages", {}))
        steps_count = _count_steps(workflow)
        log.info(f"Generation complete — {pages_count} pages, {steps_count} steps, exec_mode={req.execution_mode}")
        return {
            "success": True,
            "workflow": workflow,
            "audit": audit,
            "pages_count": pages_count,
            "steps_count": steps_count,
            "variables_count": len(workflow.get("variables", [])),
        }

    except json.JSONDecodeError as e:
        # Find which pass failed
        last_raw = _raw.get("p3") or _raw.get("p2") or _raw.get("p1") or ""
        log.error(f"JSON parse failed in generation. Error: {e}. Raw (first 1000): {last_raw[:1000]}")
        return {
            "success": False,
            "error": f"LLM returned invalid JSON: {e}",
            "raw_snippet": last_raw[:500],
            "hint": "Try a shorter prompt or switch to Anthropic/Gemini for large workflows.",
        }
    except Exception as e:
        last_raw = _raw.get("p3") or _raw.get("p2") or _raw.get("p1") or ""
        err_str = str(e)
        log.error(f"Generation exception: {type(e).__name__}: {err_str[:300]}", exc_info=False)

        # Parse Groq rate-limit errors into actionable messages
        if "rate_limit_exceeded" in err_str or "429" in err_str:
            retry_m = re.search(r'Please try again in ([\d.]+m[\d.]+s|[\d.]+s|[\d.]+m)', err_str)
            retry_time = retry_m.group(1) if retry_m else "a few minutes"
            tpd_m = re.search(r'Limit (\d+), Used (\d+)', err_str)
            quota_info = f"  Used {tpd_m.group(2)} / {tpd_m.group(1)} daily tokens." if tpd_m else ""
            friendly = f"Groq rate limit reached.{quota_info} Try again in {retry_time}."
            log.warning(friendly)
            return {"success": False, "error": friendly, "error_type": "rate_limit",
                    "raw_snippet": ""}

        return {
            "success": False,
            "error": f"{type(e).__name__}: {err_str[:400]}",
            "raw_snippet": last_raw[:500],
        }


@router.post("/verify")
async def verify_workflow(req: VerifyRequest):
    """Verify a workflow against requirements and return audit report."""
    try:
        from framework.utils.llm import acall_llm
        ver_user = f"ORIGINAL REQUIREMENTS:\n{req.prompt[:3000]}\n\nGENERATED WORKFLOW:\n{_summarize(req.workflow)}"
        raw = await acall_llm(system=VERIFICATION_SYSTEM, user=ver_user, json_response=True, max_tokens=1024, temperature=0.0)
        audit = json.loads(_clean_llm_json(raw))
        return {"success": True, "audit": audit}
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/refine")
async def refine_workflow(req: GenerateRequest):
    """Refine an existing workflow based on additional instructions."""
    if not req.existing_workflow:
        return {"success": False, "error": "existing_workflow required for refinement"}
    return await generate_workflow(req)


@router.post("/run")
async def run_workflow(req: RunWorkflowRequest):
    """Submit workflow to the task execution queue."""
    try:
        from api.main import queue_manager
        from framework.queue.queue_manager import QueuedTask, Priority
        if not queue_manager:
            return {"success": False, "error": "Queue manager not initialized"}
        task = QueuedTask(
            task_id=str(uuid.uuid4()),
            goal=f"Execute workflow: {req.workflow.get('name', 'Unnamed')}",
            app_type="browser",
            input_data={"workflow": req.workflow, "variables": req.variables, "execution_mode": "workflow"},
            priority=Priority.NORMAL,
        )
        task_id = await queue_manager.enqueue(task)
        return {"success": True, "task_id": task_id, "message": "Workflow queued"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/info")
async def get_llm_info():
    """Return active LLM provider info so the UI can display it."""
    try:
        from framework.utils.llm import get_active_provider_info
        return {"success": True, **get_active_provider_info()}
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/templates")
async def list_templates():
    return {"templates": [
        {"id": "web_extract",   "name": "Web Scrape → Excel",       "description": "Scrape website, AI classify, export Excel with charts", "pages": 4, "steps": 18},
        {"id": "sap_invoice",   "name": "SAP Invoice Entry",         "description": "Read PDF invoices via AI, post to SAP FB60",            "pages": 5, "steps": 24},
        {"id": "email_triage",  "name": "Email Triage & Response",   "description": "Monitor inbox, classify with AI, route to teams",       "pages": 3, "steps": 14},
        {"id": "nested_modal",  "name": "Nested Modal Extraction",   "description": "Navigate overlays, dynamic rows, collect to Excel",     "pages": 5, "steps": 27},
        {"id": "api_db",        "name": "API → Database Pipeline",   "description": "Poll REST API, transform, insert DB, send report",     "pages": 3, "steps": 12},
        {"id": "reframework",   "name": "REFramework (Queue)",        "description": "Enterprise queue: init, get, process, close phases",   "pages": 6, "steps": 32},
        {"id": "e2e_test",      "name": "E2E Browser Test",           "description": "Login, interact, checkout, logout, verify flow",       "pages": 5, "steps": 35},
    ]}
