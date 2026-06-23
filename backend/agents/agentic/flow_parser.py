"""
agents/agentic/flow_parser.py — LLM-based Multi-Page Flow Parser

Converts a raw natural-language multi-page goal into a structured FlowPlan:
  Page 1 → Linker → Page 2 → Linker → Page 3 → ...

FlowPlan nodes alternate between PageNode (actions on one URL) and LinkerNode
(navigation steps that change the URL).  The orchestrator uses this to:
  - Execute each PageNode with full scenario generation
  - Execute each LinkerNode in continue_flow mode (no fresh navigation)
"""
from __future__ import annotations

import json
import os
import re
import sys
import uuid
from typing import Any, Dict, List

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log
from llm import call_llm, strip_fences, HAS_LLM


_FLOW_SYSTEM = """You are an enterprise UI test automation architect.

Convert a natural-language multi-page test goal into a structured FlowPlan JSON.

════════════════════════════════════════════════════════════
  DEFINITIONS
════════════════════════════════════════════════════════════
• PAGE NODE   — actions on ONE screen/state (fills, clicks, asserts, widget interactions).
• LINKER NODE — ALL navigation steps that together cause a URL/page transition.

════════════════════════════════════════════════════════════
  NAVIGATION vs PAGE CLASSIFICATION
════════════════════════════════════════════════════════════
LINKER (URL changes):
  - click in sidebar / menu / nav / breadcrumb / accordion sub-item
  - navigate to X / go to X page / open X page
  - any action whose IMMEDIATE result is a URL change

PAGE (URL stays same):
  - fill / type / enter any form field
  - click any submit / save / add / confirm / action button
  - open modal/popup via button click (stays on same URL)
  - interact with widget (date-picker, slider, drag-drop, table row action)
  - verify / assert / check content visible
  - handle alerts, iframes, tabs, file uploads

ACCORDION RULE (most important):
  Accordion expand + sub-item click = ONE LINKER, NOT two nodes.
  "click Elements dropdown" + "click Buttons" → ONE linker, url_signal="/buttons"

MODAL RULE:
  Button opens modal → modal interaction is the NEXT PAGE NODE (continue_flow = browser stays).
  No linker between them. Page after page (no linker) = modal sub-page.

════════════════════════════════════════════════════════════
  COMPLETE ACTION CATALOG
════════════════════════════════════════════════════════════

─── FORM ACTIONS ────────────────────────────────────────────
fill           Fill any text/email/number/password/textarea input.
               target: field description   value: text (use {placeholder} for test data)

select         Choose from a native <select> element.
               target: select field label  value: option text/label

select_custom  Choose from a custom dropdown (React-Select, Select2, Chosen, etc.).
               Click-opens the dropdown, then clicks the matching option.
               target: dropdown label/trigger  value: option text to select

check          Tick a checkbox (skips if already checked).
               target: checkbox label / description

uncheck        Untick a checkbox (skips if already unchecked).
               target: checkbox label / description

select_date    Set ANY date picker — native HTML5 or custom widget (React-Datepicker,
               Bootstrap Datepicker, Material UI, jQuery UI, Flatpickr, Pikaday, etc.).
               Dynamically navigates to correct month/year and clicks the date.
               target: date field/picker label   value: date as "YYYY-MM-DD" or "MM/DD/YYYY"

set_slider     Drag a range slider to a numeric value.
               target: slider element description   value: numeric value

upload_file    Attach one or more files to a file input.
               target: file input / "Choose File" / "Browse" button
               value: absolute path  (multiple: path1|path2)

─── CLICK / INTERACTION ACTIONS ─────────────────────────────
click          Single left-click on any button, link, icon, or element.
               target: element description
               For icon-only elements (SVG, badge, nav chrome):
                 ALWAYS include "icon" or "logo" in target so the system knows
                 it's a visual element, NOT a text button.
                 Examples:
                   "cart icon"          (shopping cart navigation)
                   "menu icon"          (hamburger navigation menu)
                   "profile icon"       (user avatar / account menu)
                   "notification icon"  (bell / alerts badge)
                   "close icon"         (dismiss / close button)
                 DO NOT describe icon targets like text buttons
                 ("Add to cart" is a TEXT button; "cart icon" is the nav badge)

dblclick       Double-click (e.g. "Double Click Me" button).
               target: element description

rightclick     Right-click to open context menu.
               target: element description

hover          Hover over element (reveals tooltip, dropdown, or sub-menu).
               target: element description

─── KEYBOARD ─────────────────────────────────────────────────
press_key      Press a keyboard key or shortcut.
               target: key name — Enter, Escape, Tab, Space, ArrowDown, ArrowUp,
                                   ArrowLeft, ArrowRight, Backspace, Delete,
                                   Ctrl+A, Ctrl+C, Ctrl+V, Ctrl+Enter, F5, etc.

─── TABLE ACTIONS ────────────────────────────────────────────
table_action   Find a row by cell content and click an action within it.
  / row_action Works with any table type (HTML table, DataTables, Ag-Grid, react-table).
               Automatically pages through pagination to find the row.
               target: identifying text in the row (e.g. "Cierra Vega", "INV-001")
               value:  action to perform (edit / delete / view / approve / any button text)

─── ALERT / DIALOG ACTIONS (JavaScript browser dialogs) ──────
accept_alert   Register handler THEN click the trigger. Accepts alert/confirm/prompt with OK.
               Use when a button click triggers alert()/confirm().
               target: element that triggers the alert (or "alert" if already open)

dismiss_alert  Like accept_alert but clicks Cancel/Dismiss.
               target: element that triggers the confirm/prompt dialog

fill_alert     Click trigger → JS prompt dialog opens → fill text → accept.
               target: element that triggers the prompt   value: text to enter in prompt

─── POPUP / MODAL ────────────────────────────────────────────
After clicking a button that opens a modal, the next PAGE NODE automatically scopes
all interactions inside the modal. No special action needed. Use fill/click/verify normally.

─── IFRAME ACTIONS ──────────────────────────────────────────
switch_frame   Scope all subsequent element actions to an iframe.
               target or value: iframe CSS selector (e.g. "#mce_0_ifr", "iframe[title='...']",
                                "iframe:nth-child(1)")

exit_frame     Return to the main page context after completing iframe work.

─── TAB / WINDOW ACTIONS ────────────────────────────────────
switch_tab     Switch to a browser tab/window.
               value: "1" (main/first), "2" (second tab), "last" (most recently opened)

close_tab      Close the current tab and return to the previous one.

─── FILE DOWNLOAD ────────────────────────────────────────────
download       Click a download link/button and save the file locally.
  / click_download
               target: link or button text   value: (optional) save file path

─── SCROLL ───────────────────────────────────────────────────
scroll_to      Scroll to bring an element into view, or scroll the page.
  / scroll     ALWAYS use this for "scroll up/down", "go to top/bottom of page".
               DO NOT use action:click for scroll intentions.
               target: "top" → scroll to page top
               target: "bottom" → scroll to page bottom
               target: element description → scroll that element into view
               expected_after: OMIT — scroll position is not text-verifiable

─── ADVANCED FORM ACTIONS ────────────────────────────────────
fill_rich_text   Fill a rich-text editor (TinyMCE, Quill, CKEditor, Slate, CodeMirror).
                 target: editor label/container  value: text to type

fill_otp         Fill an OTP / verification code into split single-character inputs.
  / enter_otp    target: "OTP input" or container  value: the code (e.g. "123456")

type_select      Type into auto-complete/typeahead and select a suggestion.
  / autocomplete target: input field  value: "search_text|option_to_select"
                                (e.g. "Rea|React" types "Rea" and picks "React")

multi_select     Select multiple options (Ctrl+click or native multiple select).
                 target: select element  value: comma-separated options
                 (e.g. value: "React,Angular,Vue")

set_date_range   Set start + end dates in a date range picker.
                 target: date range input  value: "YYYY-MM-DD|YYYY-MM-DD"

─── WIDGET ACTIONS ───────────────────────────────────────────
toggle           Set a toggle/switch to on or off.
  / set_toggle   target: toggle element  value: "on" or "off"

rate / star_rating  Click the nth star in a star-rating widget.
                 target: rating container  value: star number (1-5)

tree_expand      Expand a tree view node.
                 target: node label text

infinite_scroll  Scroll down to load more content (infinite scroll).
                 target: text to look for while scrolling  value: max scroll attempts

set_color        Set a color picker to a specific value.
                 target: color input element  value: "#RRGGBB" hex color

canvas_click     Click inside a <canvas> element at percentage coordinates.
                 target: canvas element  value: "x_pct,y_pct" (e.g. "0.5,0.3")

─── PROGRESS / NOTIFICATION ──────────────────────────────────
wait_progress    Wait for a progress bar to reach a percentage threshold.
                 target or value: target percentage (default 100)

wait_toast       Wait for a toast/snackbar notification and capture its text.

─── WAIT / ASSERT ────────────────────────────────────────────
wait           Pause.   value: milliseconds (default 1500)
wait_for_text  Wait for specific text to appear (up to 15s).   target: text to wait for
verify         Assert visible content.   target: text or element description
navigate       Go to a URL.   value: full URL

════════════════════════════════════════════════════════════
  EXPECTED_AFTER RULES
════════════════════════════════════════════════════════════
ALWAYS set expected_after to the OBSERVABLE result. Choose from these patterns:

fill                → "{field} field shows entered value"
select/select_custom→ "{option} selected in dropdown"
check               → "checkbox checked"
select_date         → "date {value} selected in picker"
set_slider          → "slider at value {value}"
upload_file         → "file name visible" or "file attached"
click submit/save   → "form submitted" or "success message visible"
click add/new       → "popup opened" or "modal dialog visible"
dblclick            → "double click confirmation visible"
rightclick          → "right-click context menu visible"
table_action edit   → "edit form or modal opened"
table_action delete → "row removed from table"
accept_alert        → "alert accepted, result message visible"
fill_alert          → "prompt accepted with value"
switch_frame        → "switched to frame context"
switch_tab          → "new tab focused"
hover               → "tooltip or sub-menu visible"
verify              → the thing being verified (same as target)
wait_for_text       → "{text} visible on page"
scroll_to           → OMIT expected_after (scroll position is not text-verifiable)

NAVIGATION expected_after (click that causes URL change):
  Use the destination PAGE NAME + "loaded" — e.g.:
    click Login button            → "inventory page loaded"
    click cart icon               → "cart page loaded"
    click Logout                  → "login page loaded"
    click Back to products        → "products page loaded"
  DO NOT use vague phrases like "login successful", "navigated", "redirected".
  The system verifies navigation by URL path, not page text.

CRITICAL ANTI-PATTERNS — NEVER do these:
  ✗ expected_after: "login successful"     → page has no such text
  ✗ expected_after: "page scrolled"        → unverifiable
  ✗ expected_after: "navigation complete"  → too vague
  ✗ action: "click", target: "bottom of page" → use scroll_to instead
  ✗ action: "click", target: "top of page"    → use scroll_to instead

════════════════════════════════════════════════════════════
  STEP SPLITTING RULE
════════════════════════════════════════════════════════════
"enter first name John enter last name Doe click Submit"
→ {"action":"fill","target":"First Name","value":"John","expected_after":"First Name shows John"}
→ {"action":"fill","target":"Last Name","value":"Doe","expected_after":"Last Name shows Doe"}
→ {"action":"click","target":"Submit button","value":"","expected_after":"form submitted"}

════════════════════════════════════════════════════════════
  TEST DATA GENERATION RULES  ← CRITICAL
════════════════════════════════════════════════════════════
When steps use {placeholder} tokens:
1. Use {placeholder} in step values for user-overridable fields.
2. ALWAYS populate test_data with REALISTIC sample values — NEVER leave values empty "".
3. Values must match the field type:
   - Age / year / number fields  → integer (e.g. "28", "1990", "50000")
   - Email fields                → valid email (e.g. "john.doe@example.com")
   - Name fields                 → real name (e.g. "Jane", "Smith")
   - Phone fields                → real phone (e.g. "+1-555-0123")
   - Department / Category       → real word (e.g. "Engineering", "Sales")
   - Date fields                 → "YYYY-MM-DD" format (e.g. "1995-06-15")
   - URL fields                  → full URL (e.g. "https://example.com")
   - Username                    → slug (e.g. "test_user_42")
   - Password                    → strong (e.g. "TestPass123!")
4. Each page's test_data only needs keys for that page's {placeholder} tokens.
5. If the goal says "use data X" or provides specific values → use those; otherwise generate.

════════════════════════════════════════════════════════════
  FULL EXAMPLE — covers all major patterns
════════════════════════════════════════════════════════════
Output ONLY the JSON object. No markdown, no explanation.

{
  "nodes": [
    {
      "id": "page_1",
      "type": "page",
      "name": "Practice Form",
      "url_pattern": null,
      "description": "Fill registration form with all widget types",
      "steps": [
        {"action":"fill",        "target":"First Name",         "value":"{first_name}",  "expected_after":"First Name shows entered value"},
        {"action":"fill",        "target":"Last Name",          "value":"{last_name}",   "expected_after":"Last Name shows entered value"},
        {"action":"fill",        "target":"Email",              "value":"{email}",       "expected_after":"Email shows entered value"},
        {"action":"check",       "target":"Sports hobby checkbox","value":"",            "expected_after":"Sports checkbox checked"},
        {"action":"select",      "target":"State dropdown",     "value":"NCR",           "expected_after":"NCR selected in State"},
        {"action":"select_custom","target":"City dropdown",     "value":"Delhi",         "expected_after":"Delhi selected in City"},
        {"action":"select_date", "target":"Date of Birth",      "value":"1990-05-15",    "expected_after":"date 1990-05-15 selected in picker"},
        {"action":"upload_file", "target":"Choose File button", "value":"C:/tmp/cv.pdf","expected_after":"cv.pdf file name visible"},
        {"action":"click",       "target":"Submit button",      "value":"",              "expected_after":"Thanks for submitting form visible"}
      ],
      "test_data":{"first_name":"Jane","last_name":"Smith","email":"jane.smith@example.com"},
      "scenarios":[]
    },
    {
      "id":"linker_1_2",
      "type":"linker",
      "name":"Navigate to Alerts",
      "from_page":"page_1","to_page":"page_2",
      "steps":[
        {"action":"click","target":"Alerts, Frame & Windows accordion","value":"","expected_after":"Alerts sub-items visible"},
        {"action":"click","target":"Alerts","value":"","expected_after":"Alerts page loaded"}
      ],
      "url_signal":"/alerts"
    },
    {
      "id":"page_2",
      "type":"page",
      "name":"Alerts",
      "url_pattern":null,
      "description":"Test all JS alert / dialog types",
      "steps":[
        {"action":"accept_alert", "target":"Click me button for simple alert","value":"",          "expected_after":"alert accepted"},
        {"action":"accept_alert", "target":"On button click, confirm box will appear","value":"",  "expected_after":"You selected Ok visible"},
        {"action":"fill_alert",   "target":"On button click, prompt box will appear","value":"Testbot","expected_after":"You entered Testbot visible"}
      ],
      "test_data":{},"scenarios":[]
    },
    {
      "id":"linker_2_3",
      "type":"linker",
      "name":"Navigate to Web Tables",
      "from_page":"page_2","to_page":"page_3",
      "steps":[
        {"action":"click","target":"Elements accordion","value":"","expected_after":"Elements sub-items visible"},
        {"action":"click","target":"Web Tables","value":"","expected_after":"Web Tables page loaded"}
      ],
      "url_signal":"/webtables"
    },
    {
      "id":"page_3",
      "type":"page",
      "name":"Web Tables",
      "url_pattern":null,
      "description":"Add a row, then edit and delete it",
      "steps":[
        {"action":"click",        "target":"Add button",         "value":"",              "expected_after":"popup Registration Form opened"},
        {"action":"fill",         "target":"First Name",         "value":"{fn}",          "expected_after":"First Name shows entered value"},
        {"action":"fill",         "target":"Last Name",          "value":"{ln}",          "expected_after":"Last Name shows entered value"},
        {"action":"fill",         "target":"Email",              "value":"{em}",          "expected_after":"Email shows entered value"},
        {"action":"fill",         "target":"Age",                "value":"30",            "expected_after":"Age shows 30"},
        {"action":"fill",         "target":"Salary",             "value":"50000",         "expected_after":"Salary shows 50000"},
        {"action":"fill",         "target":"Department",         "value":"QA",            "expected_after":"Department shows QA"},
        {"action":"click",        "target":"Submit button",      "value":"",              "expected_after":"new row visible in table"},
        {"action":"table_action", "target":"{fn}",               "value":"edit",          "expected_after":"edit form opened"},
        {"action":"fill",         "target":"Salary",             "value":"60000",         "expected_after":"Salary updated to 60000"},
        {"action":"click",        "target":"Submit button",      "value":"",              "expected_after":"table row updated"},
        {"action":"table_action", "target":"{fn}",               "value":"delete",        "expected_after":"row removed from table"}
      ],
      "test_data":{"fn":"Alex","ln":"Johnson","em":"alex.johnson@example.com"},"scenarios":[]
    },
    {
      "id":"linker_3_4",
      "type":"linker",
      "name":"Navigate to Frames",
      "from_page":"page_3","to_page":"page_4",
      "steps":[
        {"action":"click","target":"Alerts, Frame & Windows accordion","value":"","expected_after":"sub-items visible"},
        {"action":"click","target":"Nested Frames","value":"","expected_after":"Nested Frames page loaded"}
      ],
      "url_signal":"/nestedframes"
    },
    {
      "id":"page_4",
      "type":"page",
      "name":"Nested Frames",
      "url_pattern":null,
      "description":"Interact with elements inside iframes",
      "steps":[
        {"action":"switch_frame","target":"frame[name='frame1']","value":"","expected_after":"switched to outer frame"},
        {"action":"verify",      "target":"Parent frame",         "value":"",             "expected_after":"Parent frame text visible"},
        {"action":"exit_frame",  "target":"",                     "value":"",             "expected_after":"returned to main page"},
        {"action":"switch_frame","target":"iframe[srcdoc]",       "value":"",             "expected_after":"switched to inner frame"},
        {"action":"verify",      "target":"Child Iframe",         "value":"",             "expected_after":"Child Iframe text visible"},
        {"action":"exit_frame",  "target":"",                     "value":"",             "expected_after":"returned to main page"}
      ],
      "test_data":{},"scenarios":[]
    }
  ]
}"""


def parse_flow(raw_goal: str, start_url: str, session_id: str = "") -> Dict:
    """
    Parse a raw multi-page goal into a FlowPlan dict.
    Returns: {flow_id, raw_goal, start_url, nodes: [PageNode|LinkerNode]}
    """
    sid = session_id or "flow_parser"
    terminal_log(sid, "FlowParser", f"Parsing flow goal ({len(raw_goal)} chars)", level="INFO")

    nodes = None

    if HAS_LLM:
        try:
            prompt = f"""URL: {start_url}
GOAL: {raw_goal}

Parse this into a FlowPlan. Output ONLY the JSON object."""
            raw = call_llm(prompt, system=_FLOW_SYSTEM, session_id=sid,
                           agent="FlowParser", max_tokens=3000)
            raw = strip_fences(raw)
            m = re.search(r'\{.*\}', raw, re.DOTALL)
            if m:
                parsed = json.loads(m.group())
                nodes = parsed.get("nodes") or []
                terminal_log(sid, "FlowParser",
                             f"LLM parsed {len(nodes)} nodes", level="SUCCESS")
        except Exception as e:
            terminal_log(sid, "FlowParser",
                         f"LLM parse failed ({e}), using heuristic", level="WARN")

    if not nodes:
        nodes = _heuristic_parse(raw_goal, start_url)
        terminal_log(sid, "FlowParser",
                     f"Heuristic parsed {len(nodes)} nodes", level="INFO")

    nodes = _normalize_nodes(nodes)

    return {
        "flow_id":   uuid.uuid4().hex[:12],
        "raw_goal":  raw_goal,
        "start_url": start_url,
        "nodes":     nodes,
    }


def extract_test_data_keys(nodes: List[Dict]) -> Dict[str, str]:
    """Scan all step values in nodes for {placeholder} tokens.

    Returns a dict {key: value} where values are:
    - Already populated by the LLM (from node.test_data) �� used as-is
    - Otherwise generated by _llm_generate_values() for any remaining empty keys
    """
    # 1. Collect all placeholder keys across all nodes
    all_keys: set = set()
    for node in nodes:
        for step in node.get("steps", []):
            val = step.get("value", "") or ""
            for match in re.findall(r'\{(\w+)\}', val):
                all_keys.add(match)

    if not all_keys:
        return {}

    # 2. Merge test_data already provided by LLM in each node
    merged: Dict[str, str] = {}
    for node in nodes:
        for k, v in (node.get("test_data") or {}).items():
            if v and str(v).strip():
                merged[k] = str(v)

    # 3. Find keys still missing real values
    empty_keys = {k for k in all_keys if not merged.get(k)}

    # 4. Use LLM to generate values for empty keys (with step context)
    if empty_keys:
        step_context = []
        for node in nodes:
            for step in (node.get("steps") or []):
                val = step.get("value", "") or ""
                keys_in_step = re.findall(r'\{(\w+)\}', val)
                if any(k in empty_keys for k in keys_in_step):
                    step_context.append({
                        "action": step.get("action", ""),
                        "target": step.get("target", ""),
                        "placeholder": keys_in_step,
                    })
        generated = _llm_generate_values(empty_keys, step_context)
        merged.update(generated)

    # 5. Ensure every key has a value (smart heuristic fallback for any still empty)
    from agents.agentic.executor import _smart_generate_value
    for k in all_keys:
        if not merged.get(k):
            merged[k] = _smart_generate_value(k, k.replace("_", " "))

    return {k: merged[k] for k in sorted(all_keys)}


_TEST_DATA_GEN_SYSTEM = """You are a test data generator for UI automation.
Given a list of placeholder keys and the form fields they fill, return a JSON object
with realistic test values for each key.

RULES:
- Age / salary / year / numeric fields → integer string ("28", "50000")
- Email → valid format ("firstname.lastname@example.com")
- Name fields → real first/last names
- Phone → "+1-555-0123" format
- Date → "YYYY-MM-DD"
- Department / category / role → realistic word ("Engineering", "QA", "Sales")
- Username → safe slug ("testuser_42")
- Password → strong ("TestPass123!")
- URL → "https://example.com"
- Any other text field → realistic short value

Output ONLY a flat JSON object like: {"key1": "value1", "key2": "value2"}
No markdown fences, no explanation."""


def _llm_generate_values(
    empty_keys: set,
    step_context: List[Dict],
    session_id: str = "flow_parser",
) -> Dict[str, str]:
    """Call LLM to generate realistic values for placeholder keys."""
    if not HAS_LLM or not empty_keys:
        return {}
    try:
        context_lines = "\n".join(
            f"  - key={','.join(s['placeholder'])} fills field \"{s['target']}\" (action={s['action']})"
            for s in step_context[:20]
        )
        prompt = (
            f"Generate test data values for these placeholder keys:\n"
            f"Keys: {sorted(empty_keys)}\n\n"
            f"Context — each key's form field:\n{context_lines}\n\n"
            f"Return ONLY a JSON object with realistic values for each key."
        )
        raw = call_llm(prompt, system=_TEST_DATA_GEN_SYSTEM,
                       session_id=session_id, agent="TestDataGen", max_tokens=512)
        raw = strip_fences(raw)
        m = re.search(r'\{[^{}]+\}', raw, re.DOTALL)
        if m:
            data = json.loads(m.group())
            return {str(k): str(v) for k, v in data.items() if k in empty_keys}
    except Exception:
        pass
    return {}


# ── Heuristic fallback ─────────────────────────────────────────────────────────
#
# Enterprise parsing strategy (3-pass):
#   Pass 1 — coarse split on "then" / "," / ";" connectors
#   Pass 2 — fine split each chunk on action-verb boundaries so that
#             "enter first name enter last name click Submit" becomes 3 sentences
#   Pass 3 — classify sentences as PAGE or NAV, group consecutive NAVs
#             (accordion expansion + sub-item click) into ONE linker
#

# Verbs that START a new browser action — used as split boundaries in Pass 2
_VERB_BOUNDARY = re.compile(
    r'(?<=\S)\s+'
    r'(?=(?:'
        r'enter|fill|type|input'
        r'|click\s+on\s+|click\s+'
        r'|double[- ]?click\s+|right[- ]?click\s+'
        r'|press\s+|tap\s+'
        r'|select\s+|choose\s+|pick\s+'
        r'|check\s+|uncheck\s+|tick\s+|untick\s+'
        r'|upload\s+|attach\s+|browse\s+for\s+'
        r'|drag\s+|drop\s+'
        r'|scroll\s+|scroll\s+to\s+'
        r'|hover\s+|hover\s+over\s+'
        r'|switch\s+to\s+|switch\s+frame\s+|enter\s+frame\s+'
        r'|accept\s+|dismiss\s+|handle\s+alert'
        r'|download\s+'
        r'|set\s+date\s+|select\s+date\s+|pick\s+date\s+'
        r'|set\s+slider\s+|move\s+slider\s+'
        r'|verify\s+|check\s+|assert\s+|confirm\s+|validate\s+'
        r'|wait\s+for\s+|wait\s+until\s+'
        r'|navigate\s+to\s+|go\s+to\s+'
        r'|open\s+'
        r'|delete\s+row\s+|edit\s+row\s+|click\s+row\s+'
        r'|you\s+will\s+|you\s+should\s+'
    r')\w)',
    re.IGNORECASE,
)

# Noise sentence prefixes that carry no semantic meaning
_NOISE_PREFIX = re.compile(
    r'^(?:'
        r'you\s+will\s+|you\s+should\s+|you\s+can\s+'
        r'|now\s+(?:you\s+)?|and\s+then\s+'
        r'|after\s+that\s+|also\s+|please\s+|just\s+'
        r'|finally\s+|next\s+'
    r')',
    re.IGNORECASE,
)

# Noise words that should NOT appear at the start of a step target
_TARGET_NOISE = re.compile(
    r'^(?:the\s+|a\s+|an\s+|one\s+|on\s+the\s+|on\s+|that\s+)',
    re.IGNORECASE,
)


def _clean(s: str) -> str:
    """Strip noise prefixes and normalise whitespace."""
    return _NOISE_PREFIX.sub('', s).strip()


def _clean_target(t: str) -> str:
    """Strip leading noise articles/prepositions from a step target."""
    return _TARGET_NOISE.sub('', t).strip()


def _split_on_action_verbs(text: str) -> List[str]:
    """
    Pass-2 splitter: break a multi-action chunk into individual action sentences.

    "enter first name enter last name click Submit"
    → ["enter first name", "enter last name", "click Submit"]
    """
    cleaned = _clean(text)
    parts   = _VERB_BOUNDARY.split(cleaned)
    result  = []
    for p in parts:
        p = _clean(p.strip())
        if p:
            result.append(p)
    return result or [cleaned or text.strip()]


def _is_nav_sentence(s: str) -> bool:
    """True when sentence is a URL-changing navigation (sidebar/menu click, navigate-to)."""
    sl = _clean(s).lower()
    return bool(
        re.search(r'navigate\s+to', sl)
        or re.search(r'go\s+to\s+\w[\w\s]*page', sl)
        or re.search(r'click\s+\w[\w\s]{0,30}(?:in|from|on)\s+(?:left\s+)?'
                     r'(?:sidebar|menu|nav(?:igation)?|bar)', sl)
        or re.search(r'select\s+\w+\s+(?:from|in)\s+(?:sidebar|menu|nav)', sl)
        or re.search(r'open\s+\w[\w\s]*page', sl)
    )


def _is_menu_subitem(s: str) -> bool:
    """
    True when sentence looks like clicking an accordion/menu sub-item
    that follows a sidebar-open click.  e.g. "select Buttons" / "click Buttons"
    after "click Elements in left sidebar".

    We detect: single-verb + short-noun (≤3 words) with no button/form/field terms.
    """
    sl = _clean(s).lower().strip()
    m = re.match(r'^(?:select|click(?:\s+on)?)\s+([\w][\w\s]{0,30})$', sl)
    if not m:
        return False
    target_words = m.group(1).strip().split()
    if len(target_words) > 3:
        return False
    # If target mentions form elements, it is a page interaction, not nav
    if re.search(r'\b(?:button|btn|field|input|form|checkbox|radio|box)\b',
                 m.group(1), re.I):
        return False
    return True


def _heuristic_parse(goal: str, start_url: str) -> List[Dict]:
    """
    Enterprise-grade rule-based flow parser (3-pass).

    Works correctly for goals like:
      "enter first name enter last name enter username enter password
       click register button then click Elements in left sidebar
       then select Buttons then click Click Me button click Double Click Me
       button click Right Click Me button"
    """
    # ── Pass 1: coarse split on explicit connectors ────────────────────────────
    raw = re.split(r'\s*,\s*|\s*;\s*|\s+then\s+', goal, flags=re.I)
    raw = [r.strip() for r in raw if r.strip()]

    # ── Pass 2: fine split each chunk on action-verb boundaries ───────────────
    sentences: List[str] = []
    for chunk in raw:
        sentences.extend(_split_on_action_verbs(chunk))

    # ── Pass 3: classify & segment ────────────────────────────────────────────
    # Rules:
    #   • A NAV sentence changes the page URL.
    #   • A sentence that immediately follows a NAV sentence and looks like a
    #     menu sub-item (short click/select) is ALSO treated as NAV — this groups
    #     "click Elements in sidebar" + "select Buttons" into ONE linker.
    #   • Consecutive NAV sentences are merged into ONE linker.

    segments: List[tuple] = []   # [('page'|'nav', [str, ...])]
    prev_was_nav = False

    for sent in sentences:
        is_nav = _is_nav_sentence(sent) or (prev_was_nav and _is_menu_subitem(sent))

        if segments and segments[-1][0] == ('nav' if is_nav else 'page'):
            segments[-1][1].append(sent)
        else:
            segments.append(('nav' if is_nav else 'page', [sent]))

        prev_was_nav = is_nav

    # Ensure the sequence starts and ends with a page segment
    if not segments or segments[0][0] == 'nav':
        segments.insert(0, ('page', []))
    if segments[-1][0] == 'nav':
        segments.append(('page', []))

    # Separate page and nav (linker) segments
    page_segs: List[List[str]] = [sents for t, sents in segments if t == 'page']
    nav_segs:  List[List[str]] = [sents for t, sents in segments if t == 'nav']

    # Filter out empty page segments (can appear when goal starts with nav)
    page_segs_nonempty = [s for s in page_segs if s]

    page_names = _infer_page_names(
        [' '.join(s) for s in page_segs_nonempty], start_url
    )

    # Build page-name list matching all page_segs (including empty start pages)
    full_names: List[str] = []
    name_iter  = iter(page_names)
    for segs in page_segs:
        if segs:
            full_names.append(next(name_iter, "Page"))
        else:
            # Empty page before first nav — use URL slug
            path = start_url.rstrip("/").split("/")[-1] or "Main"
            full_names.append(path.capitalize())

    # ── Build nodes ────────────────────────────────────────────────────────────
    nodes: List[Dict] = []
    pg_num  = 0
    nav_idx = 0

    for pg_seg_idx, page_sents in enumerate(page_segs):
        pg_num += 1
        pg_id  = f"page_{pg_num}"
        name   = full_names[pg_seg_idx] if pg_seg_idx < len(full_names) else f"Page{pg_num}"

        nodes.append({
            "id":          pg_id,
            "type":        "page",
            "name":        name,
            "url_pattern": None,
            "description": f"Actions on {name}",
            "steps":       [_sentence_to_step(s) for s in page_sents],
            "test_data":   {},
            "scenarios":   [],
        })

        if nav_idx < len(nav_segs):
            nav_sents  = nav_segs[nav_idx]
            nav_idx   += 1
            nxt_pg_id  = f"page_{pg_num + 1}"
            nxt_name   = (full_names[pg_seg_idx + 1]
                          if pg_seg_idx + 1 < len(full_names) else "Next")
            url_sig    = _infer_url_signal(nav_sents)
            nodes.append({
                "id":          f"linker_{pg_num}_{pg_num + 1}",
                "type":        "linker",
                "name":        f"Navigate to {nxt_name}",
                "from_page":   pg_id,
                "to_page":     nxt_pg_id,
                "description": "; ".join(nav_sents),
                "steps":       [_sentence_to_step(s) for s in nav_sents],
                "url_signal":  url_sig,
            })

    if not nodes:
        nodes = [{
            "id": "page_1", "type": "page",
            "name": "Main", "url_pattern": None,
            "description": goal[:80],
            "steps":       [_sentence_to_step(goal)],
            "test_data":   {}, "scenarios": [],
        }]

    return nodes


def _sentence_to_step(s: str) -> Dict:
    """Convert a single natural-language action sentence to a step dict."""
    raw = s.strip()
    sl  = _clean(raw).lower()

    # ── Determine action from leading verb ──────────────────────────────────
    if re.match(r'^(?:fill|enter|type|input)\b', sl):
        action = "fill"
    elif re.match(r'^(?:verify|assert|validate)\b', sl):
        action = "verify"
    elif re.match(r'^(?:navigate\s+to|go\s+to|open\b)', sl):
        action = "navigate"
    elif re.match(r'^(?:double[- ]?click|dbl[- ]?click)\b', sl):
        action = "dblclick"
    elif re.match(r'^right[- ]?click\b', sl):
        action = "rightclick"
    elif re.match(r'^(?:check|tick)\b', sl):
        action = "check"
    elif re.match(r'^(?:uncheck|untick)\b', sl):
        action = "uncheck"
    elif re.match(r'^(?:select\s+date|pick\s+date|set\s+date|choose\s+date)\b', sl):
        action = "select_date"
    elif re.match(r'^(?:upload|attach|browse\s+for)\b', sl):
        action = "upload_file"
    elif re.match(r'^drag\b', sl):
        action = "drag_to"
    elif re.match(r'^(?:scroll\s+to|scroll)\b', sl):
        action = "scroll_to"
    elif re.match(r'^hover\b', sl):
        action = "hover"
    elif re.match(r'^(?:accept\s+alert|dismiss\s+alert|handle\s+alert)\b', sl):
        action = "accept_alert" if "accept" in sl else "dismiss_alert"
    elif re.match(r'^(?:switch\s+(?:to\s+)?frame|enter\s+frame)\b', sl):
        action = "switch_frame"
    elif re.match(r'^(?:exit\s+frame|leave\s+frame)\b', sl):
        action = "exit_frame"
    elif re.match(r'^(?:switch\s+tab|focus\s+tab)\b', sl):
        action = "switch_tab"
    elif re.match(r'^(?:download|click\s+download)\b', sl):
        action = "download"
    elif re.match(r'^(?:wait\s+for|wait\s+until)\b', sl):
        action = "wait_for_text"
    elif re.match(r'^wait\b', sl):
        action = "wait"
    elif re.match(r'^(?:set\s+slider|move\s+slider|slide)\b', sl):
        action = "set_slider"
    elif re.match(r'^(?:choose|pick)\b', sl):
        action = "select_custom"
    elif re.match(r'^select\b', sl):
        action = "select"
    elif re.match(r'^(?:press|key)\b', sl):
        action = "press_key"
    elif re.match(r'^(?:delete\s+row|edit\s+row|click\s+row)\b', sl):
        action = "table_action"
    else:
        action = "click"

    # ── Extract value ────────────────────────────────────────────────────────
    value_m = re.search(r'(?:with|value|=|to\s+["\'"]?)\s*["\']?(.+?)["\']?\s*$', raw, re.I)
    value   = value_m.group(1).strip() if value_m else ""

    # ── Strip leading verb(s) to get the target ──────────────────────────────
    target = re.sub(
        r'^(?:you\s+will\s+|you\s+should\s+)?'
        r'(?:double[- ]?click\s+on\s+|double[- ]?click\s+'
        r'|right[- ]?click\s+on\s+|right[- ]?click\s+'
        r'|check\s+|uncheck\s+|tick\s+|untick\s+'
        r'|fill\s+|enter\s+|type\s+|input\s+'
        r'|click\s+on\s+|click\s+'
        r'|press\s+key\s+|press\s+|tap\s+'
        r'|select\s+date\s+(?:for\s+)?|pick\s+date\s+(?:for\s+)?'
        r'|select\s+|choose\s+|pick\s+'
        r'|upload\s+(?:file\s+)?(?:to\s+)?|attach\s+|browse\s+for\s+'
        r'|drag\s+|scroll\s+to\s+|scroll\s+|hover\s+(?:over\s+)?'
        r'|accept\s+alert\s+(?:on\s+)?|dismiss\s+alert\s+(?:on\s+)?'
        r'|handle\s+alert\s+(?:on\s+)?'
        r'|switch\s+(?:to\s+)?frame\s+|enter\s+frame\s+|exit\s+frame\s*'
        r'|switch\s+tab\s+|download\s+'
        r'|wait\s+for\s+|wait\s+until\s+|wait\s+'
        r'|set\s+slider\s+(?:to\s+)?|move\s+slider\s+'
        r'|delete\s+row\s+|edit\s+row\s+|click\s+row\s+'
        r'|verify\s+(?:that\s+)?|assert\s+(?:that\s+)?|validate\s+'
        r'|navigate\s+to\s+|go\s+to\s+|open\s+)',
        '', raw, flags=re.I, count=1
    ).strip()
    target = _clean_target(target)

    return {"action": action, "target": target, "value": value,
            "expected_after": _infer_expected_after(action, target)}


def _infer_expected_after(action: str, target: str) -> str:
    """
    Generate a best-effort expected_after string for heuristic-parsed steps.
    Returns "" when no safe inference is possible (avoids false failures).
    """
    tl = target.lower()

    # ── Non-click actions ────────────────────────────────────────────────────
    if action in ("fill", "type"):
        return ""   # noisy — field value varies; skip
    if action == "verify":
        return target
    if action == "navigate":
        return "page loaded"
    if action in ("check", "tick"):
        return "checkbox checked"
    if action in ("uncheck", "untick"):
        return "checkbox unchecked"
    if action in ("select", "select_custom"):
        return "option selected in dropdown"
    if action in ("select_date", "pick_date", "set_date"):
        return "date selected in picker"
    if action in ("set_slider", "slider"):
        return "slider value updated"
    if action in ("upload_file", "attach_file"):
        return "file attached"
    if action in ("drag_to", "drag_drop"):
        return "element dropped at destination"
    if action in ("scroll", "scroll_to"):
        return "element scrolled into view"
    if action == "hover":
        return "tooltip or submenu visible"
    if action in ("accept_alert", "handle_alert"):
        return "alert accepted"
    if action == "dismiss_alert":
        return "dialog dismissed"
    if action == "fill_alert":
        return "prompt accepted with entered value"
    if action in ("switch_frame", "enter_frame"):
        return "switched to frame context"
    if action in ("exit_frame", "leave_frame"):
        return "returned to main page"
    if action in ("switch_tab", "focus_tab"):
        return "tab focused"
    if action == "close_tab":
        return "tab closed"
    if action in ("download", "click_download"):
        return "file downloaded"
    if action in ("wait_for_text", "wait_until"):
        return f"{target} visible"
    if action == "wait":
        return "wait completed"
    if action == "press_key":
        return "key pressed"
    if action in ("table_action", "row_action"):
        tl2 = target.lower()
        if "delete" in tl2 or "remove" in tl2:
            return "row removed from table"
        if "edit" in tl2 or "update" in tl2:
            return "edit form opened"
        return "row action executed"

    # ── Advanced form / widget actions ───────────────────────────────────────
    if action in ("fill_rich_text", "type_rich_text", "rich_text"):
        return "text entered in rich text editor"
    if action in ("fill_otp", "otp", "enter_otp"):
        return "OTP entered"
    if action in ("type_select", "autocomplete", "type_and_select"):
        return "suggestion selected from autocomplete"
    if action in ("multi_select", "select_multiple", "multiselect"):
        return "multiple options selected"
    if action in ("set_date_range", "date_range", "pick_date_range"):
        return "date range selected"
    if action in ("toggle", "set_toggle", "toggle_switch"):
        desired = str(target).lower()
        return f"toggle switched {'on' if 'on' in desired or 'true' in desired else 'off'}"
    if action in ("rate", "star_rating", "click_star"):
        return f"star rating set"
    if action in ("tree_expand", "expand_tree_node"):
        return f"tree node '{target}' expanded"
    if action in ("infinite_scroll", "scroll_load"):
        return "content loaded via scroll"
    if action in ("set_color", "color_pick"):
        return "color value set"
    if action in ("canvas_click", "click_canvas"):
        return "canvas interaction performed"
    if action in ("wait_progress", "progress_wait"):
        return "progress completed"
    if action in ("wait_toast", "wait_notification"):
        return "notification message captured"

    # ── Click actions — inferred from target text ────────────────────────────
    if action in ("click", "ensure_expanded"):
        if re.search(r'\bdouble[- ]?click\b|\bdbl[- ]?click\b', tl):
            return "double click confirmation message visible"
        if re.search(r'\bright[- ]?click\b|\bcontext[- ]?menu\b', tl):
            return "right click context menu visible"
        if re.search(r'\bregister\b|\bsign\s*up\b|\bcreate\s+account\b', tl):
            return "registration submitted"
        if re.search(r'\blogin\b|\bsign\s*in\b|\blog\s*in\b', tl):
            return "login succeeded"
        if re.search(r'\bsubmit\b|\bsave\b|\bconfirm\b|\bapply\b', tl):
            return "form submitted"
        if re.search(r'\badd\b|\bnew\b|\bcreate\b', tl):
            return "popup opened or new item created"
        if re.search(r'\bdelete\b|\bremove\b', tl):
            return "item deleted"
        if re.search(r'\bdropdown\b|\baccordion\b|\bexpand\b|\bcollapse\b', tl):
            return "sub-items visible"
        if re.search(r'\bdownload\b', tl):
            return "file downloaded"
        if re.search(r'\balert\b|\bdialog\b|\bprompt\b|\bconfirm\b', tl):
            return "dialog appeared"
        return ""

    if action in ("dblclick", "double_click"):
        return "double click confirmation message visible"
    if action in ("rightclick", "right_click"):
        return "right click context menu visible"

    return ""


def _infer_page_names(page_texts: List[str], start_url: str) -> List[str]:
    """Infer human-readable page names from page sentence groups."""
    names = []
    for i, text in enumerate(page_texts):
        tl = text.lower()
        if any(w in tl for w in ("register", "sign up", "signup")):
            names.append("Register")
        elif any(w in tl for w in ("login", "sign in", "log in")):
            names.append("Login")
        elif any(w in tl for w in ("dashboard", "home", "welcome")):
            names.append("Dashboard")
        elif any(w in tl for w in ("button", "click me", "double click", "right click")):
            names.append("Buttons")
        elif any(w in tl for w in ("text box", "textbox", "text-box")):
            names.append("TextBox")
        elif any(w in tl for w in ("check box", "checkbox", "check-box")):
            names.append("CheckBox")
        elif any(w in tl for w in ("upload", "download")):
            names.append("UploadDownload")
        elif any(w in tl for w in ("alert", "confirm", "prompt")):
            names.append("Alerts")
        elif any(w in tl for w in ("table", "grid", "rows")):
            names.append("WebTables")
        elif any(w in tl for w in ("radio",)):
            names.append("RadioButton")
        elif any(w in tl for w in ("link",)):
            names.append("Links")
        elif i == 0 and start_url:
            path = start_url.rstrip("/").split("/")[-1] or "Main"
            names.append(path.capitalize())
        else:
            names.append(f"Page{i + 1}")
    return names


def _infer_url_signal(steps: List[str]) -> str:
    text = " ".join(steps).lower()
    patterns = [
        (r'button[s]?',       "/buttons"),
        (r'text.?box',        "/text-box"),
        (r'check.?box',       "/checkbox"),
        (r'radio',            "/radio-button"),
        (r'web.?table',       "/webtables"),
        (r'link[s]?',         "/links"),
        (r'upload',           "/upload-download"),
        (r'alert[s]?',        "/alerts"),
        (r'broken',           "/broken"),
        (r'frame[s]?',        "/frames"),
        (r'window[s]?',       "/browser-windows"),
        (r'tab[s]?',          "/browser-windows"),
        (r'tool.?tip',        "/tool-tips"),
        (r'menu',             "/menu"),
        (r'select.?menu',     "/select-menu"),
        (r'drag',             "/dragabble"),
        (r'drop',             "/droppable"),
        (r'resizable',        "/resizable"),
        (r'slider',           "/slider"),
        (r'progress',         "/progress-bar"),
        (r'login',            "/login"),
        (r'register',         "/register"),
        (r'profile',          "/profile"),
    ]
    for pat, sig in patterns:
        if re.search(pat, text):
            return sig
    # Extract last word as slug guess
    words = re.findall(r'\b[a-z]{3,}\b', text)
    if words:
        return "/" + words[-1]
    return "/"


# ── Node normalization ─────────────────────────────────────────────────────────

def _normalize_nodes(nodes: List[Dict]) -> List[Dict]:
    """Validate and clean up parsed nodes."""
    result = []
    page_count = 0

    for node in nodes:
        if not isinstance(node, dict):
            continue
        ntype = node.get("type", "page")

        if ntype == "page":
            page_count += 1
            node.setdefault("id", f"page_{page_count}")
            node.setdefault("name", f"Page {page_count}")
            node.setdefault("url_pattern", None)
            node.setdefault("description", "")
            node.setdefault("steps", [])
            node.setdefault("test_data", {})
            node.setdefault("scenarios", [])
            node["steps"] = _normalize_steps(node["steps"])

        elif ntype == "linker":
            node.setdefault("id", f"linker_{page_count}_{page_count+1}")
            node.setdefault("name", "Navigate")
            node.setdefault("from_page", f"page_{page_count}")
            node.setdefault("to_page", f"page_{page_count+1}")
            node.setdefault("description", "")
            node.setdefault("steps", [])
            node.setdefault("url_signal", "/")
            node["steps"] = _normalize_steps(node["steps"])

        result.append(node)

    # If nodes don't start with a page, prepend a minimal one
    if result and result[0].get("type") != "page":
        result.insert(0, {
            "id": "page_0", "type": "page", "name": "Start",
            "url_pattern": None, "description": "Starting page",
            "steps": [], "test_data": {}, "scenarios": [],
        })

    return result


def _normalize_steps(steps: Any) -> List[Dict]:
    if not isinstance(steps, list):
        return []
    valid_actions = {"fill", "click", "select", "navigate", "verify", "wait", "hover", "clear"}
    result = []
    for s in steps:
        if not isinstance(s, dict):
            continue
        action = str(s.get("action", "click")).lower()
        if action not in valid_actions:
            action = "click"
        result.append({
            "action":         action,
            "target":         str(s.get("target", "")).strip(),
            "value":          str(s.get("value", "")).strip(),
            "expected_after": str(s.get("expected_after", "")).strip(),
        })
    return result
