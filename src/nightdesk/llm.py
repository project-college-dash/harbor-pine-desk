"""One free client per chat turn, chosen at random.

Calls use openai.chat.completions.create against a free endpoint.
OpenAI, Anthropic, and xAI have no free chat model, so those clients exist
and are never selected. A missing key is skipped and is not an error.
"""

from __future__ import annotations

import os
import random
import time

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


def _usage(parsed) -> int:
    usage = getattr(parsed, "usage", None)
    if usage is None:
        return 0
    total = int(getattr(usage, "total_tokens", 0) or 0)
    if total:
        return total
    return int(getattr(usage, "prompt_tokens", 0) or 0) + int(getattr(usage, "completion_tokens", 0) or 0)


def _content(parsed) -> str:
    try:
        return str(parsed.choices[0].message.content or "").strip()
    except (AttributeError, IndexError, TypeError):
        return ""


def _header(headers, name: str) -> str:
    try:
        return str(headers.get(name, "") or "")
    except AttributeError:
        return ""


def _blank(status: int, latency_ms: int, *, throttled: bool = False, missing: bool = False) -> dict:
    return {
        "content": "",
        "ok": 200 <= status < 300,
        "throttled": throttled or status == 429,
        "missing": missing or status in {400, 404},
        "status": status,
        "transport": "http",
        "tokens": 0,
        "latency_ms": latency_ms,
        "model": "",
    }


def _complete(base_url: str, key: str, model: str, instructions: str, text: str, max_tokens: int) -> dict:
    started = time.perf_counter()
    client = OpenAI(base_url=base_url, api_key=key, timeout=20.0)
    payload = dict(
        model=model,
        messages=[
            {"role": "system", "content": instructions},
            {"role": "user", "content": text[:4000]},
        ],
        max_tokens=max_tokens,
        temperature=0,
    )
    try:
        raw = client.with_raw_response.chat.completions.create(**payload)
        waited = int((time.perf_counter() - started) * 1000)
        status = int(getattr(raw, "status_code", 0) or 0)
        kind = _header(getattr(raw, "headers", {}), "content-type").lower()
        parsed = raw.parse()
        content = _content(parsed)
        result = _blank(status or (200 if content else 502), waited)
        result["content"] = content
        result["ok"] = 200 <= result["status"] < 300
        result["transport"] = "sse" if "text/event-stream" in kind else "http"
        result["tokens"] = _usage(parsed)
        result["model"] = model
        return result
    except Exception as exc:
        waited = int((time.perf_counter() - started) * 1000)
        status = int(getattr(exc, "status_code", None) or 0)
        message = str(exc).lower()
        if status <= 0 and "429" in message:
            status = 429
        throttled = status == 429 or "rate" in message
        missing = status in {400, 404} or "not found" in message or "unknown model" in message
        if status <= 0:
            status = 429 if throttled else 500
        result = _blank(status, waited, throttled=throttled, missing=missing)
        result["model"] = model
        return result


def nvidia_client(instructions: str, text: str, max_tokens: int):
    key = _env("NVIDIA_API_KEY")
    if not key:
        return None
    last = None
    for model in NVIDIA_MODELS:
        result = _complete(NVIDIA_URL, key, model, instructions, text, max_tokens)
        last = result
        if result["ok"] or result["throttled"] or not result["missing"]:
            return result
    return last


def openrouter_client(instructions: str, text: str, max_tokens: int):
    key = _env("OPENROUTER_API_KEY")
    if not key:
        return None
    return _complete(OPENROUTER_URL, key, ROUTER_MODEL, instructions, text, max_tokens)


def google_client(instructions: str, text: str, max_tokens: int):
    key = _env("GOOGLE_API_KEY", "GEMINI_API_KEY")
    if not key:
        return None
    return _complete(GOOGLE_URL, key, GOOGLE_MODEL, instructions, text, max_tokens)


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
        result = _note(name, task, instructions, text, max_tokens)
        if result is None:
            continue
        last_client = name
        last_model = str(result["model"] or "")
        if result["ok"] and result["content"]:
            return result["content"], name, last_model
    if last_client:
        print(f"free model -> {last_client} {last_model} did not answer for {task}")
    return None, last_client, last_model


def _note(name: str, task: str, instructions: str, text: str, max_tokens: int) -> dict | None:
    result = _CALLS[name](instructions, text, max_tokens)
    if result is None:
        return None
    note_call(
        name,
        ok=bool(result["ok"]),
        throttled=bool(result["throttled"]),
        status=int(result["status"] or 0),
        transport=str(result["transport"] or "http"),
        tokens=int(result["tokens"] or 0),
        latency_ms=int(result["latency_ms"] or 0),
        task=task,
        upstream=str(result["model"] or ""),
    )
    return result


def ask_pair(
    task: str,
    instructions: str,
    text: str,
    *,
    merge_instructions: str = "",
    max_tokens: int = 360,
) -> tuple[str | None, str, str]:
    """Ask two free clients, then one more free client to merge the drafts.

    OpenAI and xAI are not called. They have no free chat model.
    """
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return None, "", ""
    names = ready_clients()
    if not names:
        return None, "", ""
    random.shuffle(names)
    chosen = names[:2]
    drafts: list[str] = []
    clients: list[str] = []
    models: list[str] = []
    for name in chosen:
        result = _note(name, task, instructions, text, max_tokens)
        if result is None or not result["ok"] or not result["content"]:
            continue
        drafts.append(result["content"])
        clients.append(name)
        models.append(str(result["model"] or ""))
    if not drafts:
        return None, "", ""
    if len(drafts) == 1:
        return drafts[0], clients[0], models[0]
    merger = next((name for name in names if name not in clients), clients[0])
    packet = (
        f"Draft from {clients[0]}:\n{drafts[0][:1600]}\n\n"
        f"Draft from {clients[1]}:\n{drafts[1][:1600]}"
    )
    merged = _note(
        merger,
        task + " merge",
        merge_instructions or instructions,
        packet,
        max_tokens,
    )
    merged_text = ""
    merged_model = ""
    if merged and merged["ok"] and merged["content"]:
        merged_text = merged["content"]
        merged_model = str(merged["model"] or "")
        clients.append(merger)
    answer = merged_text or drafts[0]
    model_label = " and ".join(item for item in models if item)
    if merged_model:
        model_label = f"{model_label} merged by {merged_model}".strip()
    return answer, " and ".join(dict.fromkeys(clients)), model_label