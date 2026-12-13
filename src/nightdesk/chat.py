"""One chat window.

Start Over clears this session. Enter sends the box.
Back 2-Step asks the desk to repeat the prompt from two steps ago.
"""

from __future__ import annotations

import os
import sqlite3
import uuid

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import gradio as gr

from nightdesk.flow import GREETING, fresh_state, turn
from nightdesk.trace import install_step_route

install_step_route()

CHAT_CSS = """
@import url('https://fonts.bunny.net/css?family=nunito-sans:400,600,700');
html, body {
  background: #ffffff !important;
  height: auto !important;
  min-height: 100% !important;
  overflow-y: auto !important;
  overflow-x: hidden !important;
}
.gradio-container, .gradio-container .app, .gradio-container .main, .gradio-container .wrap {
  background: #ffffff !important;
  color: #111111 !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
  height: auto !important;
  min-height: 100vh !important;
  overflow: visible !important;
}
.gradio-container {
  max-width: 980px !important;
  width: min(980px, 100%) !important;
  margin: 0 auto !important;
  padding: 150px 14px 190px !important;
}
.pine-banner {
  position: fixed !important;
  top: 8px;
  left: 50%;
  transform: translateX(-50%);
  width: min(952px, calc(100% - 28px));
  z-index: 60;
  background: rgba(31, 77, 69, 0.94) !important;
  backdrop-filter: blur(8px);
  border-radius: 14px;
  padding: 12px 16px;
  box-sizing: border-box;
}
#top-bar {
  position: fixed !important;
  top: 86px;
  left: 50%;
  transform: translateX(-50%);
  width: min(952px, calc(100% - 28px));
  z-index: 59;
  background: rgba(255, 255, 255, 0.88) !important;
  backdrop-filter: blur(8px);
  align-items: center !important;
  gap: 12px !important;
  padding: 8px 4px !important;
  margin: 0 !important;
  box-sizing: border-box;
}
#dock {
  position: fixed !important;
  bottom: 0;
  left: 50%;
  transform: translateX(-50%);
  width: min(980px, 100%);
  z-index: 60;
  background: rgba(255, 255, 255, 0.9) !important;
  backdrop-filter: blur(10px);
  padding: 8px 14px 12px !important;
  box-sizing: border-box;
}
.pine-banner h1, .pine-banner p { margin: 0; color: #ffffff !important; }
.pine-banner h1 { font-size: 1.45rem; font-weight: 700; letter-spacing: -0.02em; }
.pine-banner .sub { margin-top: 3px; font-size: 0.95rem; color: #e7f6ef !important; }
#who-line, #who-line p, #who-line span {
  margin: 0 !important;
  color: #111111 !important;
  font-weight: 600 !important;
  text-align: right !important;
  background: transparent !important;
}
#harbor-chat, #harbor-chat > div, #harbor-chat .wrap, #harbor-chat .bubble-wrap,
#harbor-chat .message-wrap, #harbor-chat [data-testid="chatbot"], #harbor-chat [class*="scroll"] {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  height: auto !important;
  min-height: 0 !important;
  max-height: none !important;
  overflow: visible !important;
}
#harbor-chat .label-wrap, #harbor-chat label { display: none !important; }
#harbor-chat .prose, #harbor-chat .prose *, #harbor-chat .md, #harbor-chat .md *,
#harbor-chat .message p, #harbor-chat .message span, #harbor-chat .message li {
  color: #111111 !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
  line-height: 1.45 !important;
  background: transparent !important;
}
#harbor-chat .message {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}
#composer textarea, #composer input {
  color: #111111 !important;
  background: #ffffff !important;
  border-radius: 12px !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
}
button#start-over, button#enter-btn, button#back-btn,
#start-over button, #enter-btn button, #back-btn button {
  display: inline-flex !important;
  visibility: visible !important;
  opacity: 1 !important;
  background: #1f4d45 !important;
  color: #ffffff !important;
  border: none !important;
  border-radius: 10px !important;
  font-weight: 700 !important;
  min-height: 42px !important;
}
footer { display: none !important; }
#session-hold, #session-hold * { display: none !important; }
#fn-pop {
  position: fixed;
  top: 148px;
  right: max(12px, calc(50% - 476px));
  z-index: 70;
  width: 230px;
  max-height: 180px;
  overflow: hidden;
  display: none;
  background: transparent;
  color: #111111;
  border: 1px solid rgba(31, 77, 69, 0.28);
  border-radius: 12px;
  box-shadow: none;
  padding: 8px 10px 10px;
  font-family: "Nunito Sans", "Segoe UI", sans-serif;
}
#fn-pop.on { display: block; }
#fn-pop .fn-title {
  margin: 0;
  color: #1f4d45;
  font-size: 0.82rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
#fn-pop ol {
  margin: 6px 0 0;
  padding-left: 18px;
  color: #111111;
  font-size: 0.82rem;
  line-height: 1.35;
}
"""

PIN_JS = """
(() => {
  const pin = () => {
    const dock = document.querySelector("#dock");
    const dockH = dock ? dock.getBoundingClientRect().height : 160;
    const root = document.querySelector("#harbor-chat");
    const nodes = root ? root.querySelectorAll(".message") : [];
    const last = nodes.length ? nodes[nodes.length - 1] : root;
    if (!last) {
      window.scrollTo(0, document.body.scrollHeight);
      return;
    }
    const bottom = last.getBoundingClientRect().bottom + window.scrollY;
    const top = Math.max(0, bottom - window.innerHeight + dockH + 20);
    window.scrollTo({ top: top, behavior: "smooth" });
  };
  let seen = -1;
  const follow = () => {
    const root = document.querySelector("#harbor-chat");
    const count = root ? root.querySelectorAll(".message").length : 0;
    if (count === seen) return;
    seen = count;
    pin();
    setTimeout(pin, 60);
    setTimeout(pin, 240);
  };
  const watch = new MutationObserver(follow);
  const start = () => {
    watch.observe(document.body, { childList: true, subtree: true, characterData: true });
    follow();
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
    if state.get("city") and state.get("state"):
        bits.append(f"{state['city']}, {state['state']}")
    return " · ".join(bits) if bits else "Type in the box below."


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


def build_page(agent=None):
    del agent

    def respond(message, history, state, trail):
        message = " ".join((message or "").split())
        history = list(history or [])
        state = _ensure_session(state)
        trail = list(trail or [])
        if message.lower() in {"start over", "startover", "reset"}:
            _forget(state)
            blank = _ensure_session(fresh_state())
            opened = _opening()
            return opened, blank, _who(blank), "", [_snap(opened, blank)], _session_html(blank)
        if not message:
            return history, state, _who(state), "", trail, _session_html(state)
        history.append({"role": "user", "content": message})
        answer, state, _steps = turn(message, state, history)
        history.append({"role": "assistant", "content": answer})
        if state.pop("trim_chat", None):
            history = [{"role": "assistant", "content": answer}]
            trail = []
        trail.append(_snap(history, state))
        return history, state, _who(state), "", trail, _session_html(state)

    def reset(state):
        _forget(state)
        blank = _ensure_session(fresh_state())
        opened = _opening()
        return opened, blank, _who(blank), "", [_snap(opened, blank)], _session_html(blank)

    def boot(state):
        state = _ensure_session(state)
        return state, _session_html(state)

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
    with gr.Blocks(title="Harbor and Pine") as page:
        gr.HTML(
            """
            <div class="pine-banner">
              <h1>Harbor and Pine</h1>
              <p class="sub">Apartment/Rental Search and Maintenance Support Agent</p>
            </div>
            """
        )
        with gr.Row(elem_id="top-bar"):
            start_over = gr.Button("Start Over", elem_id="start-over", scale=0, min_width=160)
            who = gr.Markdown("Type in the box below.", elem_id="who-line")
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
        )
        with gr.Column(elem_id="dock"):
            message = gr.Textbox(
                show_label=False,
                placeholder="Write a message",
                lines=1,
                max_lines=4,
                elem_id="composer",
                autofocus=True,
                submit_btn=False,
                stop_btn=False,
            )
            with gr.Row():
                enter = gr.Button("Enter", elem_id="enter-btn", scale=1)
                back = gr.Button("Back 2-Step", elem_id="back-btn", scale=1)
        gate = gr.State(fresh_state())
        trail = gr.State([_snap(opened, fresh_state())])
        session_hold = gr.HTML("", elem_id="session-hold")
        outputs = [chatbot, gate, who, message, trail, session_hold]
        message.submit(respond, [message, chatbot, gate, trail], outputs)
        enter.click(respond, [message, chatbot, gate, trail], outputs)
        back.click(back_two, [chatbot, gate, trail], [chatbot, gate, who, trail])
        start_over.click(reset, [gate], outputs)
        page.load(boot, [gate], [gate, session_hold])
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