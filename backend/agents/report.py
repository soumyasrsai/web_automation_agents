"""
agents/report.py — Enterprise HTML Report Generator

Sections:
  1. Executive Dashboard  — KPIs, health score, defect summary
  2. Defect Analysis      — per-bug cards with 10-layer evidence, confidence meters,
                            severity badges, root-cause classification, screenshot proof
  3. Test Scenarios       — all scenarios × test data × pass/fail result × error detail
  4. Page Results         — per-page: test run history, locators, healing log, best code
"""
from __future__ import annotations
import json
import sys
import os
from pathlib import Path

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
import database as db


# ── Colour / style constants ───────────────────────────────────────────────────

_SEV_COLORS = {
    "Critical": "#ef4444",
    "High":     "#f97316",
    "Medium":   "#eab308",
    "Low":      "#22c55e",
}
_ROOT_CAUSE_COLORS = {
    "ui_defect":          "#8b5cf6",
    "backend_defect":     "#ef4444",
    "performance_defect": "#f97316",
    "automation_failure": "#3b82f6",
    "data_defect":        "#eab308",
    "environment_defect": "#6b7280",
    "flaky_test":         "#06b6d4",
}
_ROOT_CAUSE_ICONS = {
    "ui_defect":          "🖼",
    "backend_defect":     "🔴",
    "performance_defect": "🐢",
    "automation_failure": "🤖",
    "data_defect":        "📋",
    "environment_defect": "🌐",
    "flaky_test":         "🎲",
}


def _e(s: str) -> str:
    """HTML-escape a string."""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def _confidence_bar(conf: float, breakdown: dict = None) -> str:
    pct = int(conf * 100)
    color = "#ef4444" if pct < 50 else "#eab308" if pct < 75 else "#10b981"
    bd = breakdown or {}
    tooltip = ""
    if bd:
        tooltip = (f"DOM:{int(bd.get('dom',0)*100)}% | "
                   f"A11y:{int(bd.get('accessibility',0)*100)}% | "
                   f"Visual:{int(bd.get('visual',0)*100)}% | "
                   f"Network:{int(bd.get('network',0)*100)}% | "
                   f"History:{int(bd.get('historical',0)*100)}%")
    return f"""<div class="conf-bar-wrap" title="{tooltip}">
      <div class="conf-label">{pct}% confidence</div>
      <div class="conf-bar"><div class="conf-fill" style="width:{pct}%;background:{color}"></div></div>
      {f'<div class="conf-breakdown">{_e(tooltip)}</div>' if tooltip else ""}
    </div>"""


def _severity_badge(sev: str) -> str:
    color = _SEV_COLORS.get(sev, "#6b7280")
    return f'<span class="badge" style="background:{color}">{_e(sev)}</span>'


def _root_cause_badge(rc: str, label: str) -> str:
    color = _ROOT_CAUSE_COLORS.get(rc, "#6b7280")
    icon  = _ROOT_CAUSE_ICONS.get(rc, "•")
    return f'<span class="badge rc-badge" style="background:{color}">{icon} {_e(label)}</span>'


# ── Section: Defect Cards ──────────────────────────────────────────────────────

def _render_defect_card(d: dict) -> str:
    report   = d.get("report") or {}
    ev       = d.get("evidence") or report.get("evidence") or {}
    bd       = report.get("confidence_breakdown") or {}
    conf     = report.get("confidence", d.get("confidence", 0))
    sev      = d.get("severity", "Medium")
    rc       = d.get("root_cause", "")
    rc_label = report.get("root_cause_label", rc)
    rc_expl  = report.get("root_cause_explanation", "")
    sev_color = _SEV_COLORS.get(sev, "#6b7280")

    dom_ev   = ev.get("dom") or {}
    acc_ev   = ev.get("accessibility") or {}
    vis_ev   = ev.get("visual") or {}
    net_ev   = ev.get("network") or {}

    # Screenshot
    shot_path = (vis_ev.get("screenshot_path") or
                 d.get("screenshot_path") or "")
    shot_html = ""
    if shot_path and Path(shot_path).exists():
        rel = shot_path.replace("\\", "/")
        shot_html = f'<div class="shot-wrap"><img class="screenshot" src="file:///{rel}" alt="Evidence screenshot" /></div>'

    # DOM evidence list
    dom_msgs  = dom_ev.get("error_messages", []) or dom_ev.get("messages", [])
    dom_hdrs  = dom_ev.get("headings", [])
    dom_btns  = dom_ev.get("buttons_found", 0)
    dom_inps  = dom_ev.get("inputs_found", 0)

    # Accessibility evidence
    acc_alerts = acc_ev.get("alerts", [])
    acc_errs   = acc_ev.get("errors", [])

    # Network evidence
    net_errs   = net_ev.get("error_responses", [])
    net_slow   = net_ev.get("slow_requests", [])

    # Requirements note
    req_match = report.get("requirements_match")
    req_note  = report.get("requirements_note", "")
    req_html  = ""
    if req_match is True:
        req_html = f'<div class="req-ok">✓ Requirement matched: {_e(req_note[:120])}</div>'
    elif req_match is False:
        req_html = f'<div class="req-fail">✗ Requirement mismatch: {_e(req_note[:120])}</div>'

    # False-positive result
    fp_note = report.get("false_positive_note", "")
    fp_confirmed = report.get("is_real_defect", True)
    fp_html = ""
    if fp_note:
        fp_icon = "✓" if fp_confirmed else "⊘"
        fp_class = "fp-real" if fp_confirmed else "fp-flaky"
        fp_html = f'<div class="{fp_class}">{fp_icon} {_e(fp_note[:120])}</div>'

    # Historical
    hist = report.get("historical_occurrences", 0)
    is_new = report.get("is_new_defect", hist == 0)
    hist_badge = ('<span class="new-badge">🆕 New Defect</span>'
                  if is_new else
                  f'<span class="hist-badge">🔁 Seen {hist}× before</span>')

    # Step / selector details
    step_hint = _e((report.get("step_hint") or d.get("bug_id") or "")[:80])
    selector  = _e((report.get("failed_selector") or "")[:80])
    err_msg   = _e((report.get("error_message") or d.get("error_message") or "")[:200])
    err_type  = _e((report.get("error_type") or d.get("error_type") or "")[:40])
    duration  = report.get("duration_s") or 0

    # Semantic graph info
    sem = report.get("semantic_graph") or {}
    sem_html = ""
    if sem:
        sem_html = f"""<div class="sem-info">
          📊 Semantic graph: {sem.get('node_count',0)} nodes |
          Expected: {', '.join(_e(x) for x in sem.get('expected_elements',[])[:5]) or '—'} |
          Found: {', '.join(_e(x) for x in sem.get('found_elements',[])[:5]) or '—'} |
          Confidence: {int(sem.get('semantic_confidence',0)*100)}%
        </div>"""

    return f"""
<div class="defect-card" style="border-left:4px solid {sev_color}">
  <div class="defect-header">
    <div class="defect-id-row">
      <span class="bug-id">{_e(d.get('bug_id',''))}</span>
      {_severity_badge(sev)}
      {_root_cause_badge(rc, rc_label)}
      {hist_badge}
    </div>
    <div class="defect-title">{_e(d.get('title','Untitled defect'))}</div>
    {_confidence_bar(conf, bd)}
  </div>

  <div class="defect-body">
    <div class="evidence-grid">

      <div class="ev-source">
        <div class="ev-source-label">🔍 DOM Evidence</div>
        <div class="ev-score" style="color:{'#10b981' if bd.get('dom',0)>=0.7 else '#f59e0b'}">
          {int(bd.get('dom',0)*100)}%
        </div>
        <ul class="ev-list">
          <li>{dom_btns} buttons / {dom_inps} inputs detected</li>
          {''.join(f'<li class="ev-error">{_e(m[:80])}</li>' for m in dom_msgs[:3])}
          {''.join(f'<li>{_e(h[:60])}</li>' for h in dom_hdrs[:2])}
          {'<li class="ev-ok">Page loaded (' + str(dom_ev.get("element_count",0)) + ' elements)</li>'
           if dom_ev.get("element_count",0) > 0 else '<li class="ev-error">Page empty or not loaded</li>'}
        </ul>
      </div>

      <div class="ev-source">
        <div class="ev-source-label">♿ Accessibility</div>
        <div class="ev-score" style="color:{'#10b981' if bd.get('accessibility',0)>=0.7 else '#f59e0b'}">
          {int(bd.get('accessibility',0)*100)}%
        </div>
        <ul class="ev-list">
          {''.join(f'<li class="ev-error">🔔 {_e(a[:80])}</li>' for a in acc_alerts[:3])}
          {''.join(f'<li class="ev-error">⚠ {_e(e[:80])}</li>' for e in acc_errs[:3])}
          {'<li>No alert roles / errors found</li>' if not acc_alerts and not acc_errs else ''}
        </ul>
      </div>

      <div class="ev-source">
        <div class="ev-source-label">📸 Visual</div>
        <div class="ev-score" style="color:{'#10b981' if bd.get('visual',0)>=0.7 else '#f59e0b'}">
          {int(bd.get('visual',0)*100)}%
        </div>
        <ul class="ev-list">
          {'<li class="ev-ok">Screenshot captured</li>' if shot_path else '<li class="ev-error">No screenshot</li>'}
          {'<li>' + _e(vis_ev.get("extracted_text","")[:100]) + '</li>' if vis_ev.get("extracted_text") else ''}
        </ul>
      </div>

      <div class="ev-source">
        <div class="ev-source-label">🌐 Network</div>
        <div class="ev-score" style="color:{'#10b981' if bd.get('network',0)>=0.7 else '#f59e0b'}">
          {int(bd.get('network',0)*100)}%
        </div>
        <ul class="ev-list">
          <li>{net_ev.get('total_requests',0)} requests captured</li>
          {''.join(f'<li class="ev-error">HTTP {r.get("status")} — {_e(r.get("url","")[:60])}</li>' for r in net_errs[:3])}
          {''.join(f'<li class="ev-warn">Slow: {r.get("duration_ms",0)}ms — {_e(r.get("url","")[:50])}</li>' for r in net_slow[:2])}
          {'<li class="ev-ok">No HTTP errors</li>' if not net_errs else ''}
        </ul>
      </div>
    </div>

    {shot_html}

    <div class="defect-details">
      <div class="detail-row"><span class="dl">Root Cause:</span> {_e(rc_expl[:150])}</div>
      {'<div class="detail-row"><span class="dl">Failed Step:</span> ' + step_hint + '</div>' if step_hint else ''}
      {'<div class="detail-row"><span class="dl">Failed Selector:</span> <code>' + selector + '</code></div>' if selector else ''}
      {'<div class="detail-row"><span class="dl">Error:</span> <code>' + err_type + '</code> — ' + err_msg + '</div>' if err_type or err_msg else ''}
      {'<div class="detail-row"><span class="dl">Duration:</span> ' + str(duration) + 's</div>' if duration else ''}
      {req_html}
      {fp_html}
      {sem_html}
    </div>
  </div>
</div>"""


def _render_defects_section(defects: list) -> str:
    if not defects:
        return '<div class="no-defects">✅ No defects detected in this session</div>'
    cards = "".join(_render_defect_card(d) for d in defects)
    crit  = sum(1 for d in defects if d.get("severity") == "Critical")
    high  = sum(1 for d in defects if d.get("severity") == "High")
    med   = sum(1 for d in defects if d.get("severity") == "Medium")
    low   = sum(1 for d in defects if d.get("severity") == "Low")
    return f"""
<div class="defect-summary-bar">
  <span>Total defects: <strong>{len(defects)}</strong></span>
  {f'<span class="ds-crit">Critical: {crit}</span>' if crit else ''}
  {f'<span class="ds-high">High: {high}</span>' if high else ''}
  {f'<span class="ds-med">Medium: {med}</span>' if med else ''}
  {f'<span class="ds-low">Low: {low}</span>' if low else ''}
</div>
{cards}"""


# ── Section: Scenario Cards ────────────────────────────────────────────────────

_TYPE_META = {
    "positive":      {"color": "#10b981", "icon": "✅", "label": "POSITIVE"},
    "negative":      {"color": "#ef4444", "icon": "❌", "label": "NEGATIVE"},
    "boundary":      {"color": "#f97316", "icon": "⚡", "label": "BOUNDARY"},
    "security":      {"color": "#8b5cf6", "icon": "🔒", "label": "SECURITY"},
    "business_logic":{"color": "#3b82f6", "icon": "📋", "label": "BUSINESS"},
}
_PRIORITY_LABELS = {1: ("P1", "#ef4444"), 2: ("P2", "#f97316"),
                    3: ("P3", "#eab308"), 4: ("P4", "#94a3b8")}


def _render_scenario_card(s: dict, idx: int) -> str:
    res      = (s.get("result") or "UNKNOWN").upper()
    is_pass  = res == "PASSED"
    is_fail  = res in ("FAILED", "ERROR")
    res_color = "#10b981" if is_pass else "#ef4444" if is_fail else "#6b7280"
    res_icon  = "✓ PASSED" if is_pass else "✗ FAILED" if is_fail else "⊘ SKIP"

    stype    = (s.get("scenario_type") or s.get("scenario", "")).lower()
    tm       = _TYPE_META.get(stype, {"color":"#6b7280","icon":"•","label":stype.upper()})
    prio     = s.get("priority", 3)
    pl, pc   = _PRIORITY_LABELS.get(prio, ("P?", "#94a3b8"))

    title    = _e(s.get("title") or s.get("scenario", f"Scenario {idx}"))
    desc     = _e(s.get("description", ""))
    outcome  = _e(s.get("expected_outcome", ""))
    err      = _e((s.get("error_detail") or "")[:300])
    dur      = s.get("duration_s", 0)

    # Test data table — show all keys including empty-string values
    td = s.get("test_data", {})
    if td:
        _empty_em = '<em style="color:var(--muted)">(empty)</em>'
        td_rows = "".join(
            f'<tr><td class="td-key">{_e(k)}</td>'
            f'<td class="td-val"><code>{_e(str(v)[:120]) if str(v) else _empty_em}</code></td></tr>'
            for k, v in td.items() if k is not None
        ) or '<tr><td colspan="2" style="color:var(--muted)">—</td></tr>'
    else:
        td_rows = '<tr><td colspan="2" style="color:var(--muted)">—</td></tr>'

    fields_targets = s.get("fields_to_target", [])
    targets_html = " ".join(
        f'<span class="field-chip">{_e(f)}</span>' for f in fields_targets
    ) if fields_targets else ""

    return f"""
<div class="sc-card" style="border-left:4px solid {res_color}">
  <div class="sc-card-header">
    <div class="sc-card-left">
      <span class="sc-num">#{idx}</span>
      <span class="sc-type-badge" style="background:{tm['color']}">{tm['icon']} {tm['label']}</span>
      <span class="sc-prio-badge" style="background:{pc}">{pl}</span>
      <span class="sc-title">{title}</span>
    </div>
    <div class="sc-card-right">
      <span class="sc-dur-label">{dur}s</span>
      <span class="sc-result-badge" style="background:{res_color}">{res_icon}</span>
    </div>
  </div>

  <div class="sc-card-body">
    {f'<div class="sc-desc">{desc}</div>' if desc else ''}

    <div class="sc-meta-row">
      <div class="sc-meta-col">
        <div class="sc-meta-label">Expected Outcome</div>
        <div class="sc-meta-val">{outcome or '—'}</div>
      </div>
      {f'<div class="sc-meta-col"><div class="sc-meta-label">Fields Under Test</div><div class="sc-meta-val">{targets_html}</div></div>' if targets_html else ''}
    </div>

    <details class="sc-data-details">
      <summary>Test Data Used</summary>
      <table class="td-table"><tbody>{td_rows}</tbody></table>
    </details>

    {f'<div class="sc-error-box">⚠ {err}</div>' if err and is_fail else ''}
  </div>
</div>"""


def _render_scenarios_section(scenarios: list) -> str:
    if not scenarios:
        return '<div class="no-scenarios">No scenario results recorded yet.</div>'

    total  = len(scenarios)
    n_pass = sum(1 for s in scenarios if (s.get("result") or "").upper() == "PASSED")
    n_fail = sum(1 for s in scenarios if (s.get("result") or "").upper() in ("FAILED","ERROR"))
    n_skip = total - n_pass - n_fail

    # Group by type for summary breakdown
    by_type: dict = {}
    for s in scenarios:
        t = s.get("scenario_type") or "other"
        by_type[t] = by_type.get(t, 0) + 1

    type_chips = "".join(
        f'<span class="type-chip" style="background:{_TYPE_META.get(t,{}).get("color","#6b7280")}">'
        f'{_TYPE_META.get(t,{}).get("icon","•")} {t}: {cnt}</span>'
        for t, cnt in sorted(by_type.items())
    )

    cards = "".join(_render_scenario_card(s, i+1) for i, s in enumerate(scenarios))

    return f"""
<div class="sc-summary">
  <div class="sc-summary-counts">
    <span>Total: <strong>{total}</strong></span>
    <span class="ds-low">✓ Passed: <strong>{n_pass}</strong></span>
    <span class="ds-crit">✗ Failed: <strong>{n_fail}</strong></span>
    {'<span class="ds-med">⊘ Skip: ' + str(n_skip) + '</span>' if n_skip else ''}
  </div>
  <div class="sc-type-breakdown">{type_chips}</div>
</div>
{cards}"""


# ── Section: Page Cards ────────────────────────────────────────────────────────

def _render_page_cards(session_id: str, pages: list) -> str:
    html = ""
    for p in pages:
        pname = p["page_name"]
        status_color = {
            "VALIDATED": "#10b981", "FAILED_MAX": "#f59e0b",
            "HEALING": "#3b82f6", "PENDING": "#6b7280"
        }.get(p["status"], "#6b7280")

        results  = db.get_test_results(session_id, pname)
        healing  = db.get_healing_log(session_id, pname)
        locators = db.get_locators(session_id, pname)
        best     = db.get_best_code(session_id, pname)

        results_rows = "".join(f"""<tr>
            <td>Attempt {r.get('attempt','')}</td>
            <td style="color:#10b981">✓ {r.get('passed',0)}</td>
            <td style="color:#ef4444">✗ {r.get('failed',0)}</td>
            <td style="color:#f59e0b">⊘ {r.get('skipped',0)}</td>
            <td>{(r.get('ran_at') or '')[:19]}</td></tr>""" for r in results[-5:])

        loc_rows = "".join(f"""<tr>
            <td>{(l['label'] or '')[:30]}</td>
            <td><code>{(l['locator'] or '')[:60]}</code></td>
            <td style="color:{'#10b981' if (l['score'] or 0)>=80 else '#f59e0b' if (l['score'] or 0)>=50 else '#ef4444'}">{l['score'] or 0}</td>
            <td>{'✓' if l['verified'] else '✗'}</td></tr>""" for l in locators[:10])

        heal_rows = "".join(f"""<tr>
            <td>#{h.get('attempt','')}</td>
            <td style="font-size:0.78rem">{_e(str(h.get('errors_found') or '')[:80])}</td>
            <td style="font-size:0.78rem">{_e(str(h.get('fixes_applied') or '')[:80])}</td>
            <td>{(h.get('created_at') or '')[:19]}</td></tr>""" for h in healing[-3:])

        code_section = ""
        if best and best.get("pom_code"):
            code_section = f"""<div class="code-section">
                <h4>Best POM Code ({best['passed_count']}/{best['total_tests']} passing)</h4>
                <pre><code>{_e(best['pom_code'][:800])}…</code></pre></div>"""

        html += f"""
<div class="page-card">
  <div class="page-header">
    <span class="page-name">{_e(pname)}</span>
    <span class="badge" style="background:{status_color}">{p['status']}</span>
    <span class="pass-rate">{p.get('pass_rate',0)}% pass rate</span>
  </div>
  <div class="page-stats">
    <div class="stat"><span class="stat-num" style="color:#10b981">{p.get('best_passed',0)}</span><span class="stat-label">Passing</span></div>
    <div class="stat"><span class="stat-num" style="color:#3b82f6">{p.get('total_attempts',0)}</span><span class="stat-label">Test Runs</span></div>
    <div class="stat"><span class="stat-num" style="color:#f59e0b">{p.get('healing_attempts',0)}</span><span class="stat-label">Heal Cycles</span></div>
    <div class="stat"><span class="stat-num">{len(locators)}</span><span class="stat-label">Locators</span></div>
  </div>
  <h4>Test Run History</h4>
  <table class="rt"><thead><tr><th>Run</th><th>Passed</th><th>Failed</th><th>Skipped</th><th>Time</th></tr></thead>
  <tbody>{results_rows or '<tr><td colspan="5">No runs yet</td></tr>'}</tbody></table>
  <h4>Locator Registry (Top 10)</h4>
  <table class="rt"><thead><tr><th>Label</th><th>Locator</th><th>Score</th><th>Verified</th></tr></thead>
  <tbody>{loc_rows or '<tr><td colspan="4">No locators</td></tr>'}</tbody></table>
  {f'<h4>Healing Log</h4><table class="rt"><thead><tr><th>Attempt</th><th>Errors</th><th>Fixes</th><th>Time</th></tr></thead><tbody>{heal_rows}</tbody></table>' if heal_rows else ''}
  {code_section}
</div>"""
    return html


# ── CSS ───────────────────────────────────────────────────────────────────────

_CSS = """
:root{--bg:#0f172a;--surface:#1e293b;--surface2:#334155;--text:#f1f5f9;--muted:#94a3b8;--accent:#6366f1;--border:#334155;}
*{box-sizing:border-box;margin:0;padding:0;}
body{background:var(--bg);color:var(--text);font-family:'Segoe UI',system-ui,sans-serif;padding:2rem;line-height:1.5;}
a{color:var(--accent);}

/* ── Layout ── */
.report-header{text-align:center;margin-bottom:3rem;border-bottom:1px solid var(--border);padding-bottom:2rem;}
.report-header h1{font-size:2rem;color:var(--accent);}
.report-header p{color:var(--muted);margin-top:0.5rem;}
.section{margin-bottom:3rem;}
.section-title{font-size:1.25rem;font-weight:700;color:var(--text);margin-bottom:1.25rem;
  display:flex;align-items:center;gap:0.5rem;border-bottom:1px solid var(--border);padding-bottom:0.5rem;}

/* ── KPI Dashboard ── */
.dashboard{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:1rem;margin-bottom:3rem;}
.kpi{background:var(--surface);border-radius:12px;padding:1.25rem;text-align:center;border:1px solid var(--border);}
.kpi-num{font-size:2.2rem;font-weight:700;}
.kpi-label{color:var(--muted);font-size:0.8rem;margin-top:0.3rem;}
.health-bar{height:6px;background:var(--surface2);border-radius:3px;margin-top:0.5rem;overflow:hidden;}
.health-fill{height:100%;background:linear-gradient(90deg,#6366f1,#10b981);border-radius:3px;}

/* ── Badges ── */
.badge{padding:0.2rem 0.65rem;border-radius:9999px;font-size:0.75rem;font-weight:700;color:#fff;white-space:nowrap;}
.rc-badge{font-size:0.72rem;}
.new-badge{background:#6366f1;padding:0.15rem 0.5rem;border-radius:9999px;font-size:0.72rem;color:#fff;}
.hist-badge{background:#374151;padding:0.15rem 0.5rem;border-radius:9999px;font-size:0.72rem;color:var(--muted);}

/* ── Defect Cards ── */
.defect-card{background:var(--surface);border-radius:12px;padding:1.5rem;margin-bottom:1.5rem;
  border:1px solid var(--border);}
.defect-header{margin-bottom:1rem;}
.defect-id-row{display:flex;align-items:center;gap:0.6rem;flex-wrap:wrap;margin-bottom:0.5rem;}
.bug-id{font-family:monospace;font-weight:700;font-size:0.9rem;color:var(--muted);}
.defect-title{font-size:1.05rem;font-weight:600;margin-bottom:0.75rem;}

/* ── Confidence Bar ── */
.conf-bar-wrap{margin-bottom:0.5rem;}
.conf-label{font-size:0.8rem;font-weight:600;color:var(--muted);margin-bottom:0.2rem;}
.conf-bar{height:6px;background:var(--surface2);border-radius:3px;overflow:hidden;margin-bottom:0.2rem;}
.conf-fill{height:100%;border-radius:3px;transition:width 0.4s;}
.conf-breakdown{font-size:0.72rem;color:var(--muted);}

/* ── Evidence Grid ── */
.evidence-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:1rem;margin-bottom:1rem;}
.ev-source{background:var(--surface2);border-radius:8px;padding:0.9rem;}
.ev-source-label{font-size:0.78rem;font-weight:700;color:var(--muted);margin-bottom:0.3rem;}
.ev-score{font-size:1.4rem;font-weight:700;margin-bottom:0.5rem;}
.ev-list{list-style:none;font-size:0.8rem;color:var(--muted);}
.ev-list li{padding:0.1rem 0;}
.ev-error{color:#ef4444 !important;}
.ev-warn{color:#f59e0b !important;}
.ev-ok{color:#10b981 !important;}

/* ── Screenshot ── */
.shot-wrap{margin:1rem 0;text-align:center;}
.screenshot{max-width:100%;border-radius:8px;border:1px solid var(--border);max-height:300px;object-fit:contain;}

/* ── Defect details ── */
.defect-details{margin-top:0.75rem;font-size:0.85rem;}
.detail-row{padding:0.25rem 0;border-bottom:1px solid var(--border);}
.dl{font-weight:600;color:var(--muted);margin-right:0.5rem;}
.req-ok{color:#10b981;margin-top:0.5rem;font-size:0.82rem;}
.req-fail{color:#ef4444;margin-top:0.5rem;font-size:0.82rem;}
.fp-real{color:#10b981;margin-top:0.4rem;font-size:0.82rem;}
.fp-flaky{color:#f59e0b;margin-top:0.4rem;font-size:0.82rem;}
.sem-info{color:var(--muted);font-size:0.78rem;margin-top:0.5rem;background:var(--surface2);padding:0.4rem 0.6rem;border-radius:6px;}

/* ── Defect summary bar ── */
.defect-summary-bar,.sc-summary{display:flex;align-items:center;gap:1.5rem;
  background:var(--surface);padding:0.75rem 1rem;border-radius:8px;margin-bottom:1.25rem;
  font-size:0.9rem;flex-wrap:wrap;}
.ds-crit{color:#ef4444;font-weight:600;}
.ds-high{color:#f97316;font-weight:600;}
.ds-med{color:#eab308;font-weight:600;}
.ds-low{color:#22c55e;font-weight:600;}
.no-defects{background:#14532d;color:#86efac;padding:1rem 1.5rem;border-radius:8px;font-weight:600;}
.no-scenarios{color:var(--muted);font-style:italic;}

/* ── Scenario cards ── */
.sc-summary{display:flex;flex-direction:column;gap:0.6rem;background:var(--surface);
  padding:1rem 1.25rem;border-radius:10px;margin-bottom:1.5rem;}
.sc-summary-counts{display:flex;align-items:center;gap:1.5rem;flex-wrap:wrap;font-size:0.9rem;}
.sc-type-breakdown{display:flex;gap:0.5rem;flex-wrap:wrap;}
.type-chip{padding:0.2rem 0.6rem;border-radius:9999px;font-size:0.72rem;font-weight:600;color:#fff;}

.sc-card{background:var(--surface);border-radius:10px;margin-bottom:1rem;
  border:1px solid var(--border);overflow:hidden;}
.sc-card-header{display:flex;justify-content:space-between;align-items:center;
  padding:0.75rem 1rem;background:rgba(255,255,255,0.03);flex-wrap:wrap;gap:0.5rem;}
.sc-card-left{display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;}
.sc-card-right{display:flex;align-items:center;gap:0.5rem;}
.sc-num{color:var(--muted);font-size:0.78rem;font-weight:600;min-width:24px;}
.sc-type-badge,.sc-prio-badge{padding:0.15rem 0.5rem;border-radius:9999px;font-size:0.7rem;font-weight:700;color:#fff;white-space:nowrap;}
.sc-title{font-weight:600;font-size:0.95rem;}
.sc-result-badge{padding:0.2rem 0.65rem;border-radius:9999px;font-size:0.78rem;font-weight:700;color:#fff;white-space:nowrap;}
.sc-dur-label{color:var(--muted);font-size:0.78rem;}

.sc-card-body{padding:0.85rem 1rem;}
.sc-desc{color:var(--muted);font-size:0.85rem;margin-bottom:0.65rem;}
.sc-meta-row{display:flex;gap:1.5rem;margin-bottom:0.75rem;flex-wrap:wrap;}
.sc-meta-col{flex:1;min-width:200px;}
.sc-meta-label{font-size:0.72rem;font-weight:600;color:var(--muted);text-transform:uppercase;
  letter-spacing:0.05em;margin-bottom:0.2rem;}
.sc-meta-val{font-size:0.85rem;}
.field-chip{background:var(--surface2);border-radius:4px;padding:0.1rem 0.4rem;
  font-family:monospace;font-size:0.75rem;margin-right:0.3rem;}

.sc-data-details{margin-top:0.5rem;}
.sc-data-details summary{cursor:pointer;font-size:0.78rem;color:var(--muted);
  font-weight:600;padding:0.3rem 0;user-select:none;}
.td-table{width:100%;border-collapse:collapse;margin-top:0.4rem;font-size:0.8rem;}
.td-table tr{border-bottom:1px solid var(--border);}
.td-key{padding:0.25rem 0.5rem;color:var(--muted);font-weight:600;width:30%;vertical-align:top;}
.td-val{padding:0.25rem 0.5rem;}
.td-val code{background:var(--surface2);padding:0.1rem 0.3rem;border-radius:4px;
  font-size:0.75rem;word-break:break-all;}
.sc-error-box{background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.3);
  border-radius:6px;padding:0.5rem 0.75rem;margin-top:0.6rem;font-size:0.82rem;color:#f87171;}

/* ── Page cards ── */
.page-card{background:var(--surface);border-radius:12px;padding:1.5rem;margin-bottom:1.5rem;border:1px solid var(--border);}
.page-header{display:flex;align-items:center;gap:1rem;margin-bottom:1.25rem;flex-wrap:wrap;}
.page-name{font-size:1.1rem;font-weight:600;}
.pass-rate{color:var(--muted);margin-left:auto;}
.page-stats{display:grid;grid-template-columns:repeat(4,1fr);gap:1rem;margin-bottom:1.25rem;}
.stat{text-align:center;background:var(--surface2);padding:0.75rem;border-radius:8px;}
.stat-num{font-size:1.4rem;font-weight:700;display:block;}
.stat-label{font-size:0.72rem;color:var(--muted);}
.rt{width:100%;border-collapse:collapse;margin-bottom:1.25rem;font-size:0.85rem;}
.rt th,.rt td{padding:0.45rem 0.7rem;border-bottom:1px solid var(--border);text-align:left;}
.rt th{color:var(--muted);font-weight:500;font-size:0.78rem;}
.rt code{background:var(--surface2);padding:0.1rem 0.35rem;border-radius:4px;font-size:0.78rem;}
.code-section{background:var(--surface2);border-radius:8px;padding:1rem;margin-top:1rem;}
.code-section pre{overflow-x:auto;font-size:0.76rem;color:#a5f3fc;}
h4{color:var(--muted);font-size:0.8rem;text-transform:uppercase;letter-spacing:0.05em;margin-bottom:0.6rem;margin-top:1rem;}
code{font-family:'Consolas','Courier New',monospace;}
"""


# ── Main entry point ───────────────────────────────────────────────────────────

def run(session_id: str) -> str:
    """ReportAgent: generate enterprise HTML report → output/{session_id}/report.html"""
    emit(session_id, "agent_start", {
        "agent": "ReportAgent",
        "msg": "► ReportAgent: generating enterprise defect + scenario report…",
    })

    summary = db.get_session_summary(session_id)
    if not summary:
        emit(session_id, "error", {
            "agent": "ReportAgent",
            "msg": "✗ No session summary found — report generation failed",
        })
        return ""

    si      = summary["session"]
    pages   = summary["pages"]
    defects = db.get_defects(session_id)
    scenarios = db.get_scenario_results(session_id)

    # ── KPI counts ─────────────────────────────────────────────────────────────
    total_passed   = summary["total_passed"]
    total_tests    = summary["total_tests"]
    health_score   = summary["health_score"]
    n_critical     = sum(1 for d in defects if d.get("severity") == "Critical")
    n_high         = sum(1 for d in defects if d.get("severity") == "High")
    n_pages        = len(pages)
    n_validated    = sum(1 for p in pages if p.get("status") == "VALIDATED")
    n_scenarios    = len(scenarios)
    n_sc_pass      = sum(1 for s in scenarios if s.get("result","").upper() == "PASSED")

    dashboard = f"""
<div class="dashboard">
  <div class="kpi"><div class="kpi-num" style="color:#6366f1">{n_pages}</div><div class="kpi-label">Pages Tested</div></div>
  <div class="kpi"><div class="kpi-num" style="color:#10b981">{total_passed}</div><div class="kpi-label">Tests Passing</div></div>
  <div class="kpi"><div class="kpi-num" style="color:#94a3b8">{total_tests}</div><div class="kpi-label">Total Tests</div></div>
  <div class="kpi"><div class="kpi-num" style="color:#10b981">{n_scenarios}</div><div class="kpi-label">Scenarios Run</div></div>
  <div class="kpi"><div class="kpi-num" style="color:{'#10b981' if not defects else '#ef4444'}">{len(defects)}</div><div class="kpi-label">Defects Found</div></div>
  <div class="kpi"><div class="kpi-num" style="color:#ef4444">{n_critical}</div><div class="kpi-label">Critical Bugs</div></div>
  <div class="kpi"><div class="kpi-num" style="color:#f97316">{n_high}</div><div class="kpi-label">High Bugs</div></div>
  <div class="kpi">
    <div class="kpi-num" style="color:{'#10b981' if health_score>=80 else '#f59e0b'}">{health_score}%</div>
    <div class="kpi-label">Health Score</div>
    <div class="health-bar"><div class="health-fill" style="width:{health_score}%"></div></div>
  </div>
  <div class="kpi"><div class="kpi-num" style="color:#10b981">{n_validated}</div><div class="kpi-label">Validated Pages</div></div>
</div>"""

    page_cards_html   = _render_page_cards(session_id, pages)
    defects_html      = _render_defects_section(defects)
    scenarios_html    = _render_scenarios_section(scenarios)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Enterprise Automation Report — {_e(session_id)}</title>
<style>{_CSS}</style>
</head>
<body>

<div class="report-header">
  <h1>🤖 Enterprise UI Automation Report</h1>
  <p>Session: <strong>{_e(session_id)}</strong> &nbsp;|&nbsp;
     URL: <strong>{_e(si.get('start_url') or '')}</strong></p>
  <p>Generated: {_e((si.get('updated_at') or '')[:19])} &nbsp;|&nbsp;
     Status: <strong>{_e(si.get('status') or '')}</strong></p>
</div>

{dashboard}

<!-- ── Section 1: Defect Analysis ── -->
<div class="section">
  <div class="section-title">🐛 Defect Analysis
    <span style="font-size:0.85rem;color:var(--muted);font-weight:400;">
      &nbsp;— {len(defects)} defect{'s' if len(defects)!=1 else ''} detected across {n_pages} page{'s' if n_pages!=1 else ''}
    </span>
  </div>
  {defects_html}
</div>

<!-- ── Section 2: Test Scenarios ── -->
<div class="section">
  <div class="section-title">📋 Test Scenarios &amp; Results
    <span style="font-size:0.85rem;color:var(--muted);font-weight:400;">
      &nbsp;— {n_sc_pass}/{n_scenarios} passing
    </span>
  </div>
  {scenarios_html}
</div>

<!-- ── Section 3: Page Results ── -->
<div class="section">
  <div class="section-title">📄 Page-Level Results</div>
  {page_cards_html}
</div>

</body>
</html>"""

    report_path = (Path(_BACKEND) / f"output/{session_id}/report.html").resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(html, encoding="utf-8")

    terminal_log(session_id, "ReportAgent",
                 f"  ✓ Report written → {report_path}  "
                 f"({len(defects)} defects | {n_scenarios} scenarios)",
                 level="SUCCESS")
    emit(session_id, "report_done", {
        "agent": "ReportAgent",
        "msg": (f"✓ Enterprise report saved → output/{session_id}/report.html  "
                f"| {len(defects)} defects | {n_sc_pass}/{n_scenarios} scenarios passing"),
        "report_path": str(report_path),
        "defect_count": len(defects),
        "scenario_count": n_scenarios,
    })
    return str(report_path)
