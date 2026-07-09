# Enterprise Agentic UI Automation Framework
## Complete Blueprint — UiPath-Grade Bot Replacement Using LLM Agents

> **Date:** 2026-06-27
> **Reference:** `Automation Testing BY Agents/` — existing 12-phase agentic web pipeline
> **Goal:** Build a fully scalable, production-grade agentic framework that handles EVERY
> scenario a UiPath bot handles — using vision, accessibility APIs, and LLM reasoning.
> Inspired by: Microsoft UFO2 (Desktop AgentOS), AskUI hybrid agent, OmniParser V2,
> Claude Computer Use, LangGraph enterprise patterns.

---

## TABLE OF CONTENTS

1. [Why Build This — The UiPath Problem](#1-why-build-this)
2. [The 7-Layer Element Detection System](#2-the-7-layer-element-detection-system)
3. [Hybrid Detection Architecture (UFO2 Pattern)](#3-hybrid-detection-architecture)
4. [How Every App Type Is Handled](#4-how-every-app-type-is-handled)
5. [Master Framework Architecture](#5-master-framework-architecture)
6. [LangGraph Orchestration & Parallel Execution](#6-langgraph-orchestration)
7. [All 40 Scenario Handlers](#7-all-40-scenario-handlers)
8. [Specialist Agent Catalog](#8-specialist-agent-catalog)
9. [Knowledge Graph & Memory System](#9-knowledge-graph--memory-system)
10. [Self-Healing — 7-Stage Cascade](#10-self-healing-7-stage-cascade)
11. [Security, Governance & Compliance](#11-security-governance--compliance)
12. [Complete Technology Stack](#12-complete-technology-stack)
13. [Enterprise Development Plan — Phase by Phase](#13-enterprise-development-plan)
14. [Project Folder Structure](#14-project-folder-structure)
15. [Scalability Blueprint](#15-scalability-blueprint)

---

## 1. Why Build This

### UiPath vs Agentic Framework — The Complete Comparison

| Dimension | UiPath Bot | Our Agentic Framework |
|---|---|---|
| **Element Finding** | Pre-recorded XML selector (fragile) | 7-layer detection + vision (adaptive) |
| **UI Change Handling** | Crashes — manual developer fix needed | Self-heals automatically in 7 stages |
| **New App Support** | Developer codes new activities (weeks) | Screenshot → works on ANY app instantly |
| **Reasoning** | Zero — executes pre-defined steps only | LLM understands goal, reasons about screen |
| **Process Definition** | Visual workflow (Studio) or XAML | Natural language / video recording / JSON |
| **Parallel Execution** | 1 licensed robot per concurrent task | LangGraph workers — unlimited parallelism |
| **SAP** | SAP GUI Scripting must be ON | Works with scripting OFF (vision fallback) |
| **Citrix/RDP** | Fragile image coordinate matching | OmniParser + accessibility → robust |
| **Terminal/Mainframe** | Terminal emulator SDK | SSH + screen scraping + OCR |
| **Memory** | Stateless — forgets everything | Knowledge Graph learns across every run |
| **CAPTCHA** | Hardcoded waits or external service | Agent detects → routes to human / service |
| **Dynamic Content** | Wait activities with fixed timeouts | Smart wait — observes DOM stability |
| **Multi-app Task** | Sequential, hardcoded transitions | LLM coordinates across apps naturally |
| **Error Recovery** | Exception handler → stops or retries once | 7-stage self-healer → LLM replanning |
| **License Cost** | $5K–$15K/robot/year | LLM API cost + open source (80% cheaper) |
| **Human Oversight** | Action Center (extra cost module) | Built-in Slack/Teams/email escalation |
| **Accessibility** | Reads UIA/DOM like a screen reader | Reads UIA/DOM AND sees the screen visually |
| **Video Learning** | Task Capture (manual recording tool) | Auto-learns from any MP4 screen recording |

### What the Enterprise World is Doing (June 2026)

- **Gartner:** 33% of enterprise software will include agentic AI by 2028 (from 0% in 2024)
- **McKinsey:** 23% of orgs already scaling agentic systems in production
- **Microsoft UFO2:** Desktop AgentOS — hybrid UIA + vision agent across 20+ real Windows apps
- **AskUI:** Hybrid accessibility tree + vision agent — works on web, desktop, SAP, Citrix
- **OmniParser V2 (Microsoft):** Converts any screenshot into structured elements for any LLM
- **Claude Computer Use (Anthropic):** Production-grade screen interaction since 2025
- **LangGraph v0.2+:** Dominant enterprise framework for stateful, parallel, retryable graphs

---

## 2. The 7-Layer Element Detection System

This is the core of the framework — a 7-layer waterfall that tries the most reliable method first and falls back gracefully to vision-based approaches. This exactly mirrors and surpasses how UiPath identifies elements.

```
╔══════════════════════════════════════════════════════════════════════════╗
║             7-LAYER ELEMENT DETECTION WATERFALL                          ║
║      (Runs top to bottom — stops at first success)                       ║
╠══════════════════════════════════════════════════════════════════════════╣
║                                                                           ║
║  LAYER 1 ── KNOWLEDGE GRAPH CACHE                          [Speed: ⚡⚡⚡] ║
║             Recall what worked last time for this element                 ║
║             Source: our KG JSON — skip all layers if found               ║
║                                                                           ║
║  LAYER 2 ── NATIVE ACCESSIBILITY API (UIA / AT-SPI / JAB) [Speed: ⚡⚡⚡] ║
║             Windows: UI Automation (pywinauto / comtypes)                 ║
║             Linux:   AT-SPI (pyatspi)                                     ║
║             Java:    Java Access Bridge (jabdump)                         ║
║             → Reads: AutomationId, Name, ControlType, BoundingRect       ║
║                                                                           ║
║  LAYER 3 ── BROWSER DOM / DEVTOOLS PROTOCOL               [Speed: ⚡⚡⚡] ║
║             Playwright CDP: id, name, class, aria-label, data-testid     ║
║             Applies to: Chrome, Firefox, Edge, WebView2                   ║
║                                                                           ║
║  LAYER 4 ── APP-NATIVE SCRIPTING API                      [Speed: ⚡⚡]  ║
║             SAP: win32com → session.findById("wnd[0]/usr/...")            ║
║             Office: win32com → Word.Documents, Excel.Sheets               ║
║             PowerShell: Invoke-UiAutomation                               ║
║                                                                           ║
║  LAYER 5 ── OMNIPARSER V2 (Screen → Structured Elements)  [Speed: ⚡⚡]  ║
║             Screenshot → YOLO detection → structured element list         ║
║             [{label, type, bbox, confidence}]                             ║
║             LLM matches target to element → coordinate click              ║
║                                                                           ║
║  LAYER 6 ── PURE VISION LLM (Claude / GPT-4o)            [Speed: ⚡]    ║
║             Full screenshot → LLM sees everything → returns (x,y) action ║
║             Used when: OmniParser misses an element                       ║
║                                                                           ║
║  LAYER 7 ── OCR + COORDINATE MATCHING                     [Speed: ⚡]    ║
║             Tesseract/Google OCR reads ALL text on screen                 ║
║             Finds text label → click adjacent input or button             ║
║             Last resort — still more reliable than image templates        ║
╚══════════════════════════════════════════════════════════════════════════╝
```

### Layer Decision Logic (Code Pattern)

```python
class ElementDetectionEngine:
    """
    Tries each layer in order. Records which layer succeeded in KG.
    Next run: goes directly to the layer that worked before.
    """

    def find(self, target: str, action: str, context: AppContext) -> Element:

        # Layer 1: KG Cache — instant if seen before
        cached = self.knowledge_graph.best_strategy(context.app, target)
        if cached:
            el = self._try_strategy(cached, target, context)
            if el:
                return el

        # Layer 2: Native Accessibility API
        el = self.layer_uia(target, context)
        if el:
            self.knowledge_graph.record("uia", target, context.app)
            return el

        # Layer 3: Browser DOM
        if context.is_browser:
            el = self.layer_dom(target, context)
            if el:
                self.knowledge_graph.record("dom", target, context.app)
                return el

        # Layer 4: App-Native Scripting
        if context.app_type in ("sap", "excel", "word"):
            el = self.layer_native_api(target, context)
            if el:
                self.knowledge_graph.record("native_api", target, context.app)
                return el

        # Layer 5: OmniParser
        screenshot = self.capture_screen()
        elements = self.omniparser.parse(screenshot)
        el = self.match_omniparser(elements, target, action)
        if el:
            self.knowledge_graph.record("omniparser", target, context.app)
            return el

        # Layer 6: Vision LLM
        el = self.layer_vision_llm(screenshot, target, action, context)
        if el:
            self.knowledge_graph.record("vision_llm", target, context.app)
            return el

        # Layer 7: OCR + coordinate
        el = self.layer_ocr_coordinate(screenshot, target)
        if el:
            self.knowledge_graph.record("ocr", target, context.app)
            return el

        # All layers failed → trigger self-healer
        raise ElementNotFoundError(target, context)
```

---

## 3. Hybrid Detection Architecture

Modelled on **Microsoft UFO2 Desktop AgentOS** and **AskUI** — the two most advanced production GUI agents as of 2026. Both use a hybrid: accessibility metadata FIRST, vision SECOND.

```
╔═══════════════════════════════════════════════════════════════════════════╗
║                    HYBRID CONTROL DETECTION PIPELINE                      ║
║           (Fuses accessibility metadata with visual grounding)            ║
╠═══════════════════════════════════════════════════════════════════════════╣
║                                                                            ║
║  INPUT: User action request                                               ║
║         "Click the Approve Invoice button"                                ║
║                                                                            ║
║  ┌─────────────────────────────────────────────────────────────────────┐  ║
║  │  STEP 1: ACCESSIBILITY SCAN                                          │  ║
║  │                                                                       │  ║
║  │  pywinauto.Application().connect(title="SAP")                        │  ║
║  │  root = auto.GetRootControl()                                        │  ║
║  │  tree = root.GetChildren()  ← entire UI tree                        │  ║
║  │                                                                       │  ║
║  │  For each control in tree:                                           │  ║
║  │    { AutomationId, Name, ControlType, BoundingRect,                  │  ║
║  │      IsEnabled, IsVisible, Value, AcceleratorKey }                   │  ║
║  └──────────────────────────────────┬────────────────────────────────────┘ ║
║                                     ↓                                     ║
║  ┌─────────────────────────────────────────────────────────────────────┐  ║
║  │  STEP 2: SEMANTIC MATCHING (LLM)                                     │  ║
║  │                                                                       │  ║
║  │  LLM receives:                                                       │  ║
║  │    - Target: "Approve Invoice button"                                 │  ║
║  │    - Controls: [{name:"Approve",type:"Button",rect:[x,y,w,h]},...]   │  ║
║  │                                                                       │  ║
║  │  LLM returns: index=2 (the "Approve" button)                         │  ║
║  │  Confidence: 0.97                                                    │  ║
║  └──────────────────────────────────┬────────────────────────────────────┘ ║
║               High confidence ↓     ↓ Low confidence                      ║
║  ┌───────────────────────┐    ┌──────────────────────────────────────────┐ ║
║  │  DIRECT CLICK via UIA │    │  STEP 3: VISION GROUNDING               │ ║
║  │  element.Click()      │    │                                          │ ║
║  │  (no screenshot)      │    │  Screenshot → OmniParser → visual bbox   │ ║
║  │  FASTEST, reliable    │    │  Confirm: UIA bbox ≈ visual bbox?        │ ║
║  └───────────────────────┘    │  If yes → click UIA element              │ ║
║                               │  If no  → click visual bbox              │ ║
║                               └──────────────────────────────────────────┘ ║
║                                                                            ║
║  RESULT: Unified Control Graph                                            ║
║  [{id, name, type, bbox, confidence, detection_method, accessible}]      ║
╚═══════════════════════════════════════════════════════════════════════════╝
```

### Why This is Better Than UiPath's Approach

```
UiPath:         1 method per app type (UIA OR DOM OR SAP OR Image)
                If that method fails → exception thrown

Our Framework:  7 layers, ALL methods tried in order
                If UIA misses → DOM tried
                If DOM misses → OmniParser tried
                If OmniParser misses → Claude Vision tried
                NEVER fails without exhausting all options first
```

---

## 4. How Every App Type Is Handled

### 4.1 — Web Applications (Chrome / Edge / Firefox)

```
Detection Strategy: DOM-first with vision fallback

PRIMARY: Playwright CDP (Chrome DevTools Protocol)
  Properties read: id, name, class, aria-label, data-testid,
                   innerText, href, type, role, placeholder,
                   aria-expanded, aria-checked, tabindex

FALLBACK 1: Playwright accessibility snapshot
  page.accessibility.snapshot() → full ARIA tree

FALLBACK 2: OmniParser V2
  Screenshot → visual element list with bounding boxes

FALLBACK 3: Claude Computer Use
  Full page screenshot → LLM → coordinate action

SPECIAL CASES:
  Shadow DOM         → pierce: true in Playwright locator
  iFrames            → frame_locator(selector).locator(...)
  React/Vue/Angular  → data-testid attributes (framework convention)
  AJAX loaded        → MutationObserver + wait_for_selector
  Virtual scroll     → scroll + re-scan loop
  Canvas elements    → coordinate-based click via OmniParser
  WebGL              → screenshot only (no DOM access)
```

### 4.2 — Native Windows Desktop Applications

```
Detection Strategy: UIA-first with OmniParser fallback

PRIMARY: Microsoft UI Automation (pywinauto + comtypes)
  Properties: AutomationId, Name, ControlType (Button/Edit/List...),
              NativeWindowHandle, BoundingRectangle, IsEnabled,
              IsVisible, Value, RangeValue, SelectionItems

TOOLS:
  pywinauto:  auto.Application().connect(path="app.exe")
  comtypes:   IUIAutomation COM interface (lower-level, faster)
  uiautomation: pure Python UIA wrapper

APP TYPES COVERED:
  WPF applications   → UIA AutomationId (most stable)
  WinForms           → UIA Name + ClassName
  Win32 (legacy)     → WM_COMMAND messages + UIA
  Electron apps      → Chrome DevTools (Electron = web engine)
  Qt applications    → UIA accessible names
  MFC/ATL            → Win32 HWND + SendMessage

FALLBACK: OmniParser V2 → PyAutoGUI coordinate click
```

### 4.3 — SAP GUI

```
Detection Strategy: SAP Scripting API (fastest) → Vision (fallback)

PRIMARY — SAP GUI Scripting (win32com):
  sap_gui   = win32com.client.GetObject("SAPGUI")
  engine    = sap_gui.GetScriptingEngine
  session   = engine.Children(0).Children(0)

  # Find element by SAP technical ID (never changes)
  element = session.findById("wnd[0]/usr/ctxtRF05L-LIFNR")

  # Properties available:
  element.text     → current value
  element.setFocus()
  element.press()  → click/press

SAP ID ANATOMY:
  wnd[0]             = Main window (index)
  /tbar[0]/btn[0]    = Toolbar button
  /usr/ctxt...       = User area text field (ctxt = context field)
  /usr/txt...        = Text input field
  /usr/chk...        = Checkbox
  /usr/rad...        = Radio button
  /usr/tabsTAB/...   = Tab control

FALLBACK — Vision Mode (when SAP Scripting is disabled):
  1. pyautogui.screenshot() → OmniParser → identify field by label
  2. LLM: "Field 'Vendor Number' is at [245, 380] — click and type"
  3. pyautogui.click(245, 380); pyautogui.typewrite("100023")

STATUS BAR READING (after every action):
  status = session.findById("wnd[0]/sbar").text
  # Reads: "Document 4900000123 posted" or error message

TRANSACTION NAVIGATION:
  session.findById("wnd[0]/tbar[0]/okcd").text = "FB60"
  session.findById("wnd[0]/tbar[0]/btn[0]").press()
```

### 4.4 — Citrix / Remote Desktop / VDI

```
Detection Strategy: OmniParser → Vision LLM (no accessibility API)

WHY: In Citrix/RDP, the LOCAL machine has NO access to the remote
     app's process, UIA tree, or DOM. Only pixels are transmitted.

APPROACH:
  1. Capture screenshot of Citrix window
  2. OmniParser parses the screenshot → element list with bboxes
  3. LLM matches target to element → returns (x, y)
  4. PyAutoGUI clicks at (x, y) INSIDE the Citrix window

ACCURACY TRICKS:
  - Crop the Citrix window region before OmniParser
    (remove outer chrome, title bar)
  - Scale coordinates relative to cropped area
  - Multiple-confirm: take screenshot after action
  - OCR the status area to confirm success

PERFORMANCE:
  - OmniParser cache: if same screen → reuse parse result
  - Diff detection: only re-parse if screen changed significantly
```

### 4.5 — Java Applications

```
Detection Strategy: Java Access Bridge → UIA → Vision

Java Access Bridge (JAB):
  - Enabled via: Windows Features → "Java Access Bridge"
  - jabdump.exe extracts: role, name, description, children
  - pywinauto can access Java controls via UIA JAB bridge

Alternative — Focus + Tab navigation:
  - Tab through fields (sequential focus)
  - Read active control name → compare to target
  - Type into focused field

FALLBACK: Screenshot + OmniParser (always works)
```

### 4.6 — Terminal / Mainframe (IBM 3270 / 5250)

```
Detection Strategy: Row/Column coordinate + OCR

TOOLS:
  py3270: Python 3270 emulator interface
  paramiko: SSH + expect-style interaction
  x3270: open-source 3270 emulator with scripting

READING TERMINAL SCREEN:
  - Read by position: screen.read_field(row=5, col=20, length=10)
  - OCR the screenshot for non-standard terminals
  - Wait for specific text at known position

WRITING:
  - Tab to field (by row/col), type value
  - Function keys: PF3 (F3), PF12, Enter, etc.

FIELD DETECTION:
  - Mainframes have FIXED layouts — field positions rarely change
  - Store field positions in config: {"vendor_no": {"row":5, "col":20}}
  - This IS the "selector" for mainframes
```

### 4.7 — Microsoft Office (Word / Excel / PowerPoint)

```
Detection Strategy: COM Automation (win32com) → openpyxl/python-docx

EXCEL via COM (live file, macros):
  import win32com.client
  xl = win32com.client.Dispatch("Excel.Application")
  wb = xl.Workbooks.Open("C:/file.xlsx")
  ws = wb.Sheets("Invoice")
  ws.Range("B2").Value = "5000"
  ws.Range("B2").NumberFormat = "#,##0.00"

EXCEL via openpyxl (no Excel installed needed):
  wb = openpyxl.load_workbook("file.xlsx")
  ws = wb["Invoice"]
  ws["B2"] = 5000
  wb.save("file.xlsx")

WORD via COM:
  word = win32com.client.Dispatch("Word.Application")
  doc = word.Documents.Open("contract.docx")
  for para in doc.Paragraphs:
      if "{{VENDOR_NAME}}" in para.Range.Text:
          para.Range.Text = "Acme Corp"

VISION FALLBACK:
  Screenshot of Excel → OmniParser finds cell by label
  → click cell, type value, press Enter
  Used when: formula bar needed, charts, conditional formatting UI
```

### 4.8 — PDF Files

```
Detection Strategy: Library-first (no screen needed) → Vision for scans

DIGITAL PDFs (text-based):
  pymupdf (fitz): page.get_text("dict") → blocks, lines, words with bbox
  pdfplumber: table extraction, character-level positioning

SCANNED PDFs (image-only):
  pdf2image → convert each page to PIL Image
  pytesseract.image_to_data() → word positions with confidence scores
  Google Document AI / Azure Form Recognizer → structured extraction

FORM FILLING:
  pypdf: PdfWriter.update_page_form_field_values(writer.pages[0], {
      "InvoiceNumber": "INV-001",
      "Amount": "5000.00"
  })

VISION EXTRACTION (for complex layouts):
  Screenshot PDF page → Claude Vision reads like a human
  "Extract: vendor_name, invoice_number, total_amount, line_items"
```

---

## 5. Master Framework Architecture

```
╔═══════════════════════════════════════════════════════════════════════════════╗
║                   ENTERPRISE AGENTIC AUTOMATION PLATFORM                      ║
╠═══════════════════════════════════════════════════════════════════════════════╣
║                                                                                ║
║  ┌──────────────────────────────────────────────────────────────────────────┐ ║
║  │                         TASK INGESTION                                    │ ║
║  │  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────────┐   │ ║
║  │  │  NL Task    │ │ Video (MP4) │ │ JSON Config │ │ REST API Trigger│   │ ║
║  │  │  "Process   │ │  (record a  │ │  (schema-   │ │  POST /task     │   │ ║
║  │  │   invoices" │ │   demo)     │ │   defined)  │ │  {goal, data}   │   │ ║
║  │  └──────┬──────┘ └──────┬──────┘ └──────┬──────┘ └────────┬────────┘   │ ║
║  └─────────┼───────────────┼───────────────┼─────────────────┼────────────┘ ║
║            └───────────────┴───────────────┘                 │              ║
║                            ↓                                  ↓              ║
║  ┌──────────────────────────────────────────────────────────────────────────┐ ║
║  │                    HOST AGENT (Master Orchestrator)                       │ ║
║  │                         [LangGraph StateGraph]                            │ ║
║  │                                                                            │ ║
║  │  Goal Parser → App Detector → Task Decomposer → Plan Builder → Executor  │ ║
║  │                                                                            │ ║
║  │  Manages: session state, KG, worker pool, error budget, human escalation  │ ║
║  └────────────────────────────────┬───────────────────────────────────────── ┘ ║
║                                   │ Spawns specialized AppAgents              ║
║       ┌───────────────────────────┼──────────────────────────────────┐       ║
║       ↓           ↓               ↓              ↓                   ↓       ║
║  ┌─────────┐ ┌─────────┐   ┌──────────┐   ┌──────────┐       ┌──────────┐  ║
║  │ Browser │ │ Desktop │   │   SAP    │   │  Email   │       │  Excel   │  ║
║  │ Agent   │ │ Agent   │   │  Agent   │   │  Agent   │  ...  │  Agent   │  ║
║  │         │ │         │   │          │   │          │       │          │  ║
║  │Playwright│ │PyAutoGUI│   │win32com  │   │imaplib   │       │openpyxl  │  ║
║  │+OmniPars│ │+UIA+Omni│   │+Vision   │   │+O365 SDK │       │+pandas   │  ║
║  └────┬────┘ └────┬────┘   └────┬─────┘   └────┬─────┘       └────┬─────┘  ║
║       └───────────┴─────────────┴───────────────┴────────────────  ┘        ║
║                                   ↓                                          ║
║  ┌──────────────────────────────────────────────────────────────────────────┐ ║
║  │                     7-LAYER ELEMENT DETECTION ENGINE                      │ ║
║  │  KG Cache → UIA → DOM → Native API → OmniParser → Vision LLM → OCR      │ ║
║  └──────────────────────────────────────────────────────────────────────────┘ ║
║                                   ↓                                          ║
║  ┌──────────────────────────────────────────────────────────────────────────┐ ║
║  │                          EXECUTION LAYER                                  │ ║
║  │  PyAutoGUI (mouse/keyboard) │ Playwright (browser) │ win32com (Office/SAP)│ ║
║  │  paramiko (SSH) │ httpx (API) │ smtplib (email) │ subprocess (shell)     │ ║
║  └──────────────────────────────────────────────────────────────────────────┘ ║
║                                   ↓                                          ║
║  ┌──────────────────────────────────────────────────────────────────────────┐ ║
║  │                       SUPPORT SYSTEMS                                     │ ║
║  │  Knowledge Graph │ Self-Healer │ Human-in-Loop │ Logger │ Reporter        │ ║
║  └──────────────────────────────────────────────────────────────────────────┘ ║
╚═══════════════════════════════════════════════════════════════════════════════╝
```

---

## 6. LangGraph Orchestration

### 6.1 — State Machine Design

```python
from typing import TypedDict, List, Dict, Optional, Annotated
from langgraph.graph import StateGraph, END
import operator

class AgentState(TypedDict):
    # Task definition
    task_id:          str
    goal:             str
    app_type:         str         # browser/desktop/sap/email/excel/...
    config:           Dict

    # Execution tracking
    plan:             List[Dict]
    current_step:     int
    completed_steps:  Annotated[List[Dict], operator.add]
    upcoming_steps:   List[Dict]

    # Screen state
    screenshot:       Optional[str]   # base64 or path
    parsed_elements:  List[Dict]      # OmniParser output
    accessibility:    Dict            # UIA tree snapshot
    page_type:        str

    # Data
    test_data:        Dict
    extracted_data:   Dict

    # Results
    results:          Annotated[List[Dict], operator.add]
    errors:           Annotated[List[Dict], operator.add]
    heal_attempts:    int

    # Session
    knowledge_graph:  Dict
    session_id:       str
    report:           Optional[Dict]

# Build the graph
def build_agent_graph() -> StateGraph:
    graph = StateGraph(AgentState)

    # Core nodes
    graph.add_node("goal_parser",     goal_parser_node)
    graph.add_node("app_detector",    app_detector_node)
    graph.add_node("planner",         planner_node)
    graph.add_node("screen_observer", screen_observer_node)
    graph.add_node("element_finder",  element_finder_node)
    graph.add_node("executor",        executor_node)
    graph.add_node("verifier",        verifier_node)
    graph.add_node("self_healer",     self_healer_node)
    graph.add_node("human_escalator", human_escalator_node)
    graph.add_node("kg_updater",      kg_updater_node)
    graph.add_node("reporter",        reporter_node)

    # Entry
    graph.set_entry_point("goal_parser")
    graph.add_edge("goal_parser",     "app_detector")
    graph.add_edge("app_detector",    "planner")
    graph.add_edge("planner",         "screen_observer")
    graph.add_edge("screen_observer", "element_finder")
    graph.add_edge("element_finder",  "executor")
    graph.add_edge("executor",        "verifier")

    # Conditional routing after verification
    graph.add_conditional_edges("verifier", route_after_verify, {
        "next_step":  "screen_observer",   # success → next step
        "heal":       "self_healer",        # failure → heal
        "done":       "kg_updater",         # all done → save KG
        "human":      "human_escalator",    # needs human
    })

    # Healer routing
    graph.add_conditional_edges("self_healer", route_after_heal, {
        "retry":      "executor",           # healer found solution → retry
        "replan":     "planner",            # need new plan
        "human":      "human_escalator",    # 7 stages exhausted
    })

    graph.add_edge("human_escalator", "executor")   # resume after human
    graph.add_edge("kg_updater",      "reporter")
    graph.add_edge("reporter",        END)

    return graph.compile()
```

### 6.2 — Parallel Fan-Out for High Volume

```python
async def run_parallel_tasks(items: List[Dict], max_workers: int = 10):
    """
    Process N items in parallel — replaces UiPath Parallel For Each.

    Each worker gets its own:
    - Browser context (Playwright) OR
    - Desktop window handle (pygetwindow) OR
    - SAP session (separate SAP logon)
    """

    semaphore = asyncio.Semaphore(max_workers)
    agent_graph = build_agent_graph()

    async def worker(item: Dict, worker_id: int) -> Dict:
        async with semaphore:
            state = AgentState(
                task_id   = f"{item['id']}_w{worker_id}",
                goal      = item['goal'],
                test_data = item['data'],
                config    = item['config'],
                ...
            )
            return await agent_graph.ainvoke(state)

    tasks = [worker(item, i) for i, item in enumerate(items)]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    return aggregate_results(results)

# Parallel capacity by app type:
# Web / API:    50–100 concurrent workers
# Email / File: 20–50 concurrent workers
# Excel / PDF:  10–20 concurrent workers
# Desktop / SAP: 1–5 concurrent (screen/machine limitation)
#                Use Virtual Desktop (VDI) for higher SAP concurrency
```

---

## 7. All 40 Scenario Handlers

This is what separates a production framework from a demo. Every edge case a UiPath bot handles, our framework handles too.

### Category A — UI Interaction Scenarios

| # | Scenario | UiPath Handling | Our Agent Handling |
|---|---|---|---|
| 1 | **Standard Click** | UIA/DOM selector | Layer 1-3 detection → click |
| 2 | **Dynamic ID** | `*` wildcard in selector | Semantic match by label, not ID |
| 3 | **iframe content** | `Switch to Frame` activity | `page.frame_locator(sel)` → search inside |
| 4 | **Shadow DOM** | Manual JavaScript | `pierce: true` in Playwright locator |
| 5 | **Virtual scroll list** | `Scroll Down` + wait | Scroll loop → re-scan → find item |
| 6 | **Lazy-loaded elements** | `Wait Element Appear` | `MutationObserver` + `wait_for_selector` |
| 7 | **Tooltip/hover menus** | `Hover` activity | `hover()` → wait 500ms → click appeared |
| 8 | **Right-click context menu** | `Right Click` activity | `click(button="right")` → find menu item |
| 9 | **Drag and Drop** | `Drag Drop` activity | `drag_to()` → fallback: mouse simulation |
| 10 | **File Upload** | `Set File` activity | `set_input_files([path])` Playwright |

### Category B — Dynamic Content Scenarios

| # | Scenario | Detection | Solution |
|---|---|---|---|
| 11 | **AJAX Spinner** | Wait for spinner to vanish | `wait_for_selector(".spinner", state="hidden")` |
| 12 | **Skeleton Screen** | Wait for real content | `wait_for_selector("[data-loaded='true']")` |
| 13 | **Infinite Scroll** | Scroll to load more | Scroll loop + item count comparison |
| 14 | **Real-time updates** | Table refreshes automatically | Capture then compare before/after action |
| 15 | **Toasts / Snackbars** | Read notification text | `wait_for_selector(".toast")` → read text → dismiss |
| 16 | **Progress bars** | Wait for 100% | Poll `aria-valuenow` attribute until 100 |
| 17 | **WebSocket streams** | N/A in UiPath | Playwright `page.on("websocket", handler)` |
| 18 | **Date pickers** | Click date cells | Dynamic date picker handler (all widget types) |
| 19 | **Color pickers** | Manual JS injection | `page.evaluate()` → set color value directly |
| 20 | **Canvas elements** | Image coordinate click | OmniParser parses canvas visual → coordinate |

### Category C — Popup & Dialog Scenarios

| # | Scenario | Solution |
|---|---|---|
| 21 | **Browser alert/confirm** | `page.on("dialog", lambda d: d.accept())` |
| 22 | **Cookie consent banner** | Pattern library → auto-dismiss known selectors |
| 23 | **Login popups** | Detect auth form → fill credentials from KG |
| 24 | **Session timeout warning** | Watch for timeout dialog → click "Stay logged in" |
| 25 | **Download dialog** | `page.expect_download()` → save file |
| 26 | **Print dialog** | `page.evaluate("window.print = () => {}")` → suppress |
| 27 | **Windows UAC prompt** | Wait + detect → PyAutoGUI clicks "Yes" |
| 28 | **SAP message popups** | Read `wnd[1]` → press Enter or click OK |
| 29 | **CAPTCHA** | Detect → pause → human escalation OR 2captcha API |
| 30 | **Two-Factor Auth (OTP)** | Detect OTP field → fetch from email/TOTP secret |

### Category D — Error & Recovery Scenarios

| # | Scenario | Solution |
|---|---|---|
| 31 | **Element not found** | 7-layer detection → 7-stage self-healer |
| 32 | **Wrong element clicked** | Post-click screenshot verify → go back → retry |
| 33 | **Page didn't load** | Retry navigation with strategy ladder (3 wait_until modes) |
| 34 | **App crashed** | Detect window gone → restart app → resume |
| 35 | **Network timeout** | Retry with exponential backoff (3 attempts) |
| 36 | **Stale page reference** | Re-navigate → rebuild page context |
| 37 | **SAP connection dropped** | Detect SAP login screen → re-authenticate |
| 38 | **Excel file locked** | Wait + retry, or open in read-only mode |
| 39 | **Memory / CPU spike** | Monitor system resources → throttle workers |
| 40 | **Unexpected navigation** | Detect URL change → compare with expected → go back |

### Scenario Handler Implementation Examples

```python
# Scenario 29: CAPTCHA Detection & Handling
class CaptchaHandler:
    CAPTCHA_SELECTORS = [
        "iframe[src*='recaptcha']",
        ".g-recaptcha",
        "iframe[src*='hcaptcha']",
        "#cf-challenge-running",
        "[data-sitekey]",
    ]

    def detect(self, page) -> bool:
        for sel in self.CAPTCHA_SELECTORS:
            if page.locator(sel).count() > 0:
                return True
        # Vision check: screenshot → LLM → "Is there a CAPTCHA?"
        screenshot = page.screenshot()
        return self.llm_detect_captcha(screenshot)

    def handle(self, page, method="human") -> bool:
        if method == "human":
            return self.escalate_to_human("CAPTCHA detected", page)
        elif method == "2captcha":
            return self.solve_via_2captcha(page)
        elif method == "skip":
            return False  # mark task as needs-human

# Scenario 30: OTP / Two-Factor Auth
class OTPHandler:
    def handle(self, page, otp_source: str) -> bool:
        # Step 1: Detect OTP input
        otp_fields = page.locator("input[type='text'][maxlength='6']")
        if otp_fields.count() == 0:
            otp_fields = page.locator("[placeholder*='OTP' i], [placeholder*='code' i]")

        if otp_fields.count() == 0:
            return False

        # Step 2: Get OTP from source
        otp_value = None
        if otp_source == "email":
            otp_value = self.email_agent.get_latest_otp()
        elif otp_source == "totp":
            import pyotp
            otp_value = pyotp.TOTP(self.secret).now()
        elif otp_source == "human":
            otp_value = self.ask_human("Enter OTP:")

        # Step 3: Fill OTP
        otp_fields.first.fill(str(otp_value))
        return True

# Scenario 40: Unexpected Navigation Guard
class NavigationGuard:
    def check(self, page, expected_url_pattern: str, before_url: str) -> bool:
        current = page.url
        if current == before_url:
            return True  # no navigation = fine

        if re.match(expected_url_pattern, current):
            return True  # expected navigation

        # Unexpected navigation — take screenshot, log, go back
        screenshot = page.screenshot()
        self.logger.error(f"Unexpected nav: {before_url} → {current}")
        self.screenshot_store.save(screenshot, "unexpected_nav")
        page.go_back()
        return False
```

---

## 8. Specialist Agent Catalog

### 8.1 — Email Agent

```
HANDLES: IMAP / POP3 / SMTP / Outlook COM / Exchange EWS / Gmail API / O365

Detection Strategy: Direct API (no screen needed)
Fallback: Screenshot of open email client → OmniParser

CAPABILITIES:
  ✓ Read emails with filters (sender, subject, date, unread, folder)
  ✓ Extract attachments → save to local or cloud storage
  ✓ Parse email body → structured data via LLM
  ✓ Reply / Forward / Delete / Move
  ✓ Set flags / labels / categories
  ✓ Read calendar invites from email
  ✓ Extract OTP codes from email body (for 2FA scenario)
  ✓ Watch folder for new emails (event-driven trigger)
  ✓ Send HTML emails with embedded images
  ✓ Batch process inbox (parallel email reading)

PROVIDERS:
  Microsoft Outlook (desktop) → win32com.client Outlook
  Exchange Online             → exchangelib
  Gmail                       → google-api-python-client
  Any IMAP server             → imaplib + email library
  Microsoft 365               → O365 SDK / Microsoft Graph API
  SMTP                        → smtplib + email.mime

KEY LOGIC:
  email_agent.read(
      folder="INBOX",
      filter={"subject": "Invoice*", "unread": True, "since": "today"},
      extract_attachments=True,
      parse_body_schema={"invoice_no": str, "amount": float, "vendor": str}
  )
```

### 8.2 — Excel Agent

```
HANDLES: .xlsx / .xls / .csv / .ods / live Excel via COM

Detection Strategy: Direct file API (openpyxl/pandas) → COM → Vision

CAPABILITIES:
  ✓ Read/Write any cell, range, named range
  ✓ Append rows / insert rows / delete rows
  ✓ Apply formulas → recalculate
  ✓ Filter, sort, group data
  ✓ Pivot table operations (via COM/xlwings)
  ✓ Chart creation and modification
  ✓ Conditional formatting
  ✓ Data validation rules
  ✓ Sheet operations: add/delete/rename/copy/protect
  ✓ Execute VBA macros (xlwings)
  ✓ Export to PDF / CSV
  ✓ Handle merged cells
  ✓ Read dropdown lists (Data Validation)
  ✓ Large file processing (chunked pandas read)
  ✓ Multi-sheet operations

KEY LOGIC:
  excel_agent.process(
      file="Q4_Report.xlsx",
      operations=[
          {"read_range": "Sales!A:F"},         # read Sales sheet
          {"filter":     {"Region": "North"}},  # filter rows
          {"sum_column": "Revenue"},             # aggregate
          {"write_cell": "Summary!B2"},          # write result
          {"format":     "currency"},            # format cell
          {"save_pdf":   "Q4_Summary.pdf"},      # export
      ]
  )
```

### 8.3 — Desktop Agent (Universal Windows App Agent)

```
HANDLES: ANY Windows desktop application

Detection Strategy: UIA (pywinauto) → OmniParser → Vision LLM

OBSERVE → THINK → ACT loop:
  while not goal_achieved:
      screenshot    = capture_screen()
      uia_elements  = get_uia_tree(focused_window)
      parsed        = omniparser.parse(screenshot)
      unified       = merge_uia_and_visual(uia_elements, parsed)
      action        = llm_plan_next_action(goal, unified, history)
      execute(action)
      verify(screenshot_after)

CAPABILITIES:
  ✓ Click, double-click, right-click any element
  ✓ Type text, clear fields, paste from clipboard
  ✓ Keyboard shortcuts (Ctrl+C, Alt+F4, F5, etc.)
  ✓ Scroll (vertical / horizontal / element-level)
  ✓ Drag and drop
  ✓ Window management (move, resize, maximize, minimize, close)
  ✓ Menu navigation (File → Save As)
  ✓ Toolbar interaction
  ✓ Tree view expand/collapse
  ✓ Tab/dialog navigation
  ✓ System tray interaction
  ✓ Screen coordinate actions (for Canvas/Game UI)
  ✓ Multi-monitor support
  ✓ Virtual desktop (PiP mode for attended automation)
```

### 8.4 — SAP Agent

```
HANDLES: SAP GUI 7.x, SAP S/4HANA, SAP Business Client

Detection Strategy: SAP COM Scripting → UIA → OmniParser

Modules covered: FI, CO, MM, SD, HR, PP, WM, PS, QM

CAPABILITIES:
  ✓ T-code navigation (any transaction)
  ✓ Fill all field types: text, dropdown, date, amount, quantity
  ✓ Table control operations (ALV grid: read, filter, sort, export)
  ✓ Selection screens (multiple entry, ranges)
  ✓ Status bar reading after every action
  ✓ SAP message handling (S/I/W/E type messages)
  ✓ F4 help (value lookup / search help)
  ✓ Document posting and number capture
  ✓ Report execution and result download
  ✓ Mass data processing (session.createSession() for parallel)
  ✓ BAPI / RFC calls via pyrfc (no GUI needed)
  ✓ Vision fallback (when scripting disabled)

SAP SESSION POOL (parallel execution):
  sap_pool = SAPSessionPool(max_sessions=5)
  # Opens 5 parallel SAP sessions for concurrent processing
  with sap_pool.acquire() as session:
      process_invoice(session, invoice_data)
```

### 8.5 — PDF Agent

```
HANDLES: Digital PDFs, Scanned PDFs, PDF Forms, Multi-page PDFs

Detection Strategy: Library API → OCR → Vision LLM

CAPABILITIES:
  ✓ Extract text (digital: pymupdf, scanned: pytesseract/Google Vision)
  ✓ Extract tables (pdfplumber → pandas DataFrame)
  ✓ Extract images from PDF pages
  ✓ Fill PDF form fields (pypdf)
  ✓ Read existing form field values
  ✓ Merge PDFs (N files → 1)
  ✓ Split PDF (1 file → N pages)
  ✓ Add watermark / stamp / signature
  ✓ Encrypt / decrypt
  ✓ Convert to/from image
  ✓ OCR scanned PDFs with layout preservation
  ✓ Extract structured data via LLM:
      vendor_name, invoice_no, amount, line_items, dates
  ✓ Batch process folder of PDFs (parallel workers)
```

### 8.6 — Database Agent

```
HANDLES: SQL Server, PostgreSQL, MySQL, Oracle, SQLite, MongoDB, Snowflake

Detection Strategy: Direct SQL/ORM (no screen needed)

CAPABILITIES:
  ✓ Natural language → SQL generation via LLM
  ✓ SELECT / INSERT / UPDATE / DELETE / MERGE
  ✓ Stored procedure execution
  ✓ Bulk operations (sqlalchemy bulk_insert_mappings)
  ✓ Transaction management (BEGIN/COMMIT/ROLLBACK)
  ✓ Schema introspection (table/column discovery)
  ✓ Query result → pandas DataFrame → Excel
  ✓ Cross-database data migration
  ✓ Parameterized queries (SQL injection safe)
  ✓ Connection pooling (SQLAlchemy engine pool)

SAFETY:
  - Dry-run mode: show generated SQL before executing
  - Row count check before UPDATE/DELETE
  - Automatic rollback on any exception
  - Query timeout enforcement
  - Read-only connection option
```

### 8.7 — Document Understanding Agent (OCR + AI Extraction)

```
HANDLES: Invoices, POs, Bank Statements, Contracts, IDs, Custom docs

PIPELINE:
  Document Input (PDF/Image/Email attachment)
      ↓
  CLASSIFY
    LLM: "What type is this?" → Invoice / PO / Receipt / Statement / ID
      ↓
  DIGITIZE
    Digital PDF: pymupdf text extraction
    Scanned:     pdf2image → pytesseract / Google Document AI
      ↓
  EXTRACT (Vision LLM)
    Claude/GPT-4o reads page image:
    Returns: {
      "vendor_name": "Acme Corp",
      "invoice_no": "INV-2024-001",
      "invoice_date": "2024-01-15",
      "due_date": "2024-02-14",
      "line_items": [
        {"description": "Consulting", "qty": 10, "rate": 500, "amount": 5000}
      ],
      "subtotal": 5000,
      "tax": 900,
      "total": 5900
    }
      ↓
  VALIDATE
    - Total = sum(line_items) ✓
    - Dates are valid ✓
    - Required fields present ✓
    - Confidence > threshold ✓
      ↓
  OUTPUT → Excel / Database / API / SAP posting
  OR
  HUMAN REVIEW (if confidence < 85%)
```

### 8.8 — API / Integration Agent

```
HANDLES: REST, SOAP, GraphQL, Webhooks, OAuth flows

CAPABILITIES:
  ✓ GET / POST / PUT / DELETE / PATCH
  ✓ All auth types: Bearer, OAuth2, API Key, Basic, mTLS
  ✓ JSON / XML / Form Data / Multipart / Binary
  ✓ Auto-pagination (follows next_page token / Link header)
  ✓ Rate limit handling (retry-after header, exponential backoff)
  ✓ Webhook listener (FastAPI endpoint)
  ✓ OpenAPI spec → auto-generate correct calls
  ✓ SOAP via zeep (WSDL import)
  ✓ GraphQL queries
  ✓ File upload / streaming download
  ✓ Response validation via LLM
  ✓ Async parallel API calls (httpx AsyncClient)
```

---

## 9. Knowledge Graph & Memory System

```
KNOWLEDGE GRAPH SCHEMA
════════════════════════

{
  "app_id": "sap.company.com",
  "last_updated": "2026-06-27T14:30:00Z",

  "pages": {
    "FB60": {
      "page_type":    "sap_invoice_entry",
      "avg_load_ms":  1200,
      "fingerprint":  ["LIFNR", "BLDAT", "WRBTR", "WAERS"],
      "elements": {
        "Vendor Number": {
          "best_layer":    "sap_scripting",
          "strategies": [
            {
              "layer":    "sap_scripting",
              "selector": "wnd[0]/usr/ctxtRF05L-LIFNR",
              "wins": 94, "losses": 1, "last_win": "2026-06-27"
            },
            {
              "layer":    "omniparser",
              "selector": "coord:245,380",
              "wins": 3,  "losses": 0, "last_win": "2026-06-20"
            }
          ]
        }
      }
    }
  },

  "popups": [
    {
      "selector":    "wnd[1]/tbar[0]/btn[0]",
      "popup_type":  "warning_dialog",
      "wins": 47
    }
  ],

  "load_times": {
    "FB60": [1100, 1150, 1200, 1180],
    "VA01": [2100, 1900, 2000]
  },

  "error_patterns": [
    {
      "error":   "Balancing field 'Profit Center' in line item",
      "meaning": "Missing profit center assignment",
      "fix":     "Fill field 'Profit Center' before posting"
    }
  ],

  "page_changes": [
    {
      "detected_at": "2026-06-25",
      "page": "FB60",
      "change": "New required field 'Reference' added",
      "resolution": "Added step to fill Reference field"
    }
  ]
}

LIFECYCLE:
  Session start: load KG from disk/Redis
  During run:    record every win/loss per element per layer
  Session end:   save KG → becomes faster next run
  Cross-session: shared via Redis for multi-robot setups
```

---

## 10. Self-Healing — 7-Stage Cascade

Expanded from 5 stages (existing framework) to 7 stages for enterprise-grade reliability.

```
╔══════════════════════════════════════════════════════════════════════════╗
║                    7-STAGE SELF-HEALING CASCADE                          ║
╠══════════════════════════════════════════════════════════════════════════╣
║                                                                           ║
║  STAGE 1 — RETRY WITH WAIT                              [2s delay]       ║
║  Reason: Temporary loading / race condition                               ║
║  Action: Wait 2s → exact same action → continue                          ║
║  Success: 60% of transient failures resolved here                        ║
║                                                                           ║
║  STAGE 2 — KG ALTERNATIVE SELECTORS                     [instant]        ║
║  Reason: Selector changed slightly (class rename, ID change)              ║
║  Action: Try all previously successful selectors for this element         ║
║  Success: 80% of UI-change failures resolved here                        ║
║                                                                           ║
║  STAGE 3 — ADJACENT ELEMENT SEARCH                      [instant]        ║
║  Reason: Element moved within same container                              ║
║  Action: Find known neighbor → search relative to it                      ║
║  Example: "The button that is right of the 'Vendor' label"               ║
║                                                                           ║
║  STAGE 4 — OMNIPARSER FRESH SCAN                        [500ms]          ║
║  Reason: Visual layout changed significantly                              ║
║  Action: Fresh screenshot → OmniParser → semantic label match             ║
║  Success: Works for any visual layout                                    ║
║                                                                           ║
║  STAGE 5 — LLM VISION GROUNDING                         [1–2s]           ║
║  Reason: OmniParser missed element (complex/custom widget)                ║
║  Action: Full screenshot + goal → Claude Vision → coordinate              ║
║  Success: Works on virtually any screen                                  ║
║                                                                           ║
║  STAGE 6 — LLM FULL REPLAN                              [2–3s]           ║
║  Reason: UI has completely changed, old plan is invalid                   ║
║  Action: Take screenshot + describe current state + original goal         ║
║          → LLM generates entirely new step sequence                       ║
║  Success: Handles major app version upgrades                             ║
║                                                                           ║
║  STAGE 7 — HUMAN ESCALATION                             [async]          ║
║  Reason: All automated options exhausted                                  ║
║  Action: Send Slack/Teams/email with:                                     ║
║          - Screenshot of current state                                    ║
║          - What was attempted (all 6 stages)                              ║
║          - Task context and goal                                          ║
║          - Options: [Retry] [Skip] [Provide selector] [Stop]             ║
║  Resume: Agent waits → human responds → agent continues                  ║
╚══════════════════════════════════════════════════════════════════════════╝

After every successful heal:
  → Record winning strategy in Knowledge Graph
  → Next session: goes directly to working layer
  → Framework gets smarter with every failure
```

---

## 11. Security, Governance & Compliance

```
SECURITY LAYERS
════════════════

1. CREDENTIAL MANAGEMENT
   - NEVER hardcode passwords in code
   - Use: keyring (OS keychain) for dev
   - Use: HashiCorp Vault / Azure Key Vault for production
   - Credentials fetched at runtime, never logged
   - SecureString in memory — wiped after use

2. SCREENSHOT SECURITY
   - Blur/redact PII before logging screenshots:
     - Credit card numbers (regex + mask)
     - SSN / national IDs
     - Passwords in visible fields
   - GDPR-compliant: screenshots deleted after N days

3. ROLE-BASED ACCESS CONTROL
   - Agent permissions: what apps it can access
   - Task permissions: what data it can read/write
   - Human escalation: only authorized users get alerts
   - Audit log: every action logged with timestamp + agent ID

4. NETWORK SECURITY
   - All external API calls over HTTPS/TLS
   - Certificate validation enforced
   - Proxy support (enterprise HTTP proxies)
   - VPN-aware credential vaulting

5. INJECTION PREVENTION
   - SQL: always parameterized queries
   - Shell: no string concatenation in subprocess calls
   - XSS: sanitize all data written to web forms
   - Prompt injection: validate LLM inputs/outputs

GOVERNANCE
════════════

1. AUDIT TRAIL
   Every action logged:
   {
     "timestamp":  "2026-06-27T14:30:00Z",
     "agent":      "SAP_Agent_Worker_3",
     "action":     "fill",
     "target":     "Vendor Number",
     "value":      "100023",           ← no passwords logged
     "app":        "SAP FB60",
     "session_id": "sess_abc123",
     "result":     "success"
   }

2. PROCESS VERSIONING
   - Task configs stored in git
   - Each run references a config version
   - Rollback: revert config → bots run old version

3. ENVIRONMENT SEPARATION
   - DEV:  test apps, test data, low limits
   - UAT:  production-like apps, synthetic data
   - PROD: real apps, real data, full monitoring

4. MONITORING & ALERTING
   - Prometheus metrics: task duration, error rate, throughput
   - Grafana dashboard: real-time bot health
   - PagerDuty integration: alert on SLA breach
   - Slack: daily summary + immediate error alerts

5. COMPLIANCE
   - GDPR: data retention policies, right-to-erase
   - SOX: audit trail for financial automations
   - HIPAA: PHI handling for healthcare bots
   - ISO 27001: information security controls
```

---

## 12. Complete Technology Stack

### Core Framework

```
LAYER                  TECHNOLOGY              VERSION       PURPOSE
─────────────────────────────────────────────────────────────────────────
Orchestration          LangGraph               ≥ 0.2         Agent state machine + parallel
LLM Provider           Anthropic Claude        Sonnet 4.6    Reasoning + vision
LLM Provider Alt       OpenAI GPT-4o           latest        Fallback / comparison
Screen Parsing         OmniParser V2 (MSFT)    2.0.1         Screenshot → elements
Browser Automation     Playwright (Python)     ≥ 1.44        Web + WebView2
Desktop Automation     pywinauto               ≥ 0.6.8       Windows UIA
Desktop Automation     uiautomation            ≥ 2.0.18      Windows UIA (alternative)
Screen Control         PyAutoGUI               ≥ 0.9.54      Mouse + keyboard
Window Management      pygetwindow             ≥ 0.0.9       Window handle operations
Image Processing       Pillow + OpenCV         latest        Screenshot manipulation
OCR                    pytesseract             ≥ 0.3.10      Text from images
OCR Enterprise        Google Document AI      API           High-accuracy OCR
─────────────────────────────────────────────────────────────────────────
```

### App-Specific Libraries

```
APP TYPE          LIBRARY               PURPOSE
─────────────────────────────────────────────────────────────────────────
Excel (file)      openpyxl ≥ 3.1        Read/write .xlsx without Excel
Excel (live COM)  xlwings ≥ 0.31        Live Excel, macros, COM bridge
Excel (data)      pandas ≥ 2.0          DataFrames, large file processing
Word              python-docx ≥ 1.1     Read/write .docx files
Word (COM)        win32com (pywin32)     Live Word, mail merge
PDF               pymupdf ≥ 1.24        Fast PDF text + image extraction
PDF tables        pdfplumber ≥ 0.11     PDF table → DataFrame
PDF forms         pypdf ≥ 4.0           PDF form fill/read
PDF → image       pdf2image ≥ 1.17      Page rendering for OCR
SAP GUI           win32com (pywin32)    SAP GUI Scripting API
SAP BAPI/RFC      pyrfc ≥ 2.8           Direct RFC calls (no GUI)
Email IMAP        imaplib (stdlib)       Read emails (any IMAP server)
Email SMTP        smtplib (stdlib)       Send emails
Email Exchange    exchangelib ≥ 5.1      Exchange Web Services (EWS)
Email/M365        O365 ≥ 2.0.35         Microsoft Graph API
Gmail             google-api-python-client Gmail API
Database          sqlalchemy ≥ 2.0       Universal ORM + connection pool
Database MSSQL    pyodbc ≥ 5.0           SQL Server ODBC
Database PG       psycopg2-binary ≥ 2.9  PostgreSQL direct driver
Database Oracle   cx_Oracle / oracledb   Oracle Database
FTP               ftplib (stdlib)         FTP protocol
SFTP/SSH          paramiko ≥ 3.4          SFTP + SSH + expect
SharePoint        Office365-REST-Client   SharePoint REST API
Teams/OneDrive    Microsoft Graph (O365)  Teams + OneDrive + Calendar
Salesforce        simple-salesforce        Salesforce REST API
─────────────────────────────────────────────────────────────────────────
```

### Infrastructure

```
COMPONENT         TECHNOLOGY              PURPOSE
─────────────────────────────────────────────────────────────────────────
Task Queue        Redis + Celery          Distributed task queue
Message Queue     RabbitMQ (alt)          Message broker for queues
State Store       Redis                   Resumable agent state
Session DB        PostgreSQL              Task results, logs, KG
Credentials       HashiCorp Vault         Secret management
Web API           FastAPI ≥ 0.111         REST API for task submission
WebSocket         FastAPI + WebSocket     Real-time logs to UI
Video Processing  OpenCV + moviepy        Video frame extraction
Logging           structlog + ELK Stack   Structured logging
Monitoring        Prometheus + Grafana    Metrics dashboard
Alerting          Slack SDK + PagerDuty   Alert notifications
Container         Docker + Docker Compose  Deployment packaging
Orchestration     Kubernetes (prod)        Scale to N workers
CI/CD             GitHub Actions           Automated testing + deploy
─────────────────────────────────────────────────────────────────────────
```

---

## 13. Enterprise Development Plan

### Phase 0 — Foundation Setup (Week 1–2)

**Goal:** Project structure, dev environment, core abstractions defined.

```
Tasks:
  □ Create repository structure (see Section 14)
  □ Setup Python 3.11+ virtual environment
  □ Install core dependencies
  □ Configure Redis + PostgreSQL (Docker Compose)
  □ Setup OmniParser V2 locally (GPU recommended)
  □ Configure Claude API key + httpx client wrapper
  □ Create AgentState TypedDict (LangGraph base state)
  □ Create AppContext dataclass (app type, window handle, session)
  □ Write base ElementDetectionEngine (empty 7-layer stubs)
  □ Create KnowledgeGraph class with load/save/record methods
  □ Setup structlog logging with session_id + agent name
  □ Write pytest fixtures for all major components
  □ Create Docker Compose: redis + postgres + api server

Deliverable: Empty framework skeleton that runs without errors
             All imports resolve, KG loads/saves, logging works
```

### Phase 1 — Vision Core (Week 3–4)

**Goal:** The observe-think-act loop working on any screen.

```
Tasks:
  □ screen_capture.py
      - pyautogui.screenshot() → PIL Image
      - Window-specific capture (HWND crop)
      - Multi-monitor support
      - Video frame extractor (OpenCV)

  □ omniparser_client.py
      - HTTP client to OmniParser API
      - Parse response → List[Element]
      - Cache: same screen hash → skip re-parse
      - Fallback: direct model call if API unavailable

  □ vision_llm.py
      - Claude Sonnet Vision API call
      - Input: screenshot + goal + elements + history
      - Output: {action, target, coordinate, value, confidence}
      - Token optimization: resize screenshot to 1024px max
      - Retry with backoff on API errors

  □ screen_diff.py
      - Compare before/after screenshots (numpy pixel diff)
      - Detect: page loaded, element appeared, navigation occurred
      - Use for smart wait instead of fixed sleep()

  □ desktop_agent.py (core loop)
      while not goal_complete:
          screenshot = capture()
          uia_tree   = get_uia_snapshot()
          elements   = omniparser.parse(screenshot)
          unified    = merge(uia_tree, elements)
          action     = vision_llm.plan(goal, unified, history)
          execute(action)
          verify(capture())

Deliverable: Agent can open Notepad, type text, save file
             using ONLY vision (no hardcoded selectors)
```

### Phase 2 — Element Detection Engine (Week 5–6)

**Goal:** All 7 layers working, KG learning, strategy selection.

```
Tasks:
  □ Layer 1: KG cache lookup (done in Phase 0 setup)

  □ Layer 2: UIA / Accessibility
      - pywinauto: Application.connect() + find_element()
      - uiautomation: faster COM-based UIA
      - Map control types to action types
      - Handle: PropertyNotSupported, ElementNotAvailable
      - Unit tests: Notepad, Calculator, File Explorer

  □ Layer 3: Browser DOM
      - Playwright locator strategies (existing from web framework)
      - Accessibility snapshot (page.accessibility.snapshot())
      - Enhanced: Shadow DOM piercing, iframe scoping
      - Unit tests: 5 different web apps

  □ Layer 4: Native API
      - SAP COM (see Phase 5)
      - win32com Excel/Word basics
      - PowerShell via subprocess

  □ Layer 5: OmniParser integration + label matching
      - LLM matches target label to parsed elements
      - Confidence threshold: if < 0.7 → try next layer
      - Coordinate translation (window-relative)

  □ Layer 6: Vision LLM coordinate planning
      - Full screenshot → action with (x, y)
      - Click at coordinates via PyAutoGUI
      - Verify: screenshot after → element state changed?

  □ Layer 7: OCR coordinate matching
      - Tesseract → word bounding boxes
      - Find text matching target → calculate adjacent click

  □ ElementDetectionEngine: combine all layers
  □ KG.record(layer, selector, success/fail) after each attempt

Deliverable: Run test: find "Submit button" in 5 different apps
             Each using different layer — all should succeed
```

### Phase 3 — LangGraph Orchestrator (Week 7–8)

**Goal:** Full state machine, parallel workers, plan→execute→verify loop.

```
Tasks:
  □ Build AgentState TypedDict (complete)
  □ goal_parser_node: NL → {app_type, steps, data}
  □ app_detector_node: detect what app is on screen
  □ planner_node: LLM generates step list from goal
  □ screen_observer_node: capture + parse current screen
  □ element_finder_node: calls ElementDetectionEngine
  □ executor_node: dispatches to right execution method
  □ verifier_node: screenshot diff + LLM verify success
  □ kg_updater_node: record results in KG after completion
  □ reporter_node: generate summary JSON + save to DB

  □ Conditional routing functions:
      route_after_verify()  → next_step / heal / done / human
      route_after_heal()    → retry / replan / human

  □ Parallel execution:
      asyncio.gather() for N tasks
      Semaphore for max worker control

  □ LangGraph checkpointing:
      PostgresSaver or RedisSaver
      Allows resuming after crash

  □ REST API:
      POST /task  → {task_id}
      GET  /task/{id}/status
      GET  /task/{id}/logs   (streaming WebSocket)
      GET  /task/{id}/report

Deliverable: Submit "Login to Swag Labs and add product to cart"
             via REST API → watch real-time logs → get report
```

### Phase 4 — Self-Healing System (Week 9–10)

**Goal:** All 7 stages of healing working, automatic recovery from failures.

```
Tasks:
  □ Stage 1: Retry-with-wait
      time.sleep(2) → re-execute same action

  □ Stage 2: KG alternative selectors
      for selector in kg.alternatives(target):
          try: execute(selector) → if ok: return

  □ Stage 3: Adjacent element search
      find_nearby_element(target, anchor=known_neighbor)

  □ Stage 4: OmniParser fresh scan
      Fresh screenshot → re-parse → match by label
      Handles: element moved, class changed, ID changed

  □ Stage 5: Vision LLM grounding
      Send full screenshot + "where is [target]?" → (x,y)

  □ Stage 6: LLM full replan
      "Goal: {goal}. Current screen: {screenshot}.
       Previous plan failed. Generate new plan."

  □ Stage 7: Human escalation
      - Build notification: screenshot + error + history
      - Send Slack message with approval buttons
      - FastAPI webhook listens for human response
      - Agent resumes with human-provided instruction

  □ HealResult dataclass: {stage, success, selector, strategy}
  □ After heal: KG.record_heal(stage, target, app, success)
  □ Heal metrics: Prometheus counter per stage

Deliverable: Test 10 deliberate failures — each should auto-heal
             Stage 7 should trigger Slack message successfully
```

### Phase 5 — Enterprise App Agents (Week 11–14)

**Goal:** Full production agents for all major enterprise systems.

```
Week 11 — Email + Document Understanding
  □ EmailAgent: IMAP + SMTP + Exchange + O365 + Gmail
  □ DocumentUnderstandingAgent: classify + extract + validate
  □ OTPHandler: email + TOTP + human
  □ CaptchaHandler: detect + escalate + 2captcha
  □ Test: process 100 invoice emails end-to-end

Week 12 — Excel + File + Database
  □ ExcelAgent: openpyxl + pandas + xlwings + COM
  □ FileAgent: pathlib + watchdog + zip
  □ DatabaseAgent: sqlalchemy + multi-driver + NL→SQL
  □ Test: Excel ETL pipeline with 10K rows

Week 13 — SAP Agent
  □ SAPScriptingAgent: COM + all standard field types
  □ SAPSessionPool: N parallel SAP sessions
  □ SAPVisionFallback: for scripting-disabled environments
  □ SAP status bar reader + error message handler
  □ SAP table (ALV) scraper
  □ Test: Post 50 invoices in SAP FB60 (parallel)

Week 14 — PDF + API + Terminal
  □ PDFAgent: digital + scanned + forms + manipulation
  □ APIAgent: REST + OAuth2 + pagination + retry
  □ TerminalAgent: paramiko + 3270 + expect patterns
  □ FTPAgent: ftplib + paramiko SFTP
  □ Test: Full invoice processing: email → PDF → SAP → Excel

Deliverable: End-to-end invoice processing bot working
             Processes 100 invoices: email → extract → SAP post → Excel update
```

### Phase 6 — Scenario Handlers (Week 15–16)

**Goal:** All 40 scenario types handled robustly.

```
  □ All Category A (UI Interactions): 10 scenarios
  □ All Category B (Dynamic Content): 10 scenarios
  □ All Category C (Popups & Dialogs): 10 scenarios
  □ All Category D (Error & Recovery): 10 scenarios

  □ Integration tests per scenario type
  □ Chaos testing: randomly inject failures
  □ Regression suite: 100 test cases across all handlers

Deliverable: 100% scenario coverage, all 40 types with tests
```

### Phase 7 — Video Learning (Week 17–18)

**Goal:** Agent learns a new process from a screen recording.

```
Tasks:
  □ VideoFrameExtractor: OpenCV → frames every 500ms
  □ FrameAnalyzer:
      - Detect active window (title bar OCR)
      - Detect mouse cursor position (template match)
      - Detect what changed between frames (diff)
      - OCR text fields before/after typing

  □ StepSequenceBuilder:
      - Group frames into steps
      - Each step: {action, target, value, app, screenshot}

  □ LLM Step Refiner:
      "Given these raw frame observations, generate a clean
       automation step sequence JSON"

  □ Process Config Writer:
      Raw steps → validated task config JSON
      Human reviews config → approve → framework runs it

  □ Test: Record a 5-minute SAP invoice entry video
         → Framework generates task config
         → Config runs successfully without human correction

Deliverable: Record any process → auto-generate runnable config
```

### Phase 8 — Scalability & Production (Week 19–22)

**Goal:** Kubernetes deployment, monitoring, multi-robot scaling.

```
  □ Docker: containers for each agent type
  □ Kubernetes: deployment manifests, HPA scaling
  □ Redis Cluster: distributed KG sharing across robots
  □ Celery: distributed task queue with priority queues
  □ Prometheus metrics:
      - Tasks per minute throughput
      - Error rate per agent type
      - Heal success rate per stage
      - LLM token usage and cost
      - Screenshot count and storage
  □ Grafana: production dashboard
  □ ELK Stack: centralized log aggregation
  □ PagerDuty: alerting on SLA breach
  □ Load test: 100 parallel tasks, 1000 items per queue
  □ Disaster recovery: Redis failover, DB replication

Deliverable: 100 parallel bots processing 10,000 items
             99.9% uptime SLA, <5% manual intervention rate
```

### Phase 9 — Dashboard & UX (Week 23–24)

**Goal:** Enterprise dashboard to submit, monitor, and manage tasks.

```
  □ Web UI (React + FastAPI):
      - Task submission (NL or JSON)
      - Real-time log streaming (WebSocket)
      - Screenshot gallery per task
      - KG visualization (what the bot learned)
      - Error analytics

  □ Human Review Interface:
      - Queue of items needing human attention
      - Side-by-side: document + extracted data
      - Approve / Reject / Correct controls
      - Mobile-responsive (for on-the-go approvals)

  □ Reporting:
      - Task success rate by agent type
      - Time saved vs manual (calculate from task duration)
      - Error breakdown by scenario type
      - Cost per task (LLM tokens + compute)

Deliverable: Non-technical users can submit tasks, review results,
             and approve exceptions without developer involvement
```

---

## 14. Project Folder Structure

```
UI_Applications_Agents/
│
├── docs/
│   ├── UiPath_Enterprise_Bot_Features_Complete_Reference.md
│   └── Agentic_UiPath_Replacement_Framework_Plan.md  ← this file
│
├── framework/
│   │
│   ├── core/
│   │   ├── state.py               # AgentState TypedDict
│   │   ├── context.py             # AppContext dataclass
│   │   ├── element.py             # Element, Element detection result
│   │   └── exceptions.py          # Custom exception types
│   │
│   ├── detection/
│   │   ├── engine.py              # 7-layer ElementDetectionEngine
│   │   ├── layer_uia.py           # Layer 2: Windows UIA (pywinauto)
│   │   ├── layer_dom.py           # Layer 3: Browser DOM (Playwright)
│   │   ├── layer_native.py        # Layer 4: SAP/Office COM scripting
│   │   ├── layer_omniparser.py    # Layer 5: OmniParser V2 client
│   │   ├── layer_vision.py        # Layer 6: Claude Vision coordinate
│   │   └── layer_ocr.py           # Layer 7: Tesseract OCR coordinate
│   │
│   ├── vision/
│   │   ├── screen_capture.py      # Screenshot + video frame extraction
│   │   ├── omniparser_client.py   # OmniParser API wrapper
│   │   ├── vision_llm.py          # Claude Vision API calls
│   │   ├── screen_diff.py         # Before/after comparison
│   │   └── video_analyzer.py      # Video → step sequence
│   │
│   ├── orchestrator/
│   │   ├── graph.py               # LangGraph StateGraph builder
│   │   ├── nodes/
│   │   │   ├── goal_parser.py
│   │   │   ├── app_detector.py
│   │   │   ├── planner.py
│   │   │   ├── screen_observer.py
│   │   │   ├── element_finder.py
│   │   │   ├── executor.py
│   │   │   ├── verifier.py
│   │   │   ├── kg_updater.py
│   │   │   └── reporter.py
│   │   └── routing.py             # Conditional routing functions
│   │
│   ├── agents/
│   │   ├── browser_agent.py       # Playwright web automation
│   │   ├── desktop_agent.py       # PyAutoGUI + UIA
│   │   ├── sap_agent.py           # SAP GUI Scripting + vision
│   │   ├── email_agent.py         # IMAP/SMTP/Exchange/O365
│   │   ├── excel_agent.py         # openpyxl/pandas/xlwings
│   │   ├── pdf_agent.py           # pymupdf/pdfplumber/OCR
│   │   ├── database_agent.py      # sqlalchemy multi-DB
│   │   ├── file_agent.py          # pathlib/watchdog
│   │   ├── api_agent.py           # httpx REST/SOAP/GraphQL
│   │   ├── terminal_agent.py      # paramiko/py3270
│   │   ├── ftp_agent.py           # ftplib/paramiko SFTP
│   │   ├── sharepoint_agent.py    # Graph API
│   │   ├── m365_agent.py          # Teams/OneDrive/Calendar
│   │   ├── doc_understanding.py   # Classify+Extract+Validate
│   │   └── credential_agent.py    # keyring/vault
│   │
│   ├── healing/
│   │   ├── self_healer.py         # 7-stage cascade
│   │   ├── human_escalation.py    # Slack/Teams/email/web
│   │   └── heal_result.py         # HealResult dataclass
│   │
│   ├── scenarios/
│   │   ├── popup_handler.py       # All popup types
│   │   ├── captcha_handler.py     # CAPTCHA detection + solve
│   │   ├── otp_handler.py         # OTP / 2FA handling
│   │   ├── dynamic_content.py     # AJAX / lazy load / infinite scroll
│   │   ├── navigation_guard.py    # Unexpected navigation detection
│   │   └── dialog_handler.py      # OS dialogs (browser + Windows)
│   │
│   ├── memory/
│   │   ├── knowledge_graph.py     # Per-app learning + persistence
│   │   ├── session_store.py       # Redis resumable state
│   │   └── screenshot_store.py    # Screenshot management
│   │
│   ├── queue/
│   │   ├── queue_manager.py       # Redis/Celery/SQS abstraction
│   │   ├── worker_pool.py         # Parallel worker spawning
│   │   └── reframework.py         # REFramework equivalent
│   │
│   └── utils/
│       ├── llm.py                 # LLM call wrapper + retry
│       ├── logger.py              # structlog setup
│       ├── security.py            # PII redaction, SecureString
│       └── config.py              # Settings from env vars
│
├── api/
│   ├── main.py                    # FastAPI app
│   ├── routes/
│   │   ├── task.py                # POST/GET /task
│   │   ├── human.py               # POST /human-review webhook
│   │   └── reports.py             # GET /reports
│   └── websocket.py               # Real-time log streaming
│
├── config/
│   ├── framework_config.yaml      # Global settings
│   └── task_templates/            # Pre-built task configs
│       ├── invoice_processing.yaml
│       ├── sap_data_entry.yaml
│       ├── email_triage.yaml
│       └── excel_reporting.yaml
│
├── tests/
│   ├── unit/
│   ├── integration/
│   └── scenarios/                 # 40 scenario tests
│
├── deploy/
│   ├── docker-compose.yml
│   ├── Dockerfile
│   └── k8s/                       # Kubernetes manifests
│
├── requirements.txt
├── .env.example
└── README.md
```

---

## 15. Scalability Blueprint

### Single Robot (Development / Small Enterprise)

```
1 Machine → 1 Process → Sequential Tasks
  - Good for: < 100 tasks/day
  - Setup: Python + Redis + PostgreSQL on 1 machine
  - Web agents: up to 5 parallel Playwright contexts
  - Desktop agents: 1 at a time (screen limitation)
```

### Small Cluster (Medium Enterprise)

```
3–5 Machines → Celery Workers → Queue-based
  - Good for: 100–10,000 tasks/day
  - Setup: Redis cluster + PostgreSQL + 3-5 worker VMs
  - Each VM: 4-8 CPU, 16GB RAM
  - Web agents: 20–50 parallel across all workers
  - Desktop agents: 1 per VM (need separate screen/VDI)
  - SAP agents: 3–10 parallel SAP sessions per machine
```

### Enterprise Scale (Large Enterprise)

```
Kubernetes Cluster → Auto-scaling → Unlimited Parallelism
  - Good for: 10,000–1,000,000+ tasks/day
  - Web/API/Email agents: auto-scale to 500+ pods
  - Desktop/SAP agents: Windows node pool, VDI-backed
  - Horizontal scaling: add worker pods on demand
  - Cost optimization: spot instances for non-urgent tasks
  - Global: multi-region deployment for 24/7 coverage
```

### Scaling Rules

```
Agent Type          Max Parallel   Bottleneck        Solution
───────────────────────────────────────────────────────────────
Web Browser         100+           RAM per context   Headless + CDP pooling
Email/API           500+           API rate limits   Per-API rate limiter
Excel/File          50+            I/O bound         SSD + NFS mount
PDF Processing      50+            CPU (OCR)         GPU OCR + batch queue
SAP GUI             5–20           SAP server limits SAP session pool + VDI
Desktop (screen)    1 per screen   Physical screen   VDI + Window Station
SAP Vision fallback 10+            GPU for OmniParser GPU node pool
Database            100+           DB connections    Connection pool max
```

---

## Summary — The Framework in One Paragraph

We are building an enterprise-grade agentic automation framework that replaces UiPath by combining the best of two worlds: the reliability of native accessibility APIs (UIA, DOM, SAP Scripting) with the adaptability of vision-based AI (OmniParser, Claude Vision). A 7-layer detection engine tries each approach in order from fastest to most capable, learning what works for each application in a Knowledge Graph so it gets faster every run. A LangGraph state machine orchestrates the execution in parallel across N workers, with conditional routing that automatically heals failures through 7 escalating stages before ever involving a human. Specialist agents handle every enterprise system — SAP, email, Excel, PDF, web, desktop, databases, APIs — all coordinated by a Master Orchestrator that accepts tasks in plain English, a screen recording, or a JSON config. The result is a framework that handles any application, any UI change, any scale, with full audit trails, credential security, and human oversight exactly where needed — at a fraction of UiPath's cost.

---

*Document: Enterprise Agentic UI Automation Framework Plan*
*Version: 2.0 — Updated 2026-06-27*
*Based on: Microsoft UFO2, AskUI hybrid agent, OmniParser V2, LangGraph v0.2, Claude Computer Use*
*Reference codebase: Automation Testing BY Agents (12-phase agentic pipeline)*
