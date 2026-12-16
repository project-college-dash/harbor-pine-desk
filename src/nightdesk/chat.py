"""One chat window.

The top bar is Harbor and Pine, Start over, and the city.
Back repeats an earlier prompt. The round arrow sends the box.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import gradio as gr

from nightdesk.flow import GREETING, fresh_state, turn
from nightdesk.trace import install_step_route

install_step_route()

CHAT_CSS = """
@import url('https://fonts.bunny.net/css?family=nunito-sans:400,600,700');
html, body, gradio-app {
  background: #ffffff !important;
  height: 100% !important;
  max-height: 100dvh !important;
  overflow: hidden !important;
}
.gradio-container, .gradio-container .app, .gradio-container .main,
.gradio-container .wrap, .gradio-container .contain, .gradio-container .form {
  background: #ffffff !important;
  color: #1c1c1c !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
}
.gradio-container {
  max-width: 760px !important;
  width: min(760px, calc(100% - 20px)) !important;
  margin: 0 auto !important;
  padding: 10px 0 8px !important;
  box-sizing: border-box !important;
  display: flex !important;
  flex-direction: column !important;
  gap: 8px !important;
  height: 100dvh !important;
  max-height: 100dvh !important;
  overflow: hidden !important;
}
#top-bar {
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: center !important;
  gap: 8px !important;
  width: 100% !important;
  flex: 0 0 auto !important;
  min-height: 56px !important;
  height: auto !important;
  margin: 0 !important;
  padding: 8px 14px 8px 8px !important;
  box-sizing: border-box !important;
  border-radius: 999px !important;
  border: 1px solid #e7e7e7 !important;
  background: rgba(255, 255, 255, 0.9) !important;
  backdrop-filter: blur(16px) !important;
  box-shadow: 0 8px 24px rgba(20, 20, 20, 0.06) !important;
  z-index: 5;
}
#brand-slot, #brand-slot > .html-container, #brand-slot .prose, #brand-slot .prose p {
  width: auto !important;
  max-width: none !important;
  min-height: 0 !important;
  height: auto !important;
  margin: 0 !important;
  padding: 0 !important;
  border: none !important;
  background: transparent !important;
  box-shadow: none !important;
  overflow: visible !important;
}
#top-bar > div:nth-child(1),
#top-bar > div:nth-child(2),
#start-over, #back-btn, #enter-btn {
  flex: 0 0 auto !important;
  width: auto !important;
  min-width: 0 !important;
}
#top-bar > div:nth-child(3), #who-line {
  flex: 1 1 auto !important;
  min-width: 0 !important;
}
.brand-pill {
  display: inline-flex !important;
  flex-direction: column !important;
  align-items: flex-start !important;
  justify-content: center !important;
  box-sizing: border-box !important;
  height: 52px !important;
  min-height: 52px !important;
  background: #385750 !important;
  color: #ffffff !important;
  border-radius: 999px !important;
  padding: 6px 16px !important;
  line-height: 1.15 !important;
  white-space: nowrap !important;
}
.brand-pill .brand-name {
  font-weight: 700 !important;
  font-size: 0.95rem !important;
  color: #ffffff !important;
}
.brand-pill .brand-sub {
  font-weight: 500 !important;
  font-size: 0.68rem !important;
  color: #f4faf7 !important;
}
#who-line, #who-line p, #who-line span {
  margin: 0 !important;
  color: #1c1c1c !important;
  font-weight: 600 !important;
  font-size: 0.95rem !important;
  text-align: right !important;
  background: transparent !important;
  white-space: nowrap !important;
  overflow: hidden !important;
  text-overflow: ellipsis !important;
}
#harbor-chat {
  flex: 1 1 auto !important;
  min-height: 0 !important;
  height: auto !important;
  max-height: 100% !important;
  overflow: hidden !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}
#harbor-chat > div, #harbor-chat .wrap, #harbor-chat .bubble-wrap,
#harbor-chat .message-wrap, #harbor-chat [data-testid="chatbot"], #harbor-chat [class*="scroll"] {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  min-height: 0 !important;
  max-height: 100% !important;
  height: 100% !important;
  overflow-x: hidden !important;
  overflow-y: auto !important;
}
#harbor-chat .label-wrap, #harbor-chat label,
#harbor-chat > div > button, #harbor-chat .icon-button,
#harbor-chat button[aria-label="Clear"] {
  display: none !important;
}
#harbor-chat .prose, #harbor-chat .prose *, #harbor-chat .md, #harbor-chat .md *,
#harbor-chat .message, #harbor-chat .message p, #harbor-chat .message span, #harbor-chat .message li {
  color: #1c1c1c !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
  line-height: 1.45 !important;
}
#harbor-chat .message, #harbor-chat [class*="message"] {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}
#harbor-chat details {
  margin: 6px 0 !important;
  border: 1px solid #e7e7e7 !important;
  border-radius: 12px !important;
  background: #f7f7f5 !important;
  overflow: hidden !important;
}
#harbor-chat summary {
  cursor: pointer !important;
  font-weight: 700 !important;
  padding: 10px 14px !important;
  list-style: none !important;
}
#harbor-chat summary::-webkit-details-marker { display: none !important; }
#harbor-chat summary::marker { content: "" !important; }
#harbor-chat summary::before {
  content: "▸  " !important;
  color: #385750 !important;
}
#harbor-chat details[open] summary::before { content: "▾  " !important; }
#harbor-chat details > div {
  padding: 0 14px 12px !important;
  font-size: 0.92rem !important;
}
#harbor-chat details a {
  color: #385750 !important;
  text-decoration: underline !important;
}
#dock {
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: center !important;
  gap: 8px !important;
  width: 100% !important;
  flex: 0 0 auto !important;
  margin: 0 !important;
  padding: 8px !important;
  box-sizing: border-box !important;
  border-radius: 28px !important;
  border: 1px solid #e7e7e7 !important;
  background: rgba(255, 255, 255, 0.92) !important;
  backdrop-filter: blur(16px) !important;
  box-shadow: 0 8px 24px rgba(20, 20, 20, 0.06) !important;
  z-index: 5;
}
#dock > div:nth-child(2), #composer {
  flex: 1 1 auto !important;
  min-width: 0 !important;
  width: auto !important;
}
#composer, #composer .wrap, #composer .input-container {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  margin: 0 !important;
}
#composer textarea, #composer input {
  color: #1c1c1c !important;
  background: transparent !important;
  border: none !important;
  border-radius: 0 !important;
  box-shadow: none !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
  font-size: 1rem !important;
  min-height: 44px !important;
  padding: 8px 6px !important;
}
button#start-over, button#back-btn, button#enter-btn,
#start-over button, #back-btn button, #enter-btn button {
  display: inline-flex !important;
  visibility: visible !important;
  align-items: center !important;
  justify-content: center !important;
  background: #385750 !important;
  color: #ffffff !important;
  border: none !important;
  font-weight: 700 !important;
  box-shadow: none !important;
}
#start-over button, button#start-over {
  height: 52px !important;
  min-height: 52px !important;
  border-radius: 999px !important;
  padding: 0 16px !important;
  font-size: 0.95rem !important;
  box-sizing: border-box !important;
}
#back-btn button, button#back-btn,
#enter-btn button, button#enter-btn {
  width: 44px !important;
  height: 44px !important;
  min-width: 44px !important;
  min-height: 44px !important;
  max-width: 44px !important;
  border-radius: 999px !important;
  padding: 0 !important;
  font-size: 1.15rem !important;
  line-height: 1 !important;
  box-sizing: border-box !important;
}
footer { display: none !important; }
#session-hold, #session-hold * { display: none !important; height: 0 !important; margin: 0 !important; padding: 0 !important; }
#fn-pop {
  position: fixed;
  top: 84px;
  right: 12px;
  z-index: 70;
  width: 168px;
  max-height: 160px;
  overflow: hidden;
  display: none;
  box-sizing: border-box;
  background: rgba(255, 255, 255, 0.72);
  color: #1c1c1c;
  border: 1px solid rgba(56, 87, 80, 0.22);
  border-radius: 16px;
  padding: 8px 10px 10px;
  font-family: "Nunito Sans", "Segoe UI", sans-serif;
  backdrop-filter: blur(12px);
}
#fn-pop.on { display: block; }
#fn-pop.compact {
  top: auto;
  right: 8px;
  bottom: 84px;
  width: 120px;
  max-height: 88px;
  padding: 4px 6px 6px;
}
#fn-pop .fn-title {
  margin: 0;
  color: #385750;
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
#fn-pop ol {
  margin: 6px 0 0;
  padding-left: 16px;
  color: #1c1c1c;
  font-size: 0.78rem;
  line-height: 1.3;
}
@media (max-width: 720px) {
  .gradio-container { width: calc(100% - 12px) !important; padding-top: 6px !important; gap: 6px !important; }
  #top-bar { min-height: 48px !important; padding: 6px 10px 6px 6px !important; }
  .brand-pill { height: 46px !important; min-height: 46px !important; padding: 4px 12px !important; }
  .brand-pill .brand-name { font-size: 0.78rem !important; }
  .brand-pill .brand-sub { font-size: 0.58rem !important; }
  #who-line, #who-line p { font-size: 0.75rem !important; }
  #start-over button, button#start-over { height: 46px !important; min-height: 46px !important; font-size: 0.78rem !important; padding: 0 12px !important; }
  #back-btn button, button#back-btn, #enter-btn button, button#enter-btn {
    width: 40px !important; height: 40px !important; min-width: 40px !important; min-height: 40px !important; max-width: 40px !important;
  }
  #composer textarea, #composer input { font-size: 16px !important; }
}
"""

PIN_JS = """
(() => {
  let fitting = false;
  const fit = () => {
    if (fitting) return;
    fitting = true;
    try {
      const dock = document.querySelector("#dock");
      const chat = document.querySelector("#harbor-chat");
      const pop = document.querySelector("#fn-pop");
      const view = window.visualViewport;
      const vh = Math.floor((view && view.height) || window.innerHeight || 640);
      const dockH = Math.max((dock && dock.offsetHeight) || 0, 64);
      const top = chat ? Math.ceil(chat.getBoundingClientRect().top) : 80;
      const h = Math.max(120, vh - top - dockH - 16);
      if (chat) {
        chat.style.setProperty("height", h + "px", "important");
        chat.style.setProperty("max-height", h + "px", "important");
        chat.style.setProperty("min-height", "0", "important");
        chat.style.setProperty("overflow", "hidden", "important");
      }
      if (pop) pop.classList.toggle("compact", window.innerWidth < 900);
    } finally {
      fitting = false;
    }
  };
  const scroller = () => {
    const root = document.querySelector("#harbor-chat");
    if (!root) return null;
    let best = root.querySelector(".message-wrap") || root;
    let bestGap = best.scrollHeight - best.clientHeight;
    for (const node of root.querySelectorAll(".message-wrap, .bubble-wrap")) {
      const gap = node.scrollHeight - node.clientHeight;
      if (gap > bestGap) {
        best = node;
        bestGap = gap;
      }
    }
    return best;
  };
  let lastCount = -1;
  let generation = 0;
  let pinning = false;
  const messages = () => {
    const root = document.querySelector("#harbor-chat");
    if (!root) return [];
    return Array.from(root.querySelectorAll(".message"));
  };
  const revealStart = (node) => {
    const box = scroller();
    if (!box || !node) return;
    pinning = true;
    const top = node.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
    const next = Math.max(0, top - 8);
    if (Math.abs(box.scrollTop - next) > 1) box.scrollTop = next;
    setTimeout(() => { pinning = false; }, 90);
  };
  const alignNewest = () => {
    const count = messages().length;
    if (count <= lastCount) {
      lastCount = count;
      return;
    }
    lastCount = count;
    const token = ++generation;
    const run = () => {
      if (token !== generation) return;
      const again = messages();
      if (again.length < count) return;
      revealStart(again[again.length - 1]);
    };
    run();
    [40, 120, 280, 600, 1100].forEach((ms) => setTimeout(run, ms));
  };
  const paintCity = () => {
    const line = document.querySelector("#who-line");
    if (!line || (line.textContent || "").trim()) return;
    fetch("https://ipwho.is/").then((response) => response.json()).then((data) => {
      if (!data || !data.city || (line.textContent || "").trim()) return;
      const target = line.querySelector("p") || line;
      target.textContent = data.city;
    }).catch(() => {});
  };
  const watch = new MutationObserver(alignNewest);
  const start = () => {
    fit();
    paintCity();
    const root = document.querySelector("#harbor-chat");
    if (root) watch.observe(root, { childList: true, subtree: true, characterData: true });
    else watch.observe(document.body, { childList: true, subtree: true });
    window.addEventListener("resize", fit);
    if (window.visualViewport) window.visualViewport.addEventListener("resize", fit);
    setInterval(fit, 1000);
    alignNewest();
  };
  if (document.body) start();
  else document.addEventListener("DOMContentLoaded", start);
})();
"""


REPLAY = "please prompt me previous prompt"
STEP_URL = "/gradio_api/nightdesk/steps/"


SSE_JS = """
(() => {
  const pop = document.createElement("aside");
  pop.id = "fn-pop";
  pop.innerHTML = '<p class="fn-title">Running</p><ol id="fn-log"></ol>';
  document.body.appendChild(pop);
  let source = null;
  let current = "";
  const list = () => document.querySelector("#fn-log");
  const connect = (id) => {
    id = (id || "").trim().toLowerCase();
    if (!id || id === current) return;
    current = id;
    if (source) source.close();
    const rows = list();
    if (rows) rows.innerHTML = "";
    pop.classList.remove("on");
    source = new EventSource("__STEP_URL__" + id);
    source.addEventListener("call", (event) => {
      let data = {};
      try { data = JSON.parse(event.data); } catch (err) { return; }
      const rows = list();
      if (!rows) return;
      const recent = Array.isArray(data.recent) ? data.recent.slice(-5) : [];
      rows.innerHTML = "";
      if (!recent.length) {
        pop.classList.remove("on");
        return;
      }
      recent.forEach((name) => {
        const row = document.createElement("li");
        row.textContent = name;
        rows.appendChild(row);
      });
      pop.classList.add("on");
    });
  };
  const read = () => {
    const node = document.querySelector("#nd-session");
    connect(node ? node.textContent : "");
  };
  const watch = new MutationObserver(read);
  const start = () => {
    watch.observe(document.body, { childList: true, subtree: true, characterData: true });
    read();
    setInterval(read, 700);
  };
  if (document.body) start();
  else document.addEventListener("DOMContentLoaded", start);
})();
""".replace("__STEP_URL__", STEP_URL)


def _pretty(value: str) -> str:
    words = []
    for word in (value or "").split():
        pieces = []
        for piece in word.split("-"):
            pieces.append(piece[:1].upper() + piece[1:].lower() if piece else "")
        words.append("-".join(pieces))
    return " ".join(words)


def _who(state: dict | None) -> str:
    state = state or {}
    bits = []
    if state.get("first") and state.get("last"):
        bits.append(_pretty(f"{state['first']} {state['last']}"))
    if state.get("apartment"):
        bits.append(f"Apt {state['apartment']}")
    visitor = str(state.get("visitor_city") or "").strip()
    if visitor:
        bits.append(visitor)
    elif state.get("city") and state.get("state"):
        bits.append(f"{state['city']}, {state['state']}")
    else:
        bits.append("Everett")
    return " · ".join(bits)


def _note_visit(state: dict, request) -> None:
    if state.get("visit_logged"):
        return
    from nightdesk.visits import record_visit

    city = record_visit(str(state.get("session_id") or ""), request)
    state["visit_logged"] = True
    if city:
        state["visitor_city"] = city


def _arm(state: dict, request=None) -> None:
    """Start the city lookup and the explore search without waiting for either."""
    from nightdesk.city_explore import begin, focus
    from nightdesk.visits import FALLBACK_CITY, display_city_for, start_display_lookup

    sid = str(state.get("session_id") or "")
    begin(sid)
    if request is not None and not state.get("display_started"):
        state["display_started"] = True
        shown = start_display_lookup(sid, request)
        if not str(state.get("visitor_city") or "").strip():
            state["visitor_city"] = shown or FALLBACK_CITY
    found = display_city_for(sid)
    if found and found != FALLBACK_CITY:
        state["visitor_city"] = found
    elif not str(state.get("visitor_city") or "").strip():
        state["visitor_city"] = found or FALLBACK_CITY
    picked = focus(sid)
    if picked:
        state["explore_city"] = picked[0]
        state["explore_country"] = picked[1]


def _take_brief(history, state: dict):
    from nightdesk.city_explore import take_ready

    brief = take_ready(str(state.get("session_id") or ""))
    if not brief:
        return list(history or [])
    history = list(history or [])
    history.append({"role": "assistant", "content": brief})
    return history


def _ensure_session(state: dict | None) -> dict:
    base = fresh_state()
    if state:
        base.update(state)
    base["shortlist"] = list((state or {}).get("shortlist") or [])
    if not base.get("session_id"):
        base["session_id"] = uuid.uuid4().hex
    return base


def _session_html(state: dict | None) -> str:
    sid = str((state or {}).get("session_id") or "")
    return f'<span id="nd-session">{sid}</span>'


def _snap(history: list, state: dict) -> dict:
    copied = dict(state)
    copied["shortlist"] = list(state.get("shortlist") or [])
    return {"history": [dict(item) for item in history], "state": copied}


def _opening() -> list:
    return [{"role": "assistant", "content": GREETING}]


def _text_of(message) -> str:
    content = message.get("content") if isinstance(message, dict) else ""
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    return str(content or "")


def _role(message) -> str:
    return str(message.get("role") or "") if isinstance(message, dict) else ""


def _forget(state: dict | None) -> None:
    state = state or {}
    if not (state.get("first") and state.get("last")):
        return
    key = f"{state['first'].casefold()}|{state['last'].casefold()}"
    from nightdesk.db import connect

    try:
        with connect() as conn:
            conn.execute("DELETE FROM chat_turns WHERE person_key = ?", (key,))
            conn.execute("DELETE FROM chat_summaries WHERE person_key = ?", (key,))
    except sqlite3.OperationalError:
        return


def cleared(state: dict | None):
    """Drop this chat's memory and session. A locked admin stays locked."""
    _forget(state)
    locked = bool((state or {}).get("admin_locked"))
    blank = fresh_state()
    blank["session_id"] = uuid.uuid4().hex
    if locked:
        blank["admin_locked"] = True
        blank["admin_gate"] = "locked"
        blank["admin_fails"] = 3
    blank["visitor_city"] = "Everett"
    opened = _opening()
    trail = [_snap(opened, blank)]
    blank["undo_at"] = 0
    from nightdesk.city_explore import begin

    begin(blank["session_id"])
    return opened, blank, _who(blank), "", trail, _session_html(blank)


def _assistant_prompt(history: list) -> str:
    for item in reversed(history or []):
        if _role(item) == "assistant" and _text_of(item):
            return _text_of(item)
    return ""


def step_back(history, state, trail):
    """Show the agent prompt from one step earlier.

    trail is a stack of snapshots. undo_at is the index of the current step.
    Each back moves one index toward the start and does not drop the stack,
    so the next back can go one step further.
    """
    history = list(history or [])
    state = _ensure_session(state)
    trail = list(trail or [])
    if not trail:
        history.append({"role": "user", "content": "back"})
        history.append({"role": "assistant", "content": "There is no earlier prompt."})
        return history, state, _who(state), trail
    cursor = state.get("undo_at")
    if not isinstance(cursor, int) or not 0 <= cursor < len(trail):
        cursor = len(trail) - 1
    if cursor <= 0:
        history.append({"role": "user", "content": "back"})
        history.append({"role": "assistant", "content": "There is no earlier prompt."})
        state["undo_at"] = 0
        return history, state, _who(state), trail
    cursor -= 1
    snap = trail[cursor] if isinstance(trail[cursor], dict) else {}
    saved = dict(snap.get("state") or fresh_state())
    saved["shortlist"] = list(saved.get("shortlist") or [])
    saved["session_id"] = state.get("session_id") or saved.get("session_id") or uuid.uuid4().hex
    saved["undo_at"] = cursor
    prompt = _assistant_prompt(snap.get("history") or []) or "There is no earlier prompt."
    history.append({"role": "user", "content": "back"})
    history.append({"role": "assistant", "content": prompt})
    return history, saved, _who(saved), trail


def _remember(history, state, trail):
    """Push the latest step onto the prompt stack. A back, then a new message, drops the undone tail."""
    trail = list(trail or [])
    state = dict(state or fresh_state())
    state["shortlist"] = list(state.get("shortlist") or [])
    cursor = state.get("undo_at")
    if isinstance(cursor, int) and 0 <= cursor < len(trail) - 1:
        trail = trail[: cursor + 1]
    state["undo_at"] = len(trail)
    trail.append(_snap(history, state))
    return state, trail


# The 2-second timer used to send back the transcript it had captured when
# the tick started. A shop reply takes longer than that, so Gradio painted
# the old transcript on top of the model answer. The timer now skips the
# chat and the phase unless it is delivering a new city note onto the
# transcript this process already published.
_chat_lock = threading.Lock()
_busy_sessions: set[str] = set()
_retired_until: dict[str, float] = {}
_published: dict[str, dict] = {}


def begin_turn(session_id: str) -> None:
    sid = str(session_id or "")
    if not sid:
        return
    with _chat_lock:
        _busy_sessions.add(sid)


def release_turn(session_id: str) -> None:
    sid = str(session_id or "")
    with _chat_lock:
        _busy_sessions.discard(sid)


def retire_session(session_id: str) -> None:
    """A cleared chat must not accept a late timer write of the old transcript."""
    sid = str(session_id or "")
    if not sid:
        return
    with _chat_lock:
        _busy_sessions.discard(sid)
        _published.pop(sid, None)
        _retired_until[sid] = time.monotonic() + 30.0


def _turn_blocked(session_id: str) -> bool:
    sid = str(session_id or "")
    with _chat_lock:
        if sid in _busy_sessions:
            return True
        return time.monotonic() < _retired_until.get(sid, 0.0)


def publish_turn(history, state) -> None:
    sid = str((state or {}).get("session_id") or "")
    if not sid:
        return
    copied = dict(state or {})
    copied["shortlist"] = list((state or {}).get("shortlist") or [])
    with _chat_lock:
        _published[sid] = {
            "history": [dict(item) for item in (history or []) if isinstance(item, dict)],
            "state": copied,
        }


def _prefer_published(session_id: str, history: list) -> list:
    sid = str(session_id or "")
    with _chat_lock:
        row = _published.get(sid)
        if not row:
            return history
        saved = [dict(item) for item in row["history"]]
    if len(saved) > len(history):
        return saved
    return history


def _append_published_brief(session_id: str, history, state, brief: str):
    """Attach a city note to the published transcript. None if a turn owns the chat."""
    sid = str(session_id or "")
    with _chat_lock:
        if sid in _busy_sessions or time.monotonic() < _retired_until.get(sid, 0.0):
            return None
        row = _published.get(sid)
        if row:
            hist = [dict(item) for item in row["history"]]
            saved_state = dict(row["state"])
        else:
            hist = [dict(item) for item in (history or []) if isinstance(item, dict)]
            saved_state = dict(state or {})
            saved_state["shortlist"] = list((state or {}).get("shortlist") or [])
        hist.append({"role": "assistant", "content": brief})
        _published[sid] = {
            "history": [dict(item) for item in hist],
            "state": saved_state,
        }
        return hist


def poll_view(history, state):
    """What the timer may write. None means leave that output alone.

    The phase is never written from here. A stale tick used to roll a finished
    search back to the radius question and delete the model bubble.
    """
    state = dict(state or {})
    sid = str(state.get("session_id") or "")
    if not sid or _turn_blocked(sid):
        return None, None, None
    from nightdesk.city_explore import keep_brief, take_ready
    from nightdesk.visits import FALLBACK_CITY, display_city_for

    brief = take_ready(sid)
    if _turn_blocked(sid):
        if brief:
            keep_brief(sid)
        return None, None, None
    found = display_city_for(sid)
    view = dict(state)
    if found and found != FALLBACK_CITY:
        view["visitor_city"] = found
    who_line = _who(view)
    if not brief:
        return None, None, who_line
    updated = _append_published_brief(sid, history, state, brief)
    if updated is None:
        keep_brief(sid)
        return None, None, None
    return updated, None, who_line


def build_page(agent=None):
    del agent

    def respond(message, history, state, trail, request: gr.Request):
        message = " ".join((message or "").split())
        history = list(history or [])
        state = _ensure_session(state)
        sid = str(state.get("session_id") or "")
        begin_turn(sid)
        try:
            history = _prefer_published(sid, history)
            _note_visit(state, request)
            _arm(state, request)
            history = _take_brief(history, state)
            trail = list(trail or [])
            if message.lower() in {"start over", "startover", "reset", "exit"}:
                opened, blank, who_line, box, new_trail, html = cleared(state)
                retire_session(sid)
                publish_turn(opened, blank)
                return opened, blank, who_line, box, new_trail, html
            if message.lower() == "back":
                history, state, who_line, trail = step_back(history, state, trail)
                publish_turn(history, state)
                return history, state, who_line, "", trail, _session_html(state)
            if not message:
                publish_turn(history, state)
                return history, state, _who(state), "", trail, _session_html(state)
            history.append({"role": "user", "content": message})
            try:
                answer, state, _steps = turn(message, state, history)
            except Exception as exc:
                print(f"turn -> {type(exc).__name__}")
                answer = (
                    "The desk hit a problem before it could show the reply. "
                    "Nothing was invented. Send the last answer again."
                )
            if state.pop("reset_chat", None):
                opened, blank, who_line, box, new_trail, html = cleared(state)
                retire_session(sid)
                publish_turn(opened, blank)
                return opened, blank, who_line, box, new_trail, html
            if state.pop("hide_user_text", None) and history and _role(history[-1]) == "user":
                history[-1]["content"] = "password"
            history.append({"role": "assistant", "content": answer})
            if state.pop("trim_chat", None):
                history = [{"role": "assistant", "content": answer}]
                trail = []
            state, trail = _remember(history, state, trail)
            publish_turn(history, state)
            return history, state, _who(state), "", trail, _session_html(state)
        finally:
            release_turn(sid)

    def reset(state):
        return cleared(state)

    def boot(state, request: gr.Request):
        state = _ensure_session(state)
        _note_visit(state, request)
        _arm(state, request)
        return state, _session_html(state), _who(state)

    def poll(history, state):
        chat, gate, who_line = poll_view(history, state)
        return (
            gr.skip() if chat is None else chat,
            gr.skip() if gate is None else gate,
            gr.skip() if who_line is None else who_line,
        )

    def back_two(history, state, trail):
        history = list(history or [])
        state = dict(state or fresh_state())
        trail = list(trail or [])
        prompts = [_text_of(item) for item in history if _role(item) == "assistant" and _text_of(item)]
        history.append({"role": "user", "content": REPLAY})
        if len(prompts) < 3 or len(trail) < 3:
            history.append({"role": "assistant", "content": "There are not two earlier prompts yet."})
            trail.append(_snap(history, state))
            return history, state, _who(state), trail
        saved = dict(trail[-3]["state"])
        saved["shortlist"] = list(saved.get("shortlist") or [])
        history.append({"role": "assistant", "content": prompts[-3]})
        trail.append(_snap(history, saved))
        return history, saved, _who(saved), trail

    opened = _opening()
    with gr.Blocks(title="Harbor and Pine", fill_height=True) as page:
        with gr.Row(elem_id="top-bar"):
            gr.HTML(
                '<span class="brand-pill"><span class="brand-name">Harbor and Pine</span><span class="brand-sub">Apartment Maintenance/Search Agent</span></span>',
                elem_id="brand-slot",
                padding=False,
                container=False,
            )
            start_over = gr.Button("Start over", elem_id="start-over", scale=0, min_width=120)
            who = gr.Markdown("", elem_id="who-line")
        chatbot = gr.Chatbot(
            value=opened,
            height=None,
            show_label=False,
            container=False,
            elem_id="harbor-chat",
            buttons=[],
            feedback_options=[],
            group_consecutive_messages=False,
            sanitize_html=True,
            layout="bubble",
            scale=1,
            autoscroll=False,
        )
        with gr.Row(elem_id="dock"):
            back = gr.Button("←", elem_id="back-btn", scale=0, min_width=44)
            message = gr.Textbox(
                show_label=False,
                placeholder="Write a message",
                lines=1,
                max_lines=4,
                elem_id="composer",
                autofocus=True,
                submit_btn=False,
                stop_btn=False,
                container=False,
            )
            enter = gr.Button("↑", elem_id="enter-btn", scale=0, min_width=44)
        gate = gr.State(fresh_state())
        trail = gr.State([_snap(opened, fresh_state())])
        session_hold = gr.HTML("", elem_id="session-hold")
        outputs = [chatbot, gate, who, message, trail, session_hold]
        message.submit(respond, [message, chatbot, gate, trail], outputs)
        enter.click(respond, [message, chatbot, gate, trail], outputs)
        back.click(back_two, [chatbot, gate, trail], [chatbot, gate, who, trail])
        start_over.click(reset, [gate], outputs)
        chatbot.clear(reset, [gate], outputs)
        page.load(boot, [gate], [gate, session_hold, who])
        gr.Timer(2).tick(poll, [chatbot, gate], [chatbot, gate, who])
    return page


def main() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    build_page().launch(
        server_name="127.0.0.1",
        server_port=int(os.environ.get("PORT", "7860")),
        inbrowser=True,
        css=CHAT_CSS,
        head="<script>\n" + PIN_JS + "\n" + SSE_JS + "\n</script>",
        allowed_paths=[str(root / "data")],
    )


if __name__ == "__main__":
    main()
