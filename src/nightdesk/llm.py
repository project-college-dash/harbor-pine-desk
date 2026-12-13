"""One free client per chat turn, chosen at random.

Calls use openai.chat.completions.create against a free endpoint.
OpenAI, Anthropic, and xAI have no free chat model, so those clients exist
and are never selected. A missing key is skipped and is not an error.
"""

from __future__ import annotations

import os
import random

from openai import OpenAI

from nightdesk.llm_stats import note_call

NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
GOOGLE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

NVIDIA_MODELS = (
    "moonshotai/kimi-k3.1-pro",
    "deepseek-ai/deepseek-v4.1-flash",
)
GOOGLE_MODEL = "gemini-2.0-flash"
ROUTER_MODEL = "openrouter/free"


def _env(*names: str) -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return ""


def ready_clients() -> list[str]:
    names: list[str] = []
    if _env("NVIDIA_API_KEY"):
        names.append("nvidia_client")
    if _env("OPENROUTER_API_KEY"):
        names.append("openrouter_client")
    if _env("GOOGLE_API_KEY", "GEMINI_API_KEY"):
        names.append("google_client")
    return names


def _complete(base_url: str, key: str, model: str, instructions: str, text: str, max_tokens: int):
    client = OpenAI(base_url=base_url, api_key=key, timeout=20.0)
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": instructions},
                {"role": "user", "content": text[:4000]},
            ],
            max_tokens=max_tokens,
            temperature=0,
        )
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        message = str(exc).lower()
        throttled = status == 429 or "429" in message or "rate" in message
        missing = status in {400, 404} or "not found" in message or "unknown model" in message
        return "", False, throttled, missing
    try:
        content = str(response.choices[0].message.content or "").strip()
    except (AttributeError, IndexError, TypeError):
        return "", False, False, False
    return content, bool(content), False, False


def nvidia_client(instructions: str, text: str, max_tokens: int):
    key = _env("NVIDIA_API_KEY")
    if not key:
        return None
    last = ("", False, False, NVIDIA_MODELS[0])
    for model in NVIDIA_MODELS:
        content, ok, throttled, missing = _complete(NVIDIA_URL, key, model, instructions, text, max_tokens)
        last = (content, ok, throttled, model)
        if ok or throttled or not missing:
            return content, ok, throttled, model
    return last


def openrouter_client(instructions: str, text: str, max_tokens: int):
    key = _env("OPENROUTER_API_KEY")
    if not key:
        return None
    content, ok, throttled, _missing = _complete(OPENROUTER_URL, key, ROUTER_MODEL, instructions, text, max_tokens)
    return content, ok, throttled, ROUTER_MODEL


def google_client(instructions: str, text: str, max_tokens: int):
    key = _env("GOOGLE_API_KEY", "GEMINI_API_KEY")
    if not key:
        return None
    content, ok, throttled, _missing = _complete(GOOGLE_URL, key, GOOGLE_MODEL, instructions, text, max_tokens)
    return content, ok, throttled, GOOGLE_MODEL


def openai_client(instructions: str, text: str, max_tokens: int):
    """OpenAI chat models are billed. This client is never selected."""
    del instructions, text, max_tokens
    return None


def anthropic_client(instructions: str, text: str, max_tokens: int):
    """Claude models are billed. This client is never selected."""
    del instructions, text, max_tokens
    return None


def grok_client(instructions: str, text: str, max_tokens: int):
    """xAI models are billed. This client is never selected."""
    del instructions, text, max_tokens
    return None


_CALLS = {
    "nvidia_client": nvidia_client,
    "openrouter_client": openrouter_client,
    "google_client": google_client,
    "openai_client": openai_client,
    "anthropic_client": anthropic_client,
    "grok_client": grok_client,
}


def ask(task: str, instructions: str, text: str, *, max_tokens: int = 280) -> tuple[str | None, str, str]:
    """Return the reply, the client name, and the model name."""
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return None, "", ""
    names = ready_clients()
    if not names:
        return None, "", ""
    random.shuffle(names)
    last_client = ""
    last_model = ""
    for name in names:
        result = _CALLS[name](instructions, text, max_tokens)
        if result is None:
            continue
        content, ok, throttled, model = result
        note_call(name, ok=ok and bool(content), throttled=throttled)
        last_client = name
        last_model = model or ""
        if ok and content:
            return content, name, last_model
    if last_client:
        print(f"free model -> {last_client} {last_model} did not answer for {task}")
    return None, last_client, last_model