"""Function-name stream for the Running card.

Each session keeps a queue of the last five function names. A new user
message clears that queue. Every SSE event sends the whole queue, so the
page replaces the list instead of growing it.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import queue
import re
import threading
from collections import deque

_SESSION = re.compile(r"^[a-f0-9]{16,64}$")
_PATH = "/gradio_api/nightdesk/steps/{session_id}"
_KEEP = 5
_local: contextvars.ContextVar[str] = contextvars.ContextVar("nightdesk_session", default="")
_lock = threading.Lock()
_queues: dict[str, queue.Queue] = {}
_recent: dict[str, deque[str]] = {}
_installed = False


def _drain(bucket: queue.Queue) -> None:
    while True:
        try:
            bucket.get_nowait()
        except queue.Empty:
            return


def _put(bucket: queue.Queue, item: dict) -> None:
    try:
        bucket.put_nowait(item)
        return
    except queue.Full:
        pass
    try:
        bucket.get_nowait()
    except queue.Empty:
        return
    try:
        bucket.put_nowait(item)
    except queue.Full:
        return


def bind(session_id: str):
    session_id = (session_id or "").strip().lower()
    if _SESSION.fullmatch(session_id):
        with _lock:
            _queues.setdefault(session_id, queue.Queue(maxsize=300))
            _recent.setdefault(session_id, deque(maxlen=_KEEP))
    return _local.set(session_id)


def unbind(token) -> None:
    _local.reset(token)


def emit(name: str) -> None:
    """Push one function name. `turn` clears the last-five queue."""
    session_id = _local.get()
    if not session_id or not _SESSION.fullmatch(session_id):
        return
    name = str(name or "").strip()
    if not name:
        return
    with _lock:
        bucket = _queues.get(session_id)
        if bucket is None:
            return
        recent = _recent.setdefault(session_id, deque(maxlen=_KEEP))
        if name == "turn":
            recent.clear()
            _drain(bucket)
        else:
            recent.append(name)
        _put(bucket, {"fn": name, "recent": list(recent)})
    try:
        from nightdesk.llm_stats import note_run

        kind = "agent" if name == "turn" or name.startswith("_") else "tool"
        note_run(kind, name)
    except Exception:
        return


def snapshot(session_id: str) -> list[str]:
    with _lock:
        recent = _recent.get((session_id or "").strip().lower())
        if recent is None:
            return []
        return list(recent)


async def iter_events(session_id: str):
    session_id = (session_id or "").strip().lower()
    if not _SESSION.fullmatch(session_id):
        yield 'event: error\ndata: {"fn":"bad session"}\n\n'
        return
    with _lock:
        bucket = _queues.setdefault(session_id, queue.Queue(maxsize=300))
        _recent.setdefault(session_id, deque(maxlen=_KEEP))
    while True:
        try:
            item = bucket.get_nowait()
        except queue.Empty:
            yield ": ping\n\n"
            await asyncio.sleep(0.25)
            continue
        yield f"event: call\ndata: {json.dumps(item)}\n\n"


def mount_steps(app) -> None:
    for route in getattr(app, "routes", []):
        if getattr(route, "path", "") == _PATH:
            return
    from fastapi.responses import StreamingResponse

    async def steps(session_id: str):
        return StreamingResponse(
            iter_events(session_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    app.add_api_route(_PATH, steps, methods=["GET"])


def install_step_route() -> None:
    """Keep the SSE route when Gradio rebuilds the app at launch."""
    global _installed
    if _installed:
        return
    from gradio.routes import App

    original = App.create_app
    if getattr(original, "_nightdesk", False):
        _installed = True
        return

    def create_app(*args, **kwargs):
        app = original(*args, **kwargs)
        mount_steps(app)
        return app

    create_app._nightdesk = True  # type: ignore[attr-defined]
    App.create_app = staticmethod(create_app)  # type: ignore[method-assign]
    _installed = True