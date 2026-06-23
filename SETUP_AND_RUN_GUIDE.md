# AutoAgent — Complete Setup & Run Guide
**Stack: Groq (llama-3.3-70b) · uv · Python venv · Playwright · Flask**

---

## Step 0 — Files You Need

Replace these files in your project with the updated versions:

| File | What Changed |
|------|--------------|
| `orchestrator.py` | → Use `orchestrator_groq.py` (Groq LLM, full element strategies) |
| `app.py` | → Use `app_groq.py` (health badge shows Groq) |
| `app.js` | → Use `app_groq.js` (sidebar shows "Groq Active") |
| `requirements.txt` | → Use `requirements_groq.txt` (replaces `anthropic` with `groq`) |

**Rename them:**
```
orchestrator_groq.py  →  orchestrator.py
app_groq.py           →  app.py
app_groq.js           →  js/app.js   (or wherever your frontend serves from)
requirements_groq.txt →  requirements.txt
```

---

## Step 1 — Install uv

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell)
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"

# Verify
uv --version
```

---

## Step 2 — Create Virtual Environment & Install Dependencies

```bash
# Go into your project folder (backend folder with app.py)
cd path/to/your/project/backend

# Create venv with uv (uses Python 3.11+)
uv venv --python 3.11

# Activate it
# macOS/Linux:
source .venv/bin/activate
# Windows:
.venv\Scripts\activate

# Install all packages with uv (much faster than pip)
uv pip install -r requirements.txt

# Install Playwright browser (Chromium only — enough for all tests)
playwright install chromium
```

---

## Step 3 — Get Your Free Groq API Key

1. Go to **https://console.groq.com**
2. Sign up (free — no credit card needed)
3. Click **API Keys** → **Create API Key**
4. Copy the key (starts with `gsk_...`)

---

## Step 4 — Create the `.env` File

Create a file named `.env` in your **backend** folder (same folder as `app.py`):

```
GROQ_API_KEY=gsk_your_actual_key_here
HEADLESS=true
MAX_HEALING_ATTEMPTS=6
DB_PATH=automation.db
```

> **Never commit `.env` to git.** Add it to `.gitignore`.

---

## Step 5 — Run the Server

```bash
# Make sure venv is active (you should see (.venv) in your terminal)
python app.py
```

You should see:
```
🚀 Enterprise UI Automation Server running at http://localhost:5000
   LLM: Groq (llama-3.3-70b) — active
```

Open your browser at **http://localhost:5000**

The sidebar will show **"Groq Active"** with a green dot when the key is working.

---

## Step 6 — Test Website to Use

Use this URL — it is purpose-built for automation testing, always free, no account needed:

```
https://the-internet.herokuapp.com
```

It has login, checkboxes, dropdowns, file upload, dynamic content, alerts, iframes, and more — perfect for testing all agent strategies.

---

## Step 7 — Sample Input to Paste in the UI

Copy and paste this exact text into the **"Describe your automation flow"** textarea:

```
Go to https://the-internet.herokuapp.com/login.
Enter username tomsmith and password SuperSecretPassword!.
Click the Login button.
Verify the page shows a success message.
Then navigate to https://the-internet.herokuapp.com/checkboxes.
Check the first checkbox.
Uncheck the second checkbox.
Verify both checkboxes changed state.
Then go to https://the-internet.herokuapp.com/dropdown.
Select Option 2 from the dropdown.
Verify Option 2 is selected.
```

---

## What the Framework Will Do Automatically

Once you click **"Analyze Input"** → **"Start Automation Pipeline"**, the agents handle everything:

| Step | Agent | What Happens |
|------|-------|-------------|
| 1 | GrandPlanner | Parses your text into 3 pages: LoginPage, CheckboxPage, DropdownPage |
| 2 | DOMAnalyst | Launches real Chromium, scans each page's live DOM |
| 3 | LocatorOptimizer | Scores every element, picks best locator (data-testid > aria-label > #id > ...) |
| 4 | TestDataAgent | Generates 6 test scenarios per page (happy path, empty, boundary, invalid, special chars, unicode) |
| 5 | CodeAgent | Writes production POM class + pytest test file + conftest.py |
| 6 | TestRunner | Runs pytest, captures passed/failed/skipped |
| 7 | DebugAgent | If tests fail: injects debug prints, re-runs, captures exact failure line |
| 8 | CriticAgent | Classifies each error (TimeoutError / ImportError / wrong locator / etc.) |
| 9 | PatchAgent | Rewrites broken code using verified locators only |
| 10 | ReportAgent | Generates full HTML report with per-page coverage |

**Self-healing runs up to 6 times per page** (configurable via `MAX_HEALING_ATTEMPTS` in `.env`).

---

## Step 8 — Download Your Tests When Done

When the pipeline finishes, the **Live Monitor** page automatically shows a green **Download** panel:

- **Download Full ZIP** — everything in one click, ready to run anywhere
- **Per-page buttons** — download individual POM / test file / conftest.py

### Run the downloaded tests on any machine:

```bash
# Extract ZIP
unzip session_abc12345.zip -d automation_tests/
cd automation_tests/

# Install deps
pip install pytest playwright pytest-playwright pytest-html
playwright install chromium

# Run everything
pytest --html=report.html --self-contained-html -v

# Run one specific page only
pytest abc12345/LoginPage/test_page.py -v
```

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `ModuleNotFoundError: groq` | Run `uv pip install groq` |
| `playwright._impl._errors.Error: Browser not found` | Run `playwright install chromium` |
| Sidebar shows **"Stub Mode"** | Check `.env` has `GROQ_API_KEY=gsk_...` and restart `python app.py` |
| Port 5000 already in use | Change port: `app.run(port=5001)` in `app.py` |
| Tests time out on slow machine | Set `HEADLESS=false` in `.env` to watch browser; increase timeout in conftest |
| `uv: command not found` after install | Close and reopen your terminal, or add `~/.cargo/bin` to your PATH |

---

## Full Command Sequence (Copy-Paste Ready)

```bash
# One-time setup
curl -LsSf https://astral.sh/uv/install.sh | sh
cd path/to/your/project/backend
uv venv --python 3.11
source .venv/bin/activate          # Windows: .venv\Scripts\activate
uv pip install -r requirements.txt
playwright install chromium
echo "GROQ_API_KEY=gsk_YOUR_KEY_HERE" > .env
echo "HEADLESS=true" >> .env

# Every time you start
source .venv/bin/activate
python app.py
# → Open http://localhost:5000
```

---

*AutoAgent · Enterprise UI Automation Framework · Groq + uv + Playwright + Flask*
