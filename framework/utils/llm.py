"""
Multi-provider LLM client: Anthropic · Groq · Gemini
Provider is selected by LLM_PROVIDER env var (default: anthropic).
Model is selected by LLM_MODEL env var (provider-specific default if unset).
"""
from __future__ import annotations
import asyncio
import base64
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from framework.utils.logger import get_logger

log = get_logger("agentui.llm")

# .env is never guaranteed to be loaded by the process entry point (API server,
# queue worker subprocess, demo script, ...) — load it here so LLM_PROVIDER /
# GROQ_API_KEY / etc. are always available no matter who imports this module.
# Without this, os.getenv("LLM_PROVIDER") silently returns None, _provider()
# falls back to "anthropic", and every call fails with the SDK's
# "Could not resolve authentication method" error even though .env has the
# correct provider/key configured.
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except Exception:
    pass

# ── Provider constants ────────────────────────────────────────────────────────
PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_GROQ      = "groq"
PROVIDER_GEMINI    = "gemini"

DEFAULT_MODELS = {
    PROVIDER_ANTHROPIC: "claude-sonnet-4-6",
    PROVIDER_GROQ:      "llama-3.3-70b-versatile",
    PROVIDER_GEMINI:    "gemini-2.0-flash-exp",
}

# Groq models that support vision (images).
# llama-3.2-90b-vision-preview was decommissioned — removed to prevent 400 errors.
GROQ_VISION_MODELS = {
    "llama-3.2-11b-vision-preview",
    "meta-llama/llama-4-scout-17b-16e-instruct",
}

# The exact action verbs each agent's dispatch table accepts (see
# framework/orchestrator/nodes/executor.py and framework/agents/*_agent.py).
# Planner LLMs (especially smaller/faster ones like Groq's Llama models) will
# otherwise invent plausible-sounding synonyms — "launch" for "navigate",
# "input_text" for "type"/"fill", "wait_for_element" for "wait" — that the
# executor doesn't recognize. An unrecognized action silently no-ops (the
# agent returns success=False, which used to be swallowed for non-element
# actions), so the browser never actually navigates/types/waits even though
# the step is logged as done. Pinning the exact vocabulary in the prompt is
# the primary defense; executor.py also normalizes a few common synonyms and
# now raises on ANY action failure as a second line of defense.
_ACTION_VOCAB: Dict[str, str] = {
    "browser": "navigate, click, type, fill, select, check, hover, scroll, wait, extract, "
               "extract_table, extract_table_all_pages, screenshot, upload, download, js, "
               "assert_text, go_back, go_forward, refresh, oauth_login, switch_to_new_tab, "
               "switch_to_newest_tab, close_extra_tabs, open_in_child_tab, return_to_parent_tab, "
               "click_all, for_each_link. "
               "click_all: clicks EVERY element on the current page matching target — use for "
               "bulk IN-PAGE button/checkbox actions where NO new tab or page navigation happens "
               "(e.g. 'Add to cart' buttons across a product list, selecting all checkboxes). "
               "target = a plain-English description of the repeated button/element "
               "(e.g. 'Add to cart button', 'select all checkbox'); value = optional item count. "
               "NEVER use for_each_link for in-page button clicks — it opens child tabs. "
               "for_each_link is ONLY for NAVIGATION LINKS that open a new page/tab per item "
               "(e.g. clicking each search result to open its detail page). "
               "for_each_link: target = plain-English description of the repeating links "
               "(the framework resolves it to a real selector at runtime). value must be a JSON "
               "object string: {\"loop_goal\": \"<what to do on each child page>\", "
               "\"max_iterations\": <int>, \"data_key\": \"<key to store all results under>\"}",
    "desktop": "click, double_click, right_click, type, set_text, get_text, select, check, "
               "scroll, drag, hotkey, screenshot, focus, wait, launch, close, maximize, minimize",
    "sap": "navigate, click, type, fill, select, get_text, press_key, read_status, read_table, "
           "f4_help, post, save, back, enter, f1, close_popup",
    "excel": "read_range, write_range, write_table, read_cell, write_cell, append_row, "
              "get_last_row, filter, sort, run_macro, save, export_pdf, add_sheet, delete_sheet, "
              "rename_sheet, get_sheets, protect_sheet, format_cell",
    "google_sheets": "write_table, append_row, read_range, write_range, get_sheets, add_sheet, clear, "
                      "export_local. export_local snapshots a worksheet to a local .xlsx file (value = "
                      "optional output path) — use it if the goal also requires the export to end up in "
                      "a local Downloads folder or run archive, since a Sheet has no filesystem path of its own.",
    "email": "read, send, reply, forward, move, delete, mark_read, get_otp, list_folders, "
             "search, download_attachments",
    "pdf": "extract_text, extract_tables, extract_fields_llm",
    "database": "query, select, insert, update, delete, nonquery, scalar, natural_language, nl, "
                "bulk_insert, get_tables, get_schema, call_sp, begin, commit, rollback",
    "api": "get, post, put, patch, delete, soap, graphql, auth_oauth2, auth_basic, auth_bearer, "
           "poll, upload, download, set_header, webhook_send",
    "file": "copy, move, delete, rename, read_text, write_text, append, read_json, write_json, "
            "exists, list, mkdir, rmdir, zip, unzip, get_info, watch, get_env, set_env, "
            "copy_to_downloads",
    "terminal": "run, run_ssh, run_powershell, run_script, run_python, upload_ssh, download_ssh, "
                "interactive, kill_process, list_processes, get_output",
    "sharepoint": "upload, download, list, delete, create_folder, read_list, create_list_item, "
                  "update_list_item, delete_list_item, get_site, search, share, get_permissions, "
                  "check_out, check_in",
    "m365": "teams_send_message, teams_list_channels, teams_create_channel, teams_get_messages, "
            "outlook_send, outlook_read, outlook_reply, outlook_move, outlook_flag, "
            "calendar_get_events, calendar_create, calendar_delete, calendar_update, "
            "onedrive_upload, onedrive_download, onedrive_list, onedrive_delete, get_user, list_users",
    "doc_understanding": "extract, classify, summarize, translate, compare, validate, "
                          "extract_table, extract_invoice, extract_contract, extract_id, redact, "
                          "convert_text, qa",
}


def supports_vision(provider: Optional[str] = None, model: Optional[str] = None) -> bool:
    """Whether the given (or currently configured) provider/model can actually
    accept image inputs. Anthropic's and Gemini's current model lineups are
    multimodal by default; Groq only supports vision on specific models, and
    silently ignores images for everything else (see GROQ_VISION_MODELS)."""
    used_provider = (provider or _provider()).lower()
    used_model = _model(model)
    if used_provider == PROVIDER_GROQ:
        return used_model in GROQ_VISION_MODELS
    return True


def _provider() -> str:
    # `os.getenv(name, default)` only falls back when the var is fully unset —
    # an empty string in .env (e.g. "LLM_PROVIDER=") still counts as "set" and
    # would be returned as-is. Use `or` so blank values fall back too.
    return (os.getenv("LLM_PROVIDER") or PROVIDER_ANTHROPIC).lower()


def _model(override: Optional[str] = None) -> str:
    if override:
        return override
    # Same blank-value trap as _provider(): ".env" ships "LLM_MODEL=" (blank,
    # meaning "use the provider default"), and `os.getenv("LLM_MODEL", default)`
    # would return that blank string instead of the default, sending an empty
    # model name straight to the provider API (404 "model `` does not exist").
    return os.getenv("LLM_MODEL") or DEFAULT_MODELS.get(_provider(), DEFAULT_MODELS[PROVIDER_ANTHROPIC])


def _vision_model(override: Optional[str] = None) -> str:
    """Return the vision-capable model for the active provider.

    Priority order:
    1. Explicit override passed by caller
    2. LLM_VISION_MODEL env var (e.g. "llama-3.2-90b-vision-preview" for Groq)
    3. LLM_MODEL if it supports vision for the current provider
    4. Provider's known vision-capable default
    """
    if override:
        return override
    env_vision = os.getenv("LLM_VISION_MODEL") or ""
    if env_vision:
        return env_vision
    # Fall back to LLM_MODEL; call_llm() will raise if it can't handle images
    return _model()


def _encode_image(image_path: str) -> str:
    with open(image_path, "rb") as f:
        return base64.standard_b64encode(f.read()).decode("utf-8")


def _media_type(image_path: str) -> str:
    ext = Path(image_path).suffix.lower()
    return {".png": "image/png", ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg", ".webp": "image/webp",
            ".gif": "image/gif"}.get(ext, "image/png")


def _strip_json_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:])
        if text.endswith("```"):
            text = text[:text.rfind("```")]
    return text.strip()


# ── Anthropic ─────────────────────────────────────────────────────────────────

_anthropic_client = None

def _get_anthropic():
    global _anthropic_client
    if _anthropic_client is None:
        import anthropic
        _anthropic_client = anthropic.Anthropic(
            api_key=os.getenv("ANTHROPIC_API_KEY", "")
        )
    return _anthropic_client


def _call_anthropic(system: str, user: str, model: str, max_tokens: int,
                    temperature: float, images: List[Dict],
                    retry_attempts: int, retry_delay: float) -> str:
    import anthropic
    client = _get_anthropic()
    content: List[Any] = [*images, {"type": "text", "text": user}]
    for attempt in range(1, retry_attempts + 1):
        try:
            resp = client.messages.create(
                model=model, max_tokens=max_tokens, temperature=temperature,
                system=system, messages=[{"role": "user", "content": content}],
            )
            return resp.content[0].text
        except anthropic.RateLimitError:
            wait = retry_delay * attempt
            log.warning("anthropic_rate_limit", wait=wait, attempt=attempt)
            time.sleep(wait)
        except anthropic.APIStatusError as e:
            if attempt == retry_attempts:
                raise
            log.warning("anthropic_api_error", status=e.status_code, attempt=attempt)
            time.sleep(retry_delay)
    raise RuntimeError(f"Anthropic call failed after {retry_attempts} attempts")


# ── Groq ──────────────────────────────────────────────────────────────────────

_groq_client = None

def _get_groq():
    global _groq_client
    if _groq_client is None:
        from groq import Groq
        _groq_client = Groq(api_key=os.getenv("GROQ_API_KEY", ""))
    return _groq_client


def _call_groq(system: str, user: str, model: str, max_tokens: int,
               temperature: float, images: List[Dict],
               retry_attempts: int, retry_delay: float) -> str:
    client = _get_groq()
    messages = [{"role": "system", "content": system}]

    is_vision_model = model in GROQ_VISION_MODELS
    if images and is_vision_model:
        # Groq vision: images as URL blocks inside user message content list
        content: List[Any] = []
        for img in images:
            b64 = img.get("source", {}).get("data", "")
            mt = img.get("source", {}).get("media_type", "image/png")
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mt};base64,{b64}"},
            })
        content.append({"type": "text", "text": user})
        messages.append({"role": "user", "content": content})
    else:
        if images:
            log.warning("groq_vision_skipped",
                        reason=f"Model {model} does not support vision; use a vision model or switch provider")
        messages.append({"role": "user", "content": user})

    for attempt in range(1, retry_attempts + 1):
        try:
            resp = client.chat.completions.create(
                model=model, messages=messages,
                max_tokens=max_tokens, temperature=temperature,
            )
            return resp.choices[0].message.content
        except Exception as e:
            if attempt == retry_attempts:
                raise
            log.warning("groq_error", error=str(e), attempt=attempt)
            time.sleep(retry_delay * attempt)
    raise RuntimeError(f"Groq call failed after {retry_attempts} attempts")


# ── Gemini ────────────────────────────────────────────────────────────────────

_gemini_client = None

def _get_gemini():
    global _gemini_client
    if _gemini_client is None:
        import google.generativeai as genai
        genai.configure(api_key=os.getenv("GEMINI_API_KEY", ""))
        _gemini_client = genai
    return _gemini_client


def _call_gemini(system: str, user: str, model: str, max_tokens: int,
                 temperature: float, images: List[Dict],
                 retry_attempts: int, retry_delay: float) -> str:
    import google.generativeai as genai
    _get_gemini()

    gen_model = genai.GenerativeModel(
        model_name=model,
        system_instruction=system,
        generation_config={"max_output_tokens": max_tokens, "temperature": temperature},
    )
    parts = []
    for img in images:
        b64 = img.get("source", {}).get("data", "")
        mt = img.get("source", {}).get("media_type", "image/png")
        parts.append({"inline_data": {"mime_type": mt, "data": b64}})
    parts.append(user)

    for attempt in range(1, retry_attempts + 1):
        try:
            resp = gen_model.generate_content(parts)
            return resp.text
        except Exception as e:
            if attempt == retry_attempts:
                raise
            log.warning("gemini_error", error=str(e), attempt=attempt)
            time.sleep(retry_delay * attempt)
    raise RuntimeError(f"Gemini call failed after {retry_attempts} attempts")


# ── Unified public API ────────────────────────────────────────────────────────

def call_llm(
    system: str,
    user: str,
    model: Optional[str] = None,
    max_tokens: int = 4096,
    temperature: float = 0.0,
    image_paths: Optional[List[str]] = None,
    image_base64_list: Optional[List[str]] = None,
    json_response: bool = False,
    retry_attempts: int = 3,
    retry_delay: float = 2.0,
    provider: Optional[str] = None,
) -> str:
    """
    Universal LLM call. Provider auto-detected from LLM_PROVIDER env var.
    Override per-call with `provider` parameter.
    """
    used_provider = (provider or _provider()).lower()
    used_model = _model(model)

    # Build image blocks (Anthropic format — adapters convert as needed)
    images: List[Dict] = []
    if image_paths:
        for path in image_paths:
            images.append({
                "type": "image",
                "source": {"type": "base64", "media_type": _media_type(path), "data": _encode_image(path)},
            })
    if image_base64_list:
        for b64 in image_base64_list:
            images.append({
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": b64},
            })

    # A vision call against a model that can't actually see the image (e.g.
    # Groq's text-only Llama models) used to silently drop the image and send
    # a text-only request anyway — the model then "guesses" plausible-looking
    # coordinates/JSON from the textual prompt alone with no way to tell the
    # caller it never looked at a screenshot. Detection-layer callers (e.g.
    # VisionLLMLayer) already treat any exception here as "not found" and
    # fall through to the next layer, so failing loudly is strictly safer
    # than returning a confident hallucination.
    if images and not supports_vision(used_provider, used_model):
        raise RuntimeError(
            f"Vision call requested but provider='{used_provider}' model='{used_model}' "
            f"does not support image inputs — refusing to send a text-only request that "
            f"would hallucinate coordinates. Set LLM_MODEL to a vision-capable model "
            f"(Groq: {sorted(GROQ_VISION_MODELS)}) or switch LLM_PROVIDER."
        )

    log.debug("llm_call", provider=used_provider, model=used_model,
              has_images=bool(images), json_mode=json_response)

    if used_provider == PROVIDER_ANTHROPIC:
        text = _call_anthropic(system, user, used_model, max_tokens,
                               temperature, images, retry_attempts, retry_delay)
    elif used_provider == PROVIDER_GROQ:
        text = _call_groq(system, user, used_model, max_tokens,
                          temperature, images, retry_attempts, retry_delay)
    elif used_provider == PROVIDER_GEMINI:
        text = _call_gemini(system, user, used_model, max_tokens,
                            temperature, images, retry_attempts, retry_delay)
    else:
        raise ValueError(f"Unknown LLM_PROVIDER: '{used_provider}'. Use anthropic|groq|gemini")

    if json_response:
        text = _strip_json_fences(text)
    return text


async def acall_llm(
    system: str,
    user: str,
    model: Optional[str] = None,
    max_tokens: int = 4096,
    temperature: float = 0.0,
    image_paths: Optional[List[str]] = None,
    json_response: bool = False,
    provider: Optional[str] = None,
) -> str:
    """Async wrapper — runs sync call in thread pool."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None,
        lambda: call_llm(
            system=system, user=user, model=model, max_tokens=max_tokens,
            temperature=temperature, image_paths=image_paths,
            json_response=json_response, provider=provider,
        ),
    )


def call_vision_llm(
    screenshot_path: str,
    prompt: str,
    system: Optional[str] = None,
    json_response: bool = True,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Vision call that returns a parsed dict. Falls back to text-only if provider has no vision."""
    sys_prompt = system or (
        "You are an expert UI automation agent. Analyse the screenshot and return structured JSON only. "
        "No extra commentary."
    )
    raw = call_llm(
        system=sys_prompt, user=prompt, image_paths=[screenshot_path],
        json_response=True, model=model, max_tokens=1024,
        temperature=0.0, provider=provider,
    )
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        log.error("vision_llm_non_json", raw=raw[:200])
        raise ValueError(f"Vision LLM did not return valid JSON: {exc}") from exc


def call_recovery_planner(
    goal: str,
    app_type: str,
    completed_steps: List[Dict],
    current_page: Dict,
    failed_step: Dict,
    remaining_steps: List[Dict],
    screenshot_b64: Optional[str] = None,
    provider: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Re-plan from a broken state with full situational context.

    Called when the self-healing cascade cannot fix a failure.  Gives the LLM
    everything it needs to generate an adaptive recovery plan:

      • completed_steps  — what already succeeded (do NOT repeat these)
      • current_page     — {url, title, visible_text} of the live browser page
      • failed_step      — {action, target, value, error} that triggered the replan
      • remaining_steps  — the original steps that still need to happen
      • screenshot_b64   — optional base64 PNG for vision-capable models

    Returns a list of step dicts starting from the CURRENT PAGE.
    """
    completed_text = "\n".join(
        f"  [{i}] {s.get('app', app_type)} | {s.get('action', '')} → "
        f"'{s.get('target', '')}'"
        f"{'  ✓' if s.get('success') else '  ✗ FAILED'}"
        for i, s in enumerate(completed_steps)
    ) or "  (no steps completed yet)"

    remaining_text = "\n".join(
        f"  [{s.get('index', i)}] {s.get('app', app_type)} | "
        f"{s.get('action', '')} → '{s.get('target', '')}'"
        for i, s in enumerate(remaining_steps)
    ) or "  (no remaining steps)"

    visible_lines = (current_page.get("visible_text") or "(not available)").split("\n")
    page_elements = "\n".join(f"    {ln}" for ln in visible_lines[:50])

    vocab = _ACTION_VOCAB.get(app_type, "")
    vocab_rule = (
        f"IMPORTANT — 'action' must be exactly one of: {vocab}. "
        "Never invent synonyms (use 'navigate' not 'goto', 'type' not 'input_text').\n"
        if vocab else ""
    )

    system = (
        "You are an intelligent automation recovery agent. A workflow has encountered a "
        "failure that mechanical self-healing could not fix — the element is missing, the "
        "page flow diverged, or the UI changed. Your task: generate a NEW step sequence "
        "that resumes from the CURRENT PAGE and completes the original goal.\n\n"
        "Rules:\n"
        "• Do NOT repeat steps already completed successfully.\n"
        "• Start only from the CURRENT PAGE — do not navigate somewhere already done.\n"
        "• If a planned element is absent, adapt: e.g. use 'go_back' instead of a missing "
        "  'back to products' button; click a breadcrumb; use a visible menu link.\n"
        "• For repeated elements, use 'target for item name' form so the framework can "
        "  disambiguate — e.g. 'Add to cart button for Sauce Labs Backpack'.\n"
        "• Preserve as many of the ORIGINAL REMAINING STEPS as still make sense.\n"
        "• Only change what is necessary to recover from the failure and continue.\n"
        f"{vocab_rule}"
        "Return ONLY a JSON array. Each step: "
        "{\"index\": int, \"app\": str, \"action\": str, \"target\": str, "
        "\"value\": str, \"description\": str, \"optional\": bool}"
    )

    user = (
        f"ORIGINAL GOAL:\n  {goal}\n\n"
        f"COMPLETED STEPS (do NOT redo these):\n{completed_text}\n\n"
        f"CURRENT PAGE:\n"
        f"  URL:   {current_page.get('url', 'unknown')}\n"
        f"  Title: {current_page.get('title', 'unknown')}\n"
        f"  Visible elements:\n{page_elements}\n\n"
        f"FAILED STEP:\n"
        f"  app:    {failed_step.get('app', app_type)}\n"
        f"  action: {failed_step.get('action', 'unknown')}\n"
        f"  target: {failed_step.get('target', 'unknown')}\n"
        f"  value:  {failed_step.get('value', '')}\n"
        f"  error:  {failed_step.get('error', 'unknown error')}\n\n"
        f"ORIGINAL REMAINING STEPS (adapt as needed — don't blindly copy if page changed):\n"
        f"{remaining_text}\n\n"
        "Generate a NEW step sequence from the CURRENT PAGE to complete the goal. "
        "Return a JSON array only."
    )

    kwargs: Dict[str, Any] = dict(
        system=system, user=user,
        json_response=True, temperature=0.1, max_tokens=2048,
        provider=provider,
    )
    if screenshot_b64 and supports_vision(provider or _provider()):
        kwargs["image_base64_list"] = [screenshot_b64]

    raw = call_llm(**kwargs)
    steps = json.loads(raw)
    if not isinstance(steps, list):
        steps = steps.get("steps", [])
    return steps


def call_planner(
    goal: str,
    app_type: str,
    context: str = "",
    available_apps: Optional[List[str]] = None,
    provider: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Decompose a goal into automation steps using whichever LLM is configured."""
    apps_str = ", ".join(available_apps or [])
    vocab = _ACTION_VOCAB.get(app_type, "")
    vocab_rule = (
        f"For app='{app_type}', the action field MUST be exactly one of: {vocab}. "
        "Never invent synonyms — e.g. use 'navigate' (not 'launch'/'goto'/'open'); "
        "use 'type' or 'fill' (not 'input_text'/'enter_text'); "
        "use 'wait' (not 'wait_for_element'/'wait_until'). "
        if vocab else ""
    )
    system = (
        "You are an enterprise automation planner. Given a goal, return a JSON array of steps. "
        "Each step: index(int), action(str), target(str), value(str), app(str), "
        "description(str), optional(bool), timeout_ms(int), verify_after(bool), data_key(str). "
        f"{vocab_rule}"
        "For any 'value' field (e.g. text to type, a username, a password): if the exact literal "
        "text appears in the Goal or Context below, put that literal text directly in 'value' — "
        "never invent a placeholder like '${name}' or '%name%' that nothing will resolve. Only use "
        "'{{key}}' (string interpolation) or '$ref:key' (raw object passthrough) when 'key' is one "
        "of the input data keys explicitly listed in Context, since those are the only two "
        "placeholder forms this framework actually resolves. "
        "Only include a 'navigate' step if the Goal gives you an actual URL to go to. If the Goal "
        "describes continuing on the current page/screen (e.g. it follows on from a previous step "
        "in the same session, like adding items to a cart after already being on the products "
        "page), do NOT invent a 'navigate' step with an empty or guessed target — start directly "
        "with the real action steps for that goal. "
        "If the Goal requires acting on ONE specific item among several visually-identical repeated "
        "elements (e.g. one product's 'Add to cart' button among many products, one row in a table, "
        "one link in a list), the target MUST name BOTH the element AND the distinguishing item, in "
        "the literal form '<element> for <item name>' — e.g. \"Add to cart button for Sauce Labs "
        "Backpack\", \"delete icon for row Acme Corp\", \"checkbox for Invoice #4471\". Never emit a "
        "bare guessed selector or generic phrase (e.g. '.add-to-cart-button' or just 'add to cart') "
        "for a repeated element — it cannot tell which of the N identical elements to act on and will "
        "act on the wrong one or fail outright. If there is only one of that element on the page, the "
        "plain element description is fine. "
        "For 'wait' steps, target must be a real CSS selector or visible text "
        "that appears on screen AFTER the transition (e.g. '.inventory_list', "
        "'PRODUCTS', '[data-test=checkout-complete]'). Never use vague phrases "
        "like 'dashboard', 'page loaded', 'done', 'success' — the executor maps "
        "those to a generic networkidle wait, but a real observable element is "
        "always more reliable. "
        "Respond with a JSON array only — no extra text."
    )
    user = (
        f"Goal: {goal}\n"
        f"Primary app type: {app_type}\n"
        f"Available agents: {apps_str}\n"
        f"Context: {context}\n\n"
        "Generate a complete, precise automation step plan."
    )
    raw = call_llm(system=system, user=user, json_response=True,
                   temperature=0.0, provider=provider)
    steps = json.loads(raw)
    if not isinstance(steps, list):
        steps = steps.get("steps", [])
    return steps


def get_active_provider_info() -> Dict[str, str]:
    """Return the currently active provider and model for status endpoints."""
    p = _provider()
    m = _model()
    key_set = {
        PROVIDER_ANTHROPIC: bool(os.getenv("ANTHROPIC_API_KEY")),
        PROVIDER_GROQ:      bool(os.getenv("GROQ_API_KEY")),
        PROVIDER_GEMINI:    bool(os.getenv("GEMINI_API_KEY")),
    }
    return {
        "provider": p,
        "model": m,
        "api_key_configured": key_set.get(p, False),
        "available_providers": [k for k, v in key_set.items() if v],
    }
