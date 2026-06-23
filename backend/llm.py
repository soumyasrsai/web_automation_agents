"""
core/llm.py — LLM Client Wrapper

Provider selection via LLM_PROVIDER in .env:
  gemini  → Google Gemini (google-genai)   cloud, free tier
  groq    → Groq cloud API                 cloud, free tier
  ollama  → Ollama on local/corporate GPU  self-hosted, full privacy

Auto-detect order (when LLM_PROVIDER is not set):
  GEMINI_API_KEY set → gemini
  GROQ_API_KEY set   → groq
  OLLAMA_BASE_URL set → ollama
  none               → stub (deterministic, no LLM)

Env vars per provider:
  LLM_PROVIDER=gemini|groq|ollama

  GEMINI_API_KEY=...
  GEMINI_MODEL=gemini-2.0-flash          (default)

  GROQ_API_KEY=...
  GROQ_MODEL=llama-3.3-70b-versatile     (default)

  OLLAMA_BASE_URL=http://gpu-server:11434 (default: http://localhost:11434)
  OLLAMA_MODEL=llama3                     (default)
  OLLAMA_PROXY=http://proxy.corp.com:8080 (optional, for corporate networks)
"""
from __future__ import annotations
import os
import re
import time
from dotenv import load_dotenv

load_dotenv()

# ── Runtime config ─────────────────────────────────────────────────────────────
MAX_HEALING_ATTEMPTS = int(os.environ.get("MAX_HEALING_ATTEMPTS", 6))
PROGRESS_RESET_LIMIT = int(os.environ.get("PROGRESS_RESET_LIMIT", 3))
HEADLESS             = os.environ.get("HEADLESS", "true").lower() == "true"

# ── Provider selection ─────────────────────────────────────────────────────────
_PROVIDER = os.environ.get("LLM_PROVIDER", "").strip().lower()

_gemini_client  = None
_groq_client    = None
_ollama_session = None   # requests.Session (proxy-aware)

# Auto-detect when LLM_PROVIDER is not explicitly set
if not _PROVIDER:
    if os.environ.get("GEMINI_API_KEY", "").strip():
        _PROVIDER = "gemini"
    elif os.environ.get("GROQ_API_KEY", "").strip():
        _PROVIDER = "groq"
    elif os.environ.get("OLLAMA_BASE_URL", "").strip():
        _PROVIDER = "ollama"
    else:
        _PROVIDER = "stub"

# ── Initialise chosen provider ─────────────────────────────────────────────────
if _PROVIDER == "gemini":
    try:
        from google import genai as _genai_module
        _gemini_client = _genai_module.Client(api_key=os.environ.get("GEMINI_API_KEY", ""))
    except Exception as _e:
        print(f"[LLM] Gemini init failed ({_e}) — falling back to stub")
        _PROVIDER = "stub"

elif _PROVIDER == "groq":
    try:
        from groq import Groq
        _groq_client = Groq(api_key=os.environ.get("GROQ_API_KEY", ""))
    except Exception as _e:
        print(f"[LLM] Groq init failed ({_e}) — falling back to stub")
        _PROVIDER = "stub"

elif _PROVIDER == "ollama":
    try:
        import requests as _requests
        _ollama_session = _requests.Session()
        _proxy = os.environ.get("OLLAMA_PROXY", "").strip()
        if _proxy:
            _ollama_session.proxies = {"http": _proxy, "https": _proxy}
            print(f"[LLM] Ollama proxy configured: {_proxy}")
    except Exception as _e:
        print(f"[LLM] Ollama init failed ({_e}) — falling back to stub")
        _PROVIDER = "stub"

HAS_LLM = _PROVIDER != "stub"

# ── Model selection — each provider reads its own env var ──────────────────────
_MODEL_ENV_VAR = {
    "gemini": ("GEMINI_MODEL", "gemini-2.0-flash"),
    "groq":   ("GROQ_MODEL",   "llama-3.3-70b-versatile"),
    "ollama": ("OLLAMA_MODEL", "llama3"),
}
_env_var, _default = _MODEL_ENV_VAR.get(_PROVIDER, ("LLM_MODEL", "stub"))
LLM_MODEL = os.environ.get(_env_var, "").strip() or _default

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")

print(f"[LLM] Provider={_PROVIDER.upper()} | Model={LLM_MODEL}"
      + (f" | Base={OLLAMA_BASE_URL}" if _PROVIDER == "ollama" else ""))


# ── Internal call helpers ──────────────────────────────────────────────────────

def _call_gemini(prompt: str, system: str, max_tokens: int) -> str:
    from google.genai import types
    response = _gemini_client.models.generate_content(
        model=LLM_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system or "You are an expert Playwright test automation engineer.",
            max_output_tokens=max_tokens,
            temperature=0.2,
        ),
    )
    return response.text or ""


def _call_groq(prompt: str, system: str, max_tokens: int) -> str:
    resp = _groq_client.chat.completions.create(
        model=LLM_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system or "You are an expert Playwright test automation engineer."},
            {"role": "user",   "content": prompt},
        ],
    )
    return resp.choices[0].message.content or ""


def _call_ollama(prompt: str, system: str, max_tokens: int) -> str:
    """
    Calls Ollama /api/chat endpoint.
    Works with any model loaded on the server (llama3, mistral, codellama, etc.).
    Proxy is pre-configured on _ollama_session for corporate networks.
    """
    payload = {
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": system or "You are an expert Playwright test automation engineer."},
            {"role": "user",   "content": prompt},
        ],
        "stream": False,
        "options": {
            "num_predict": max_tokens,
            "temperature": 0.2,
        },
    }
    resp = _ollama_session.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json=payload,
        timeout=300,    # GPU inference can be slow on large models
    )
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "")


# ── Public API ─────────────────────────────────────────────────────────────────

def call_llm(
    prompt: str,
    system: str = "",
    max_tokens: int = 4096,
    session_id: str = "",
    agent: str = "LLM",
    page: str = None,
) -> str:
    """
    Call the active LLM provider and emit prompt/response events.
    Falls back to _stub_response() when no provider is configured.
    """
    from logger import emit, terminal_log

    prompt_preview = prompt[:300].replace("\n", " ") + ("…" if len(prompt) > 300 else "")

    emit(session_id, "llm_thinking", {
        "agent": agent,
        "page":  page,
        "msg":   f"🧠 [{agent}] LLM call — {len(prompt)} chars | provider={_PROVIDER} | model={LLM_MODEL}",
        "llm_prompt_preview": prompt_preview,
    })

    if not HAS_LLM:
        response = _stub_response(prompt)
        emit(session_id, "llm_response", {
            "agent": agent, "page": page,
            "msg":   "⚙ STUB response (no API key / Ollama URL configured)",
            "llm_response_preview": response[:200],
        })
        return response

    t0 = time.time()
    try:
        if _PROVIDER == "gemini":
            text = _call_gemini(prompt, system, max_tokens)
        elif _PROVIDER == "groq":
            text = _call_groq(prompt, system, max_tokens)
        elif _PROVIDER == "ollama":
            text = _call_ollama(prompt, system, max_tokens)
        else:
            text = _stub_response(prompt)

        elapsed = time.time() - t0
        resp_preview = text[:300].replace("\n", " ") + ("…" if len(text) > 300 else "")
        emit(session_id, "llm_response", {
            "agent": agent, "page": page,
            "msg":   f"⚙ [{_PROVIDER}] responded in {elapsed:.1f}s | {len(text)} chars",
            "llm_response_preview": resp_preview,
        })
        terminal_log(session_id, agent,
                     f"  ╎ LLM response ({len(text)} chars) — first 800 chars below",
                     level="CODE", page=page)
        for line in text[:800].split("\n"):
            if line.strip():
                terminal_log(session_id, agent, f"  │ {line}", level="DEBUG", page=page)

        return text

    except Exception as e:
        emit(session_id, "error", {
            "agent": agent, "page": page,
            "msg":        f"✗ LLM call failed ({_PROVIDER}): {type(e).__name__}: {str(e)[:200]}",
            "error_type": type(e).__name__,
            "error_detail": str(e)[:500],
        })
        return _stub_response(prompt)


def strip_fences(text: str) -> str:
    """Remove markdown code fences from LLM output."""
    text = re.sub(r"```(?:python|py|json|bash|sh|html|css|js)?\s*\n?", "", text)
    text = re.sub(r"```\s*$", "", text, flags=re.MULTILINE)
    return text.strip()


# ── Vision (image + text) API ──────────────────────────────────────────────────
# Vision model env vars (separate from text models — vision requires specific models):
#   GEMINI_VISION_MODEL=gemini-2.0-flash          (default — Gemini flash is multimodal)
#   GROQ_VISION_MODEL=llama-3.2-11b-vision-preview (default Groq vision model)
#   OLLAMA_VISION_MODEL=llava                      (default Ollama vision model)

_VISION_MODEL_ENV: dict = {
    "gemini": ("GEMINI_VISION_MODEL", "gemini-2.0-flash"),
    "groq":   ("GROQ_VISION_MODEL",   "llama-3.2-11b-vision-preview"),
    "ollama": ("OLLAMA_VISION_MODEL", "llava"),
}


def _get_vision_model() -> str:
    env_var, default = _VISION_MODEL_ENV.get(_PROVIDER, ("LLM_VISION_MODEL", ""))
    return os.environ.get(env_var, "").strip() or default


def _call_gemini_vision(prompt: str, image_base64: str, max_tokens: int) -> str:
    """Gemini multimodal call — gemini-2.0-flash is natively multimodal."""
    import base64
    from google.genai import types
    vision_model = _get_vision_model()
    image_bytes = base64.b64decode(image_base64)
    response = _gemini_client.models.generate_content(
        model=vision_model,
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
            prompt,
        ],
        config=types.GenerateContentConfig(
            max_output_tokens=max_tokens,
            temperature=0.1,
        ),
    )
    return response.text or ""


def _call_groq_vision(prompt: str, image_base64: str, max_tokens: int) -> str:
    """Groq vision call — uses llama-3.2-11b-vision-preview by default."""
    vision_model = _get_vision_model()
    resp = _groq_client.chat.completions.create(
        model=vision_model,
        max_tokens=max_tokens,
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{image_base64}"}},
            ],
        }],
    )
    return resp.choices[0].message.content or ""


def _call_ollama_vision(prompt: str, image_base64: str, max_tokens: int) -> str:
    """Ollama vision call — uses llava or OLLAMA_VISION_MODEL by default."""
    vision_model = _get_vision_model()
    payload = {
        "model": vision_model,
        "messages": [{
            "role": "user",
            "content": prompt,
            "images": [image_base64],
        }],
        "stream": False,
        "options": {"num_predict": max_tokens, "temperature": 0.1},
    }
    resp = _ollama_session.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json=payload,
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "")


def call_llm_vision(
    prompt: str,
    image_base64: str,
    max_tokens: int = 256,
    session_id: str = "",
    agent: str = "CanvasEngine",
    page: str = None,
) -> str:
    """
    Call the active LLM provider with a vision (image + text) request.

    Used by canvas_engine.py to resolve pixel coordinates for canvas elements.
    Falls back to text-only stub when vision is not available.

    Args:
        prompt:        Text instruction for the vision model
        image_base64:  Base64-encoded PNG image string
        max_tokens:    Max response length (256 is enough for coordinate JSON)
        session_id:    For SSE event logging
        agent:         Agent name for log attribution
        page:          Page name for log attribution

    Returns the LLM's text response, or '' on failure.
    """
    from logger import emit, terminal_log

    emit(session_id, "llm_thinking", {
        "agent": agent, "page": page,
        "msg": (f"👁 [{agent}] Vision LLM call — provider={_PROVIDER} "
                f"| vision_model={_get_vision_model()}"),
    })

    if not HAS_LLM:
        emit(session_id, "llm_response", {
            "agent": agent, "page": page,
            "msg": "⚙ Vision stub (no LLM configured) — returning center coords",
        })
        return '{"x": 50, "y": 50}'

    t0 = time.time()
    try:
        if _PROVIDER == "gemini":
            text = _call_gemini_vision(prompt, image_base64, max_tokens)
        elif _PROVIDER == "groq":
            text = _call_groq_vision(prompt, image_base64, max_tokens)
        elif _PROVIDER == "ollama":
            text = _call_ollama_vision(prompt, image_base64, max_tokens)
        else:
            return '{"x": 50, "y": 50}'

        elapsed = time.time() - t0
        emit(session_id, "llm_response", {
            "agent": agent, "page": page,
            "msg": f"👁 [{_PROVIDER}] vision responded in {elapsed:.1f}s — {text[:120]}",
        })
        terminal_log(session_id, agent,
                     f"  Vision response: {text[:200]}", level="DEBUG", page=page)
        return text

    except Exception as e:
        emit(session_id, "error", {
            "agent": agent, "page": page,
            "msg": f"✗ Vision LLM call failed ({_PROVIDER}): {type(e).__name__}: {str(e)[:200]}",
        })
        return '{"x": 50, "y": 50}'  # safe center fallback


def _stub_response(prompt: str) -> str:
    """Deterministic stub when no LLM is configured."""
    p = prompt.lower()
    if "json" in p and ("test data" in p or "scenario" in p):
        return '{"happy_path":{"username":"testuser","password":"Test@123!"},"empty_submit":{},"invalid_format":{"username":"bad"},"boundary_values":{"username":"a"},"special_characters":{"username":"O\'Brien"},"unicode_data":{"username":"你好"}}'
    if "---test---" in p or "pom" in p:
        return """import pytest
from playwright.sync_api import Page

class StubPage:
    def __init__(self, page):
        self.page = page
    def navigate(self, url):
        self.page.goto(url)
---TEST---
import pytest
from pom import StubPage

def test_stub(page, base_url):
    p = StubPage(page)
    p.navigate(base_url)
    assert page.title() != ""
"""
    return f"# Stub response for: {prompt[:80]}...\npass"
