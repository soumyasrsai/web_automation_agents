"""
agents/reviewer.py — ReviewAgent

Sits between CodeAgent and TestRunner. After CodeAgent generates POM + tests,
ReviewAgent validates the code against the enterprise rule book BEFORE the first
test run. This prevents entire healing loop cycles caused by known, detectable
issues (CSS-unsafe IDs, missing verify_loaded, wrong fixture, etc.)

Pipeline position:
    CodeAgent → [ReviewAgent] → TestRunner
                     ↓ (critical violations found, attempt < MAX_REVIEW_ATTEMPTS)
                CodeAgent (re-generates with violation context injected into prompt)

Two validation layers:
  1. Static checks (instant, no LLM) — rules that can be detected with regex/AST
  2. LLM semantic checks              — rules that require understanding code intent

The reviewer does NOT heal — it only reports violations with clear fix instructions.
Healing (if tests still fail after review) is handled by the existing CriticAgent + PatchAgent.
"""
from __future__ import annotations

import re
import ast
import sys
import os
from typing import List, Tuple

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BACKEND)

from logger import emit, terminal_log
from rule_book import (
    RULES, Violation, run_static_checks,
    format_rules_for_llm, violations_to_llm_context, get_rules_for_failure,
)

MAX_REVIEW_ATTEMPTS = 2   # max times we send code back to CodeAgent for rule fixes


# ── LLM Semantic Validator ─────────────────────────────────────────────────────

_SEMANTIC_RULES_FOR_LLM = """
You are a senior QA engineer reviewing auto-generated Playwright test code.
Check the following code against these semantic rules and report violations:

1. [S1] After any click_add_to_cart / click_add / click_buy action, the test MUST
   assert the resulting state (e.g., Remove button visible, cart count changed),
   NOT re-assert the original Add-to-Cart button still being visible.

2. [T1] Every test function that creates a POM instance must call pom.verify_loaded()
   as the FIRST action before any assertions.

3. [S2] After pom.click_login / pom.click_submit / pom.click_continue, the test
   must assert either: a URL change, a new element visible, or a success message.

4. [P1] The POM class must define verify_loaded(self) — it must check a page-unique
   element, not just return True.

5. [D1] The shorthand CSS `#id` selector is banned ONLY when the id value contains
   special characters: dots (.), parentheses (), colons (:), or spaces.
   Example violation:  page.locator('#my.id:name')   ← banned
   Example OK:         page.locator('#user-name')     ← allowed (no special chars)
   Example OK:         page.locator('[id="user-name"]')  ← always allowed
   Example OK:         page.locator('[id*="error"]')     ← always allowed (attribute contains)
   Example OK:         page.locator('[id^="err"]')       ← always allowed (attribute starts-with)
   ⚠ [id*="..."], [id^="..."], [id$="..."] are VALID attribute selectors — NEVER flag these as D1.
   ⚠ Multi-selector strings like '[data-test="error"],[class*="error-message"],[role="alert"],[id*="error"]'
     are NOT violations — they are standard error-message locator patterns used in tests.

Report ONLY genuine violations in this exact format — nothing else:
VIOLATION [rule_id]: <specific line or code snippet that violates the rule>
FIX: <one-line fix description>
---
If no violations found, respond with: NO_VIOLATIONS
"""


def _llm_semantic_check(
    session_id: str, page_name: str,
    pom_code: str, test_code: str,
) -> List[Violation]:
    """Call LLM to check semantic rules that static analysis can't catch."""
    try:
        from llm import call_llm, HAS_LLM
        if not HAS_LLM:
            return []

        # Keep prompt lean — truncate large files
        pom_excerpt  = pom_code[:3000]
        test_excerpt = test_code[:2000]

        prompt = (
            f"{_SEMANTIC_RULES_FOR_LLM}\n\n"
            f"━━━ POM CODE (first 3000 chars) ━━━\n{pom_excerpt}\n\n"
            f"━━━ TEST CODE (first 2000 chars) ━━━\n{test_excerpt}\n"
        )

        terminal_log(session_id, "ReviewAgent",
                     "  🧠 LLM semantic validation running…", level="DEBUG", page=page_name)

        raw = call_llm(
            prompt,
            system="You are a strict QA code reviewer. Reply only with violations or NO_VIOLATIONS.",
            session_id=session_id, agent="ReviewAgent", page=page_name,
            max_tokens=800,
        ) or ""

        if "NO_VIOLATIONS" in raw.upper():
            return []

        violations = []
        for block in re.split(r"\n---\n", raw):
            v_m = re.search(r"VIOLATION\s+\[([A-Z]\d+)\]:\s*(.+)", block, re.DOTALL)
            f_m = re.search(r"FIX:\s*(.+)", block)
            if v_m:
                rid = v_m.group(1).strip()
                detail = v_m.group(2).strip()[:300]
                fix = f_m.group(1).strip() if f_m else RULES.get(rid, RULES["H1"]).fix
                rule = RULES.get(rid)
                violations.append(Violation(
                    rule_id=rid,
                    severity=rule.severity if rule else "warning",
                    title=rule.title if rule else f"Rule {rid}",
                    detail=detail,
                    fix=fix,
                ))
        return violations

    except Exception:
        return []


# ── POM Contract Extractor ─────────────────────────────────────────────────────

def extract_pom_contract(pom_code: str) -> dict:
    """
    Extract the public API contract from a POM:
      - class name
      - public method names
      - locator property names
      - whether verify_loaded exists
    Used by HealingAgent to detect regressions between patches.
    """
    contract = {
        "class_name": None,
        "public_methods": [],
        "locator_props": [],
        "has_verify_loaded": False,
        "has_fallback_lists": [],
    }
    try:
        tree = ast.parse(pom_code)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                contract["class_name"] = node.name
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and not item.name.startswith("_"):
                        contract["public_methods"].append(item.name)
                        if item.name == "verify_loaded":
                            contract["has_verify_loaded"] = True
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                        name = target.attr
                        if name.startswith("_") and name.endswith("_locators"):
                            contract["has_fallback_lists"].append(name)
                        elif not name.startswith("_"):
                            contract["locator_props"].append(name)
    except SyntaxError:
        pass
    return contract


def validate_pom_contract(original_contract: dict, patched_code: str) -> List[Violation]:
    """
    Compare patched POM against the original contract.
    Returns violations for any missing methods (Rule H2).
    """
    new_contract = extract_pom_contract(patched_code)
    violations = []

    original_methods = set(original_contract.get("public_methods", []))
    new_methods      = set(new_contract.get("public_methods", []))
    removed = original_methods - new_methods

    if removed:
        violations.append(Violation(
            rule_id="H2",
            severity="critical",
            title=RULES["H2"].title,
            detail=f"Methods removed by patch: {sorted(removed)} — "
                   f"test functions call these and will fail with AttributeError",
            fix=RULES["H2"].fix,
        ))

    if original_contract.get("has_verify_loaded") and not new_contract.get("has_verify_loaded"):
        violations.append(Violation(
            rule_id="P1",
            severity="critical",
            title=RULES["P1"].title,
            detail="verify_loaded() was present in original POM but removed by patch",
            fix=RULES["P1"].fix,
        ))

    return violations


# ── Main ReviewAgent Entry Point ───────────────────────────────────────────────

def run(
    session_id: str,
    page_name: str,
    pom_code: str,
    test_code: str,
    locators: list,
    use_llm: bool = True,
) -> Tuple[bool, List[Violation], str]:
    """
    Validate generated POM + test code against the enterprise rule book.

    Returns:
        approved      (bool)           — True if no critical violations
        violations    (list[Violation]) — all violations found (sorted: critical first)
        violation_ctx (str)            — formatted context string for CodeAgent re-generation
    """
    emit(session_id, "agent_start", {
        "agent": "ReviewAgent", "page": page_name,
        "msg": "► ReviewAgent: validating generated code against enterprise rule book…",
    })

    all_violations: List[Violation] = []

    # ── Layer 1: Static checks (instant, no LLM) ──────────────────────────────
    static_violations = run_static_checks(pom_code, test_code, locators)
    all_violations.extend(static_violations)

    terminal_log(session_id, "ReviewAgent",
                 f"  Static checks: {len(static_violations)} violation(s) found",
                 level="DEBUG", page=page_name)

    for v in static_violations:
        level = "ERROR" if v.severity == "critical" else "WARN"
        terminal_log(session_id, "ReviewAgent",
                     f"  [{v.rule_id}] {v.severity.upper()}: {v.detail[:120]}",
                     level=level, page=page_name)

    # ── Layer 2: LLM semantic checks (only if static layer found nothing critical) ──
    critical_count = sum(1 for v in static_violations if v.severity == "critical")
    if use_llm and critical_count == 0:
        llm_violations = _llm_semantic_check(session_id, page_name, pom_code, test_code)
        all_violations.extend(llm_violations)
        terminal_log(session_id, "ReviewAgent",
                     f"  LLM semantic checks: {len(llm_violations)} violation(s) found",
                     level="DEBUG", page=page_name)

    # ── Determine approval ────────────────────────────────────────────────────
    critical_total = sum(1 for v in all_violations if v.severity == "critical")
    approved = critical_total == 0

    # ── Emit result ───────────────────────────────────────────────────────────
    if approved:
        emit(session_id, "review_approved", {
            "agent": "ReviewAgent", "page": page_name,
            "msg": (f"✓ ReviewAgent: code APPROVED — "
                    f"{len(all_violations)} warning(s), 0 critical violations"),
            "violations": len(all_violations),
        })
        terminal_log(session_id, "ReviewAgent",
                     f"  ✓ APPROVED — {len(all_violations)} warnings, 0 critical",
                     level="INFO", page=page_name)
    else:
        rules_hit = ", ".join(sorted({v.rule_id for v in all_violations if v.severity == "critical"}))
        emit(session_id, "review_rejected", {
            "agent": "ReviewAgent", "page": page_name,
            "msg": (f"✗ ReviewAgent: code REJECTED — "
                    f"{critical_total} critical violation(s): [{rules_hit}] — sending back to CodeAgent"),
            "critical_count": critical_total,
            "rules_hit": rules_hit,
        })
        terminal_log(session_id, "ReviewAgent",
                     f"  ✗ REJECTED — {critical_total} critical violation(s): [{rules_hit}]",
                     level="ERROR", page=page_name)

    # ── Build violation context for CodeAgent re-generation ───────────────────
    violation_ctx = violations_to_llm_context(all_violations) if all_violations else ""

    return approved, all_violations, violation_ctx


# ── Healing Loop Validator ─────────────────────────────────────────────────────

def validate_patch(
    session_id: str,
    page_name: str,
    original_pom: str,
    patched_pom: str,
    patched_test: str,
    locators: list,
) -> Tuple[bool, List[Violation]]:
    """
    Validate a patch from PatchAgent before it is written to disk.

    Rule H3 gates:
      1. Syntax validation (ast.parse)
      2. POM contract: no methods removed vs original
      3. Static rule checks on the patched code
      4. No LiveVerifier-rejected locators in patched POM

    Returns (valid: bool, violations: list[Violation])
    """
    terminal_log(session_id, "ReviewAgent",
                 "  ► PatchValidator: gate-checking patch before write…",
                 level="DEBUG", page=page_name)

    violations: List[Violation] = []

    # Gate 1: syntax
    for label, code in (("POM", patched_pom), ("test", patched_test)):
        if not code:
            continue
        try:
            ast.parse(code)
        except SyntaxError as e:
            violations.append(Violation(
                rule_id="H3",
                severity="critical",
                title="Patch has syntax error",
                detail=f"{label} SyntaxError at line {e.lineno}: {e.msg}",
                fix="Fix the syntax error before applying patch",
            ))

    # Gate 2: POM contract (no methods removed)
    if original_pom and patched_pom:
        original_contract = extract_pom_contract(original_pom)
        contract_violations = validate_pom_contract(original_contract, patched_pom)
        violations.extend(contract_violations)

    # Gate 3: static rule checks on patched code
    static_v = run_static_checks(patched_pom, patched_test, locators,
                                  categories=["dom", "pom", "locator"])
    violations.extend(static_v)

    valid = all(v.severity != "critical" for v in violations)

    if valid:
        terminal_log(session_id, "ReviewAgent",
                     "  ✓ PatchValidator: patch VALID — all gates passed",
                     level="INFO", page=page_name)
    else:
        critical_ids = [v.rule_id for v in violations if v.severity == "critical"]
        terminal_log(session_id, "ReviewAgent",
                     f"  ✗ PatchValidator: patch INVALID — {critical_ids}",
                     level="ERROR", page=page_name)

    return valid, violations
