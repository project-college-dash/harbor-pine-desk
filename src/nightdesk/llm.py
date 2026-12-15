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


def _piece(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value).strip()
    if isinstance(value, dict):
        for key in ("text", "content", "reasoning", "summary"):
            found = _piece(value.get(key))
            if found:
                return found
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_piece(item) for item in value]
        return "\n".join(part for part in parts if part).strip()
    text = getattr(value, "text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()
    return ""


def _content(parsed) -> str:
    """Reply text. Reasoning models often leave content empty and put the answer beside it."""
    try:
        message = parsed.choices[0].message
    except (AttributeError, IndexError, TypeError):
        return ""
    direct = _piece(getattr(message, "content", None))
    if direct:
        return direct
    extra: dict = {}
    for bag in (
        getattr(message, "model_extra", None),
        getattr(message, "__pydantic_extra__", None),
    ):
        if isinstance(bag, dict):
            extra.update(bag)
    dumped: dict = {}
    dump = getattr(message, "model_dump", None)
    if callable(dump):
        try:
            raw = dump()
        except Exception:
            raw = None
        if isinstance(raw, dict):
            dumped = raw
    for name in ("reasoning_content", "reasoning", "reasoning_text"):
        for source in (message, extra, dumped):
            found = _piece(source.get(name) if isinstance(source, dict) else getattr(source, name, None))
            if found:
                return found
    for source in (message, extra, dumped):
        details = source.get("reasoning_details") if isinstance(source, dict) else getattr(source, "reasoning_details", None)
        found = _piece(details)
        if found:
            return found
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
    client = OpenAI(base_url=base_url, api_key=key, timeout=90.0 if max_tokens > 400 else 60.0)
    user_limit = 14000 if max_tokens > 400 else 4000
    payload = dict(
        model=model,
        messages=[
            {"role": "system", "content": instructions},
            {"role": "user", "content": text[:user_limit]},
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
        if result["content"]:
            return result
        if result["throttled"]:
            return result
        if result["missing"] or (result["ok"] and not result["content"]):
            continue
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

_seconds = 0.0


def last_seconds() -> float:
    """Seconds spent in the most recent ask, ask_pair, or ask_model call."""
    return _seconds


def _reset_seconds() -> None:
    global _seconds
    _seconds = 0.0


def _add_seconds(latency_ms: int) -> None:
    global _seconds
    _seconds += max(0, int(latency_ms or 0)) / 1000.0


def unwrap_model_text(text: str) -> str:
    """Pull the answer out of a reasoning tag. Never invent a different sentence."""
    import re

    raw = str(text or "").strip()
    if not raw:
        return ""
    think = re.compile(r"(?is)<think>(.*?)</think>")
    parts = [part.strip() for part in think.findall(raw) if part and part.strip()]
    outside = think.sub("", raw)
    outside = re.sub(r"(?is)</?think>", "", outside).strip()
    if outside:
        return outside
    if parts:
        return "\n\n".join(parts)
    return re.sub(r"(?is)</?think>", "", raw).strip()


def fold_reply(title: str, text: str) -> str:
    """Collapsed heading, same shape as the city search cards. The model text is escaped once."""
    import html

    raw = unwrap_model_text(text)
    if not raw:
        return ""
    safe_title = html.escape(str(title or "LLM Original response"), quote=True)
    body = "<br>".join(html.escape(line) for line in raw.splitlines())
    return f"<details><summary>{safe_title}</summary><div>{body}</div></details>"


def _clip_for_rewrite(text: str, limit: int) -> str:
    """Shorten a structured field without repeating a full model line."""
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    if len(flat) <= limit:
        return flat
    return flat[:limit].rstrip() + "..."


def instructor_view(text: str, topic: str) -> str:
    """Format a model reply with instructor and pydantic. This is not the raw reply."""
    import json

    raw = unwrap_model_text(text) or "No model text was returned."
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    highlights = [_clip_for_rewrite(line, 24) for line in lines[:6]]
    highlights = [item for item in highlights if item]
    if not highlights:
        highlights = [_clip_for_rewrite(raw, 24) or "Reply"]
    payload = {
        "headline": topic or "Desk reply",
        "summary": _clip_for_rewrite(" ".join(highlights), 140),
        "highlights": highlights,
        "full_response": raw,
    }
    try:
        from pydantic import BaseModel, Field
        from instructor.mode import Mode
        from instructor.v2.core.response import process_response

        class ShapedReply(BaseModel):
            headline: str
            summary: str
            highlights: list[str] = Field(default_factory=list)
            full_response: str

        message = type("M", (), {"content": json.dumps(payload, ensure_ascii=False)})()
        choice = type("C", (), {"message": message, "finish_reason": "stop"})()
        response = type("R", (), {"choices": [choice]})()
        shaped = process_response(response, response_model=ShapedReply, stream=False, mode=Mode.JSON)
        headline = shaped.headline
        summary = shaped.summary
        items = [str(item).strip() for item in shaped.highlights if str(item).strip()]
    except Exception:
        headline = payload["headline"]
        summary = payload["summary"]
        items = payload["highlights"]
    # full_response is the original text, already shown in its own section.
    lines_out = [f"headline: {headline}", f"summary: {summary}", "highlights:"]
    lines_out.extend(f"- {item}" for item in items)
    return "\n".join(lines_out)


def show_model_exchange(sent: str, original: str, topic: str) -> str:
    """Three collapsed sections: exact model input, raw model text, instructor view."""
    sent_text = str(sent or "").strip() or "No rewritten question was sent."
    original_text = unwrap_model_text(original) or "No live model was called."
    parts = [
        fold_reply("Rewritten question", sent_text),
        fold_reply("LLM Original response", original_text),
        fold_reply("Rewriter Response", instructor_view(original_text, topic)),
    ]
    return "\n".join(part for part in parts if part)



def structure_sentence(text: str) -> str:
    """Validate a model reply with instructor. Always return the original text.

    A rephrased pydantic field must not replace what the model wrote, and must not
    add a second copy of a maintenance reply.
    """
    raw = unwrap_model_text(text)
    if not raw.strip():
        return ""
    try:
        import json

        from pydantic import BaseModel
        from instructor.mode import Mode
        from instructor.v2.core.response import process_response

        class ExactText(BaseModel):
            sentence: str

        payload = json.dumps({"sentence": raw})
        message = type("M", (), {"content": payload})()
        choice = type("C", (), {"message": message, "finish_reason": "stop"})()
        response = type("R", (), {"choices": [choice]})()
        process_response(response, response_model=ExactText, stream=False, mode=Mode.JSON)
    except Exception:
        return raw
    return raw


def ask(task: str, instructions: str, text: str, *, max_tokens: int = 280) -> tuple[str | None, str, str]:
    """Return the reply, the client name, and the model name."""
    _reset_seconds()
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
    _add_seconds(int(result["latency_ms"] or 0))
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
    _reset_seconds()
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


def _target(name: str) -> tuple[str, str, str] | None:
    if name == "nvidia_client":
        key = _env("NVIDIA_API_KEY")
        return (NVIDIA_URL, key, NVIDIA_MODELS[0]) if key else None
    if name == "openrouter_client":
        key = _env("OPENROUTER_API_KEY")
        return (OPENROUTER_URL, key, ROUTER_MODEL) if key else None
    if name == "google_client":
        key = _env("GOOGLE_API_KEY", "GEMINI_API_KEY")
        return (GOOGLE_URL, key, GOOGLE_MODEL) if key else None
    return None


def ask_model(
    task: str,
    instructions: str,
    text: str,
    *,
    max_tokens: int = 700,
) -> tuple[object | None, str, str, str, float]:
    """Return the model's own text. Instructor formats it later and must not replace it."""
    _reset_seconds()
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return None, "", "", "", 0.0
    names = ready_clients()
    random.shuffle(names)
    last_client = ""
    last_model = ""
    for name in names:
        result = _note(name, task, instructions, text, max_tokens)
        if result is None:
            continue
        last_client = name
        last_model = str(result.get("model") or "")
        raw = unwrap_model_text(str(result.get("content") or ""))
        if not raw:
            continue
        structure_sentence(raw)
        return None, name, last_model, raw, last_seconds()
    return None, last_client, last_model, "", last_seconds()
