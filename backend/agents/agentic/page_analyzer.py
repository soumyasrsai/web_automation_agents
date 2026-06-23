"""
agents/agentic/page_analyzer.py — Page Understanding Agent

Captures comprehensive semantic understanding of the current browser page:
  - DOM: buttons, inputs, headings, messages, links, element count
  - Accessibility tree: roles, names, landmarks, alerts, aria-invalid
  - Screenshot for visual evidence
  - Page-type classification: login | register | dashboard | form | error | generic

Used by:
  Planner      — to understand what elements exist before generating steps
  Executor     — to locate elements during step execution
  Orchestrator — after each action to observe new page state
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Dict

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _BACKEND)

from logger import terminal_log

_DOM_JS = """() => {
    const vis = el => {
        const r = el.getBoundingClientRect();
        const s = window.getComputedStyle(el);
        return r.width > 0 && r.height > 0
            && s.display !== 'none' && s.visibility !== 'hidden'
            && parseFloat(s.opacity || '1') > 0.05;
    };
    const txt = el => (el.textContent || '').trim().replace(/\\s+/g,' ').slice(0,80);
    const attr = (el, a) => el.getAttribute(a) || '';

    // ── Iframes ──
    const iframes = [...document.querySelectorAll('iframe,frame')].slice(0,8).map(f => ({
        id:    f.id || '',
        name:  f.name || '',
        src:   (f.src || '').slice(0,80),
        title: attr(f,'title'),
        selector: f.id ? '#'+f.id : f.name ? 'iframe[name="'+f.name+'"]' : 'iframe',
    }));

    // ── File inputs ──
    const fileInputs = [...document.querySelectorAll('input[type=file]')]
        .slice(0,5).map(f => ({
            id:   f.id || '',
            name: f.name || '',
            multiple: f.multiple || false,
            accept: attr(f,'accept'),
        }));

    // ── Checkboxes & radios ──
    const checkboxes = [...document.querySelectorAll('input[type=checkbox],input[type=radio]')]
        .filter(vis).slice(0,20).map(c => {
            const lbl = document.querySelector('label[for="'+c.id+'"]');
            return {
                id:      c.id || '',
                name:    c.name || '',
                type:    c.type,
                checked: c.checked,
                label:   lbl ? txt(lbl) : (c.getAttribute('aria-label') || ''),
                value:   c.value || '',
            };
        });

    // ── Tables ──
    const tables = [...document.querySelectorAll(
        'table,[role=grid],[role=table],[class*=ag-grid],[class*=rt-table]')]
        .slice(0,3).map(t => {
            const headers = [...t.querySelectorAll('th,[role=columnheader]')]
                .slice(0,10).map(h => txt(h)).filter(Boolean);
            const rowCount = t.querySelectorAll('tr,[role=row]').length;
            const hasPages = !!t.closest('[class*=dataTables],[class*=pagination]') ||
                             !!document.querySelector('.pagination,.dataTables_paginate');
            return { headers, rowCount, paginated: hasPages };
        });

    // ── Date pickers ──
    const datePickers = [...document.querySelectorAll(
        'input[type=date],input[type=datetime-local],input[type=month],'
        +'[class*=datepicker],[class*=DatePicker],[class*=date-picker],'
        +'[class*=flatpickr],[class*=react-datepicker__input]')]
        .filter(vis).slice(0,5).map(d => ({
            id:          d.id || '',
            type:        attr(d,'type') || d.tagName.toLowerCase(),
            placeholder: attr(d,'placeholder'),
        }));

    // ── Custom dropdowns (non-native select) ──
    const customDropdowns = [...document.querySelectorAll(
        '[class*=select__control],[class*=Select-control],'
        +'[class*=chosen-container],[class*=dropdown-toggle]:not(button),'
        +'[role=combobox],[class*=select2-container]')]
        .filter(vis).slice(0,8).map(d => ({
            id:    d.id || '',
            label: txt(d).slice(0,40),
        }));

    // ── Download links ──
    const downloads = [...document.querySelectorAll('a[download],a[href$=".pdf"],[href$=".xlsx"],[href$=".csv"]')]
        .slice(0,5).map(a => ({ text: txt(a), href: (a.href||'').slice(0,80) }));

    // ── Alert/dialog indicators ──
    const pendingAlerts = !!(window.__hasPendingDialog);  // Playwright sets this

    // ── Drag-and-drop zones ──
    const dropZones = [...document.querySelectorAll(
        '[class*=droppable],[class*=drop-zone],[class*=dropzone],'
        +'[ondrop],[ondragover]')].filter(vis).length;

    return {
        title:           document.title,
        url:             location.href,
        element_count:   document.querySelectorAll('*').length,
        visible_text:    (document.body.innerText||'').replace(/\\s+/g,' ').slice(0,1500),
        buttons: [...document.querySelectorAll(
            'button,[role=button],[type=submit],[type=button],input[type=submit],input[type=button]')]
            .slice(0,25).map(el => ({
                text:      txt(el),
                visible:   vis(el),
                id:        el.id || '',
                disabled:  el.disabled || attr(el,'aria-disabled') === 'true',
                ariaLabel: attr(el,'aria-label'),
            })),
        inputs: [...document.querySelectorAll('input,textarea,select')]
            .filter(el => {
                const t = (el.type || '').toLowerCase();
                if (['hidden','submit','reset','button','image'].includes(t)) return false;
                return vis(el);
            })
            .slice(0,20).map(el => ({
                name:        el.name || el.id || attr(el,'aria-label') || el.placeholder || '',
                type:        el.type || el.tagName.toLowerCase(),
                placeholder: el.placeholder || '',
                id:          el.id || '',
                visible:     true,
                required:    el.required,
                value:       el.type === 'password' ? '' : (el.value || '').slice(0,40),
            })),
        headings: [...document.querySelectorAll('h1,h2,h3,[role=heading]')]
            .slice(0,8).map(el => txt(el)).filter(Boolean),
        messages: [...document.querySelectorAll(
            '[role=alert],[class*=error],[class*=toast],[class*=notification],'
            +'[class*=success],[class*=message],[class*=banner]')]
            .slice(0,8).map(el => txt(el)).filter(Boolean),
        links:   [...document.querySelectorAll('a[href]')]
            .slice(0,15).map(el => ({text:txt(el), href:el.href.slice(0,100)})),
        selects: [...document.querySelectorAll('select')]
            .slice(0,5).map(el => ({
                name:    el.name || el.id || '',
                options: [...el.options].map(o => o.text).slice(0,10),
            })),
        forms:          document.querySelectorAll('form').length,
        iframes:        iframes,
        file_inputs:    fileInputs,
        checkboxes:     checkboxes,
        tables:         tables,
        date_pickers:   datePickers,
        custom_dropdowns: customDropdowns,
        downloads:      downloads,
        drop_zones:     dropZones,
        pending_alerts: pendingAlerts,
    };
}"""

_MODAL_JS = """() => {
    const vis = el => {
        const r = el.getBoundingClientRect();
        const s = window.getComputedStyle(el);
        return r.width > 0 && r.height > 0
            && s.display !== 'none' && s.visibility !== 'hidden'
            && parseFloat(s.opacity || '1') > 0.05;
    };
    const txt = el => (el.textContent || '').trim().replace(/\\s+/g,' ').slice(0,80);
    // Check common modal/dialog selectors in priority order
    const candidates = [
        document.querySelector('.modal.show .modal-content'),
        document.querySelector('.modal.show'),
        document.querySelector('[aria-modal="true"]'),
        document.querySelector('[role="dialog"]'),
        document.querySelector('.modal-content'),
        document.querySelector('[class*="modal"]:not(body)'),
        document.querySelector('[class*="dialog"]:not(body)'),
        document.querySelector('[class*="popup"]:not(body)'),
        document.querySelector('[class*="overlay"]:not(body)'),
    ];
    const modal = candidates.find(el => el && vis(el)) || null;
    if (!modal) return { modal_active: false, modal_inputs: [], modal_title: '', modal_buttons: [] };
    const mInputs = [...modal.querySelectorAll('input,textarea,select')]
        .filter(el => {
            const t = (el.type || '').toLowerCase();
            return !['hidden','submit','reset','button','image'].includes(t) && vis(el);
        })
        .slice(0, 20)
        .map(el => ({
            name:        el.name || el.id || el.getAttribute('aria-label') || el.placeholder || '',
            type:        el.type || el.tagName.toLowerCase(),
            placeholder: el.placeholder || '',
            id:          el.id || '',
            visible:     true,
            required:    el.required || false,
            value:       el.type === 'password' ? '' : (el.value || '').slice(0,40),
        }));
    const mBtns = [...modal.querySelectorAll('button,[role=button],[type=submit]')]
        .filter(vis).slice(0,10)
        .map(el => ({ text: txt(el), id: el.id || '', visible: true }));
    const titleEl = modal.querySelector('h1,h2,h3,.modal-title,[class*="title"],[class*="header"]');
    return {
        modal_active:  true,
        modal_inputs:  mInputs,
        modal_buttons: mBtns,
        modal_title:   titleEl ? txt(titleEl) : '',
    };
}"""

_A11Y_JS = """() => {
    const alerts    = [...document.querySelectorAll('[role=alert],[role=status],[aria-live]')]
        .map(el => (el.textContent||'').trim()).filter(Boolean).slice(0,8);
    const landmarks = [...document.querySelectorAll(
        '[role=main],[role=navigation],[role=banner],[role=form],[role=search],[role=complementary]')]
        .map(el => el.getAttribute('role')).filter(Boolean);
    const errors    = [...document.querySelectorAll('[aria-invalid=true],[aria-errormessage]')]
        .map(el => (el.textContent || el.getAttribute('aria-errormessage') || '').trim())
        .filter(Boolean).slice(0,5);
    const focusable = document.querySelectorAll(
        'button:not([disabled]),input:not([disabled]),a[href],[tabindex]:not([tabindex="-1"])').length;
    const busy      = document.querySelectorAll('[aria-busy=true]').length;
    return { alerts, landmarks, errors, focusable_elements: focusable, aria_busy: busy };
}"""


def analyze(
    page: Any,
    session_id: str,
    page_name: str,
    take_screenshot: bool = True,
) -> Dict:
    """
    Capture comprehensive page understanding from a live Playwright page.

    Returns:
        {
          "dom":            {...},   — buttons, inputs, headings, text, etc.
          "accessibility":  {...},   — alerts, landmarks, errors, aria state
          "screenshot_path": str,
          "page_type":      str,    — classified page type
        }
    """
    # ── DOM capture ────────────────────────────────────────────────────────
    dom: Dict = {}
    try:
        dom = page.evaluate(_DOM_JS)
    except Exception as e:
        dom = {
            "title": "", "url": "", "element_count": 0, "visible_text": "",
            "buttons": [], "inputs": [], "headings": [], "messages": [],
            "links": [], "selects": [], "forms": 0,
        }
        terminal_log(session_id, "PageAnalyzer",
                     f"  DOM eval error: {e}", level="WARN", page=page_name)

    # ── Accessibility capture ──────────────────────────────────────────────
    acc: Dict = {"alerts": [], "landmarks": [], "errors": [],
                 "focusable_elements": 0, "aria_busy": 0,
                 "ax_role": "", "ax_name": "", "ax_children": 0}
    try:
        acc_js = page.evaluate(_A11Y_JS)
        acc.update(acc_js)
    except Exception:
        pass
    try:
        ax = page.accessibility.snapshot() or {}
        acc["ax_role"]     = ax.get("role", "")
        acc["ax_name"]     = ax.get("name", "")
        acc["ax_children"] = len(ax.get("children", []))
    except Exception:
        pass

    # ── Screenshot ─────────────────────────────────────────────────────────
    screenshot_path = ""
    if take_screenshot:
        out_dir = (Path(_BACKEND) / f"output/{session_id}/{page_name}/screenshots")
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            sp = str(out_dir / f"agent_{int(time.time() * 1000)}.png")
            page.screenshot(path=sp, full_page=False)
            screenshot_path = sp
        except Exception:
            pass

    # ── Modal detection ────────────────────────────────────────────────────
    modal_info: Dict = {"modal_active": False, "modal_inputs": [],
                        "modal_buttons": [], "modal_title": ""}
    try:
        modal_info = page.evaluate(_MODAL_JS)
    except Exception:
        pass

    # When a modal is active, prepend its inputs to dom["inputs"] so executor
    # finds modal fields first via IDF scoring.
    if modal_info.get("modal_active") and modal_info.get("modal_inputs"):
        existing_ids = {i.get("id") for i in modal_info["modal_inputs"] if i.get("id")}
        non_modal = [i for i in dom.get("inputs", [])
                     if not (i.get("id") and i["id"] in existing_ids)]
        dom["inputs"] = modal_info["modal_inputs"] + non_modal

        # Merge modal buttons at the front too
        if modal_info.get("modal_buttons"):
            existing_btn_ids = {b.get("id") for b in modal_info["modal_buttons"] if b.get("id")}
            non_modal_btns = [b for b in dom.get("buttons", [])
                              if not (b.get("id") and b["id"] in existing_btn_ids)]
            dom["buttons"] = modal_info["modal_buttons"] + non_modal_btns

    # ── Classification ─────────────────────────────────────────────────────
    page_type = _classify(dom, acc)

    # Override page type when a modal is active
    if modal_info.get("modal_active"):
        page_type = "modal_page"

    ec          = dom.get("element_count", 0)
    n_iframes   = len(dom.get("iframes", []))
    n_tables    = len(dom.get("tables", []))
    n_files     = len(dom.get("file_inputs", []))
    n_checks    = len(dom.get("checkboxes", []))
    n_datepkrs  = len(dom.get("date_pickers", []))
    modal_note  = f" | MODAL:{modal_info['modal_title'][:20]!r}" if modal_info.get("modal_active") else ""
    extra_note  = "".join([
        f" | {n_iframes}iframe" if n_iframes else "",
        f" | {n_tables}table"  if n_tables else "",
        f" | {n_files}file"    if n_files  else "",
        f" | {n_checks}chk"    if n_checks else "",
        f" | {n_datepkrs}dp"   if n_datepkrs else "",
    ])
    terminal_log(session_id, "PageAnalyzer",
                 f"  Page: {page_type} | {ec} el | "
                 f"{len(dom.get('inputs',[]))} inputs | "
                 f"{len([b for b in dom.get('buttons',[]) if b.get('visible')])} btns"
                 f"{extra_note}{modal_note}",
                 level="INFO", page=page_name)

    return {
        "dom":              dom,
        "accessibility":    acc,
        "screenshot_path":  screenshot_path,
        "page_type":        page_type,
        # Modal
        "modal_active":     modal_info.get("modal_active", False),
        "modal_title":      modal_info.get("modal_title", ""),
        "modal_inputs":     modal_info.get("modal_inputs", []),
        "modal_buttons":    modal_info.get("modal_buttons", []),
        # Rich element catalog
        "iframes":          dom.get("iframes", []),
        "file_inputs":      dom.get("file_inputs", []),
        "checkboxes":       dom.get("checkboxes", []),
        "tables":           dom.get("tables", []),
        "date_pickers":     dom.get("date_pickers", []),
        "custom_dropdowns": dom.get("custom_dropdowns", []),
        "drop_zones":       dom.get("drop_zones", 0),
    }


def _classify(dom: dict, acc: dict) -> str:
    """
    Heuristic page-type classification.
    Covers all major page patterns encountered across automation practice sites
    and real enterprise applications.
    """
    headings  = [h.lower() for h in dom.get("headings", [])]
    title     = dom.get("title", "").lower()
    text      = (dom.get("visible_text", "") or "").lower()[:600]
    inputs    = dom.get("inputs", [])
    n_inputs  = len(inputs)
    has_pwd   = any(i.get("type") == "password" for i in inputs)
    has_table = bool(dom.get("tables"))
    has_file  = bool(dom.get("file_inputs"))
    has_iframe= bool(dom.get("iframes"))
    n_checks  = len(dom.get("checkboxes", []))

    def _in(kws, *sources):
        return any(k in s for k in kws for s in sources if s)

    heading_text = " ".join(headings)

    if _in(("404", "not found", "forbidden", "access denied", "403", "401"), title):
        return "error_page"
    if _in(("something went wrong", "oops", "internal server error", "500"), title, heading_text):
        return "error_page"
    if has_pwd and n_inputs <= 3 and not _in(("register","signup","sign up","create account"), title, heading_text, text[:200]):
        return "login_page"
    if has_pwd and n_inputs > 3:
        return "register_page"
    if _in(("two-factor","2fa","otp","verification code","one-time"), title, heading_text, text[:200]):
        return "otp_page"
    if _in(("forgot password","reset password","recover"), title, heading_text):
        return "password_reset_page"
    if _in(("dashboard","overview","welcome back","home page"), title, heading_text):
        return "dashboard_page"
    if _in(("checkout","payment","billing","order confirm","place order"), title, heading_text):
        return "checkout_page"
    if _in(("shopping cart","your cart","basket","cart ("), title, heading_text):
        return "cart_page"
    if _in(("order detail","order history","my orders"), title, heading_text):
        return "order_page"
    if _in(("profile","my account","account settings","preferences"), title, heading_text):
        return "profile_page"
    if _in(("book store","book list","book detail"), title, heading_text):
        return "bookstore_page"
    if has_iframe:
        return "frame_page"
    if has_table and not n_inputs:
        return "table_page"
    if has_table and n_inputs:
        return "table_form_page"
    if has_file:
        return "upload_page"
    if n_checks >= 3:
        return "form_page"        # checkbox-heavy form (e.g. practice form)
    if n_inputs >= 3:
        return "form_page"
    if n_inputs >= 1:
        return "form_page"
    if _in(("alert","dialog","confirm","popup"), title, heading_text):
        return "alert_page"
    if _in(("widget","slider","accordion","tab","autocomplete","tooltip"), title, heading_text):
        return "widget_page"
    if _in(("drag","drop","sortable","resizable","droppable"), title, heading_text):
        return "interaction_page"
    return "generic_page"
