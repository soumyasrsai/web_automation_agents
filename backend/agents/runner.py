"""
agents/runner.py — TestRunner + DebugAgent

TestRunner:
  - Runs pytest with -v --tb=long (long for full tracebacks) --capture=sys
  - On failure: takes browser screenshots for visual debugging
  - Parses passed/failed/skipped counts
  - Logs every pytest output line to terminal + SSE

DebugAgent:
  - Injects strategic debug prints + try/except blocks into POM and test
  - Re-run will then capture exact element state at failure point
  - Debug statements removed automatically before saving final code
"""
from __future__ import annotations
import re, os, subprocess, traceback, sys
from pathlib import Path

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db


_ALL_SCENARIOS = [
    "happy_path", "empty_submit", "boundary_values", "invalid_format",
    "special_characters", "unicode_data", "sql_injection", "xss_payload",
]


def _build_scenario_filter(e2e_only: bool, selected_scenarios) -> str:
    """
    Build a pytest -k expression for scenario filtering.

    Rules:
      - e2e_only=True         → run only test_happy_path
      - selected_scenarios=[…] → run only the listed scenario test functions
      - Both False/None        → no filter (run all 8)
    """
    if e2e_only:
        return "happy_path"
    if selected_scenarios:
        valid = [s for s in selected_scenarios if s in _ALL_SCENARIOS]
        if valid:
            return " or ".join(valid)
    return ""


def _take_failure_screenshots(session_id: str, page_name: str, attempt: int) -> list:
    """
    Run a minimal Playwright script to take a screenshot of the page
    after test failure for visual debugging. Returns list of saved paths.
    """
    out_dir = (Path(_BACKEND) / f"output/{session_id}/{page_name}/screenshots").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    screenshot_paths = []

    conftest_path = (Path(_BACKEND) / f"output/{session_id}/{page_name}/conftest.py").resolve()
    base_url = ""
    if conftest_path.exists():
        content = conftest_path.read_text(encoding="utf-8")
        m = re.search(r'return\s+(?:os\.environ\.get\([^,]+,\s*)?["\']([^"\']+)["\']', content)
        if m:
            base_url = m.group(1)

    if not base_url:
        return []

    try:
        script = f"""
import sys
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={{"width":1280,"height":900}})
    try:
        page.goto("{base_url}", timeout=15000, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        path = "{str(out_dir / f'failure_attempt_{attempt}.png').replace(chr(92), '/')}"
        page.screenshot(path=path, full_page=True)
        print("SCREENSHOT:" + path)
    except Exception as e:
        print("SCREENSHOT_FAILED:" + str(e))
    finally:
        browser.close()
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, timeout=25
        )
        for line in result.stdout.split("\n"):
            if line.startswith("SCREENSHOT:"):
                path = line[11:].strip()
                screenshot_paths.append(path)
                terminal_log(session_id, "TestRunner",
                             f"  📷 Screenshot saved: {path}", level="DEBUG", page=page_name)
    except Exception as e:
        terminal_log(session_id, "TestRunner",
                     f"  ⚠ Screenshot failed: {e}", level="WARN", page=page_name)

    return screenshot_paths


def run_tests(
    session_id: str,
    page_name: str,
    attempt: int,
    headless: bool = True,
    record_video: bool = False,
    e2e_only: bool = False,
    selected_scenarios: list = None,
) -> tuple:
    """
    TestRunner: execute pytest, capture output, parse results.

    Args:
        headless:           Run browser headless (True) or headed (False).
        record_video:       Save a .webm video; uses pytest-playwright --video flag.
        e2e_only:           Only run test_happy_path (golden path smoke test).
        selected_scenarios: Explicit list of scenario names to run, e.g.
                            ["happy_path", "empty_submit"].  None → run all 8.

    Returns (passed, failed, skipped, full_output).
    """
    emit(session_id, "agent_start", {
        "agent": "TestRunner", "page": page_name,
        "msg": f"▶ TestRunner: running tests (attempt #{attempt})…",
        "attempt": attempt,
    })

    # Always use absolute paths — relative paths + cwd change = doubled rootdir
    test_dir = (Path(_BACKEND) / f"output/{session_id}/{page_name}").resolve()
    if not test_dir.exists():
        err = f"Test directory not found: {test_dir}"
        emit(session_id, "error", {
            "agent": "TestRunner", "page": page_name,
            "msg": f"✗ {err}", "error_type": "DirectoryNotFound", "attempt": attempt,
        })
        return 0, 1, 0, err

    test_file = test_dir / "test_page.py"
    tb_mode = "long" if attempt > 1 else "short"

    # ── Build pytest command ───────────────────────────────────────────────────
    cmd = [
        sys.executable, "-m", "pytest",
        str(test_file),
        "-v", f"--tb={tb_mode}", "--no-header", "-s",
        f"--rootdir={test_dir}",
        "--timeout=60",
        "-p", "no:warnings",
        "--tracing=retain-on-failure",
    ]

    # Headed browser — overrides pytest-playwright's default headless mode
    if not headless:
        cmd.append("--headed")

    # Video recording — retain-on-failure saves disk space in CI
    if record_video:
        video_dir = (test_dir / "videos").resolve()
        video_dir.mkdir(parents=True, exist_ok=True)
        cmd += ["--video=retain-on-failure", f"--output={video_dir}"]
        terminal_log(session_id, "TestRunner",
                     f"  📹 Video recording ON → {video_dir}", level="INFO", page=page_name)

    # Scenario filter — build -k expression from selected scenarios
    _k_expr = _build_scenario_filter(e2e_only, selected_scenarios)
    if _k_expr:
        cmd += ["-k", _k_expr]
        terminal_log(session_id, "TestRunner",
                     f"  🎯 Scenario filter: -k '{_k_expr}'", level="INFO", page=page_name)
    terminal_log(session_id, "TestRunner",
                 f"  cmd: {' '.join(cmd)}", level="RUN", page=page_name)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=240,
            cwd=_BACKEND,                # run from backend dir; PYTHONPATH handles imports
            env={**os.environ,
                 # test_dir first (pom.py, conftest.py), backend second (locator_engine, etc.)
                 "PYTHONPATH": f"{test_dir}{os.pathsep}{_BACKEND}",
                 "PYTHONIOENCODING": "utf-8"},
        )
        output = (result.stdout + result.stderr)[:10000]

        # Parse counts — prefer summary line, fallback to counting keywords
        passed = failed = skipped = 0
        m = re.search(r"(\d+) passed", output);  passed  = int(m.group(1)) if m else 0
        m = re.search(r"(\d+) failed", output);  failed  = int(m.group(1)) if m else 0
        m = re.search(r"(\d+) error",  output);  failed  = max(failed, int(m.group(1))) if m else failed
        m = re.search(r"(\d+) skipped",output);  skipped = int(m.group(1)) if m else 0

        if passed == 0 and failed == 0:
            # Fallback: count PASSED/FAILED markers
            passed  = len(re.findall(r"\bPASSED\b", output))
            failed  = len(re.findall(r"\bFAILED\b|\bERROR\b", output))
            skipped = len(re.findall(r"\bSKIPPED\b", output))

        db.save_test_result(session_id, page_name, attempt, passed, failed, skipped, output)

        # ── Log pytest output to terminal ──────────────────────────────────────
        terminal_log(session_id, "TestRunner",
                     f"  ── pytest output (attempt #{attempt}) ──────────────────",
                     level="RUN", page=page_name)
        for line in output.split("\n")[:80]:
            if not line.strip():
                continue
            if "PASSED" in line:
                lvl = "SUCCESS"
            elif any(k in line for k in ["FAILED", "ERROR", "Traceback"]):
                lvl = "ERROR"
            elif line.strip().startswith("DEBUG:") or line.strip().startswith("SCREENSHOT:"):
                lvl = "DEBUG"
            else:
                lvl = "RUN"
            terminal_log(session_id, "TestRunner", f"  {line}", level=lvl, page=page_name)

        # ── Extract error summary for SSE ──────────────────────────────────────
        error_lines = [l for l in output.split("\n") if any(
            k in l for k in ["FAILED", "ERROR", "TimeoutError", "AssertionError",
                              "ImportError", "AttributeError", "SyntaxError"]
        )]
        error_summary = "\n".join(error_lines[:12])

        # ── Screenshot on failure ──────────────────────────────────────────────
        screenshot_paths = []
        if failed > 0:
            terminal_log(session_id, "TestRunner",
                         f"  📷 Taking failure screenshots (attempt #{attempt})…",
                         level="DEBUG", page=page_name)
            screenshot_paths = _take_failure_screenshots(session_id, page_name, attempt)

        # ── Parse per-scenario results ─────────────────────────────────────────
        try:
            from agents.defect_analyst import parse_scenario_results
            test_data_rows = db.get_test_data(session_id, page_name)
            scenario_results = parse_scenario_results(output, test_data_rows)
            if scenario_results:
                db.save_scenario_results(session_id, page_name, attempt, scenario_results)
                terminal_log(session_id, "TestRunner",
                             f"  📋 Scenario results: "
                             f"{sum(1 for r in scenario_results if r['result']=='PASSED')} passed, "
                             f"{sum(1 for r in scenario_results if r['result'] in ('FAILED','ERROR'))} failed",
                             level="INFO", page=page_name)
        except Exception as _sr_err:
            terminal_log(session_id, "TestRunner",
                         f"  ⚠ Scenario result parse error: {_sr_err}",
                         level="DEBUG", page=page_name)

        # ── DefectAnalyst: 10-layer analysis on failure ────────────────────────
        defect_reports = []
        if failed > 0:
            try:
                from agents.defect_analyst import classify_and_report as _defect_classify
                # Resolve base URL for evidence collection
                conftest_path = (Path(_BACKEND) / f"output/{session_id}/{page_name}/conftest.py").resolve()
                base_url = ""
                if conftest_path.exists():
                    ct = conftest_path.read_text(encoding="utf-8")
                    bm = re.search(r'return\s+(?:os\.environ\.get\([^,]+,\s*)?["\']([^"\']+)["\']', ct)
                    if bm:
                        base_url = bm.group(1)

                if base_url:
                    # Read full config from session
                    session_data = db.get_session(session_id)
                    config = {}
                    if session_data:
                        try:
                            import json as _json
                            config = _json.loads(session_data.get("input_json", "{}"))
                        except Exception:
                            pass

                    defect_reports = _defect_classify(
                        session_id=session_id,
                        page_name=page_name,
                        base_url=base_url,
                        pytest_output=output,
                        config=config,
                        attempt=attempt,
                    )
                else:
                    terminal_log(session_id, "TestRunner",
                                 "  ⚠ DefectAnalyst: could not determine base URL — skipping analysis",
                                 level="WARN", page=page_name)
            except Exception as _da_err:
                terminal_log(session_id, "TestRunner",
                             f"  ⚠ DefectAnalyst error: {_da_err}", level="WARN", page=page_name)

        emit(session_id, "tests_ran", {
            "agent": "TestRunner", "page": page_name,
            "passed": passed, "failed": failed, "skipped": skipped, "attempt": attempt,
            "msg": (f"{'✓' if failed == 0 else '✗'} Attempt #{attempt}: "
                    f"{passed} passed | {failed} failed | {skipped} skipped"),
            "test_output": output[:2500],
            "error_summary": error_summary[:600] if error_summary else "",
            "screenshots": screenshot_paths,
            "defects_found": len(defect_reports),
            "defect_summary": [
                {"bug_id": d["bug_id"], "severity": d["severity"],
                 "confidence": d["confidence_pct"], "root_cause": d["root_cause"]}
                for d in defect_reports
            ],
        }, log_level="SUCCESS" if failed == 0 else "WARN")
        return passed, failed, skipped, output

    except subprocess.TimeoutExpired:
        err = "PYTEST TIMEOUT after 240s"
        db.save_test_result(session_id, page_name, attempt, 0, 1, 0, err)
        emit(session_id, "error", {
            "agent": "TestRunner", "page": page_name,
            "msg": f"✗ Test run TIMED OUT after 240s (attempt #{attempt})",
            "error_type": "TimeoutExpired", "attempt": attempt,
        })
        return 0, 1, 0, err

    except Exception as e:
        tb = traceback.format_exc()
        db.save_test_result(session_id, page_name, attempt, 0, 1, 0, str(e))
        emit(session_id, "error", {
            "agent": "TestRunner", "page": page_name,
            "msg": f"✗ TestRunner exception: {str(e)[:200]}",
            "error_type": type(e).__name__,
            "error_detail": str(e)[:500], "attempt": attempt,
        })
        terminal_log(session_id, "TestRunner", f"Traceback:\n{tb}", level="ERROR", page=page_name)
        return 0, 1, 0, str(e)


def debug_inject(session_id: str, page_name: str, pom_code: str, test_code: str) -> tuple:
    """
    DebugAgent: instrument the POM with debug prints.

    KEY DESIGN DECISION: we only modify the POM, never test_page.py.
    Rewriting test files via LLM with a token limit silently drops test
    functions — e.g. 8 tests go in, LLM sees 3 kB, only test_happy_path
    comes back out. Instrumenting the POM is enough: navigate() and each
    locator method already wrap every interaction, so we get full coverage
    without risking test-file truncation.
    """
    emit(session_id, "agent_start", {
        "agent": "DebugAgent", "page": page_name,
        "msg": "► DebugAgent: injecting targeted debug traces into POM…",
    })

    from llm import call_llm, strip_fences

    prompt = f"""Add debug instrumentation to this Playwright POM class to identify EXACT failure points.

⚠ OUTPUT FORMAT — CRITICAL:
The output MUST start with these exact import lines (do NOT omit them):
from playwright.sync_api import Page, Locator, expect

Then output the complete instrumented class. No markdown fences. No test code. No explanation.

POM CODE (instrument this):
{pom_code}

INJECT these debug patterns into the POM only:

1. At the start of navigate():
   print(f"DEBUG START: {{self.page.url}}")
   # after goto:
   print(f"DEBUG URL AFTER NAV: {{self.page.url}}")
   print(f"DEBUG TITLE: {{self.page.title()}}")

2. Before every self.<locator>.wait_for() or .fill() or .click() call, wrap in try/except:
   try:
       count = self.<locator>.count()
       print(f"DEBUG COUNT: {{count}} elements found for '<selector>'")
       self.<locator>.wait_for(state='visible', timeout=8000)
       self.<locator>.fill(value)
       print(f"DEBUG FILLED: '<selector>'")
   except Exception as e:
       print(f"DEBUG FAILED: '<selector>' — {{type(e).__name__}}: {{e}}")
       raise

3. Before assertions in verify_loaded():
   print(f"DEBUG BEFORE ASSERT: {{self.<locator>}}")

REMEMBER: First line of output must be: from playwright.sync_api import Page, Locator, expect"""

    debug_pom = strip_fences(call_llm(
        prompt,
        system="You are a debugging expert. Output a complete Python file starting with 'from playwright.sync_api import Page, Locator, expect'. No markdown.",
        session_id=session_id, agent="DebugAgent", page=page_name,
        max_tokens=3000,
    ))

    # Validate the debug POM is real Python before writing
    import ast as _ast
    try:
        _ast.parse(debug_pom)
    except SyntaxError:
        terminal_log(session_id, "DebugAgent",
                     "  ⚠ Debug POM has syntax error — keeping original POM",
                     level="WARN", page=page_name)
        debug_pom = pom_code   # fall back to original

    # Enforce playwright imports — LLM often outputs the class without module-level imports.
    # Missing `from playwright.sync_api import Page` causes NameError at runtime even
    # though ast.parse() passes (annotations are parsed but not evaluated).
    if "from playwright.sync_api import" not in debug_pom:
        terminal_log(session_id, "DebugAgent",
                     "  ⚠ Debug POM missing playwright import — prepending",
                     level="WARN", page=page_name)
        debug_pom = "from playwright.sync_api import Page, Locator, expect\n\n" + debug_pom

    out_dir = (Path(_BACKEND) / f"output/{session_id}/{page_name}").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pom.py").write_text(debug_pom, encoding="utf-8")
    # test_page.py is intentionally NOT rewritten — all test functions are preserved

    emit(session_id, "debug_injected", {
        "agent": "DebugAgent", "page": page_name,
        "msg": "✓ Debug injected into POM — all test functions preserved — re-running with -s…",
    })
    return debug_pom, test_code   # test_code returned UNCHANGED
