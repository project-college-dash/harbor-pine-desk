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
html, body, gradio-app {
  background: #ffffff !important;
  height: 100% !important;
  max-height: 100dvh !important;
  overflow: hidden !important;
}
.gradio-container .app, .gradio-container .main, .gradio-container .wrap,
.gradio-container .contain, .gradio-container .form {
  background: #ffffff !important;
  color: #1c1c1c !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
  min-height: 0 !important;
}
.gradio-container {
  max-width: 920px !important;
  width: min(920px, calc(100% - 28px)) !important;
  margin: 0 auto !important;
  padding: 16px 0 10px !important;
  box-sizing: border-box !important;
  display: flex !important;
  flex-direction: column !important;
  gap: 8px !important;
  height: 100dvh !important;
  max-height: 100dvh !important;
  overflow: hidden !important;
  background: #ffffff !important;
  color: #1c1c1c !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
}
#banner-slot, #banner-slot > .html-container, #banner-slot .prose {
  display: block !important;
  visibility: visible !important;
  opacity: 1 !important;
  height: auto !important;
  min-height: 86px !important;
  max-height: none !important;
  flex: 0 0 auto !important;
  overflow: visible !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  margin: 0 !important;
}
.pine-banner {
  background: #385750 !important;
  border-radius: 16px !important;
  padding: 16px 22px 15px !important;
  box-sizing: border-box !important;
}
.pine-banner h1 {
  margin: 0 !important;
  padding: 0 !important;
  color: #ffffff !important;
  background: transparent !important;
  font-size: 1.55rem !important;
  font-weight: 700 !important;
  letter-spacing: -0.02em !important;
  line-height: 1.2 !important;
}
.pine-banner .sub {
  margin: 3px 0 0 !important;
  color: #f3f7f6 !important;
  font-size: 1.02rem !important;
  font-weight: 500 !important;
  line-height: 1.3 !important;
}
#top-bar {
  position: static !important;
  transform: none !important;
  width: 100% !important;
  flex: 0 0 auto !important;
  min-height: 46px !important;
  height: auto !important;
  z-index: 2;
  background: transparent !important;
  align-items: center !important;
  flex-wrap: nowrap !important;
  gap: 12px !important;
  padding: 2px 0 0 !important;
  margin: 0 !important;
  border: none !important;
  box-shadow: none !important;
  box-sizing: border-box;
}
#dock {
  position: static !important;
  transform: none !important;
  width: 100% !important;
  flex: 0 0 auto !important;
  z-index: 4 !important;
  background: #ffffff !important;
  padding: 2px 0 4px !important;
  margin: 0 !important;
  border: none !important;
  box-shadow: none !important;
  box-sizing: border-box !important;
  gap: 10px !important;
}
#action-row, #action-row > div {
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  gap: 12px !important;
  width: 100% !important;
  margin: 0 !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}
#enter-btn { flex: 1 1 44% !important; min-width: 0 !important; }
#back-btn { flex: 1 1 56% !important; min-width: 0 !important; }
#who-line, #who-line p, #who-line span {
  margin: 0 !important;
  color: #1c1c1c !important;
  font-weight: 600 !important;
  font-size: 0.98rem !important;
  text-align: right !important;
  background: transparent !important;
  white-space: nowrap !important;
  overflow: hidden !important;
  text-overflow: ellipsis !important;
}
#who-line { flex: 1 1 auto !important; min-width: 0 !important; padding: 0 !important; border: none !important; }
#start-over { flex: 0 0 auto !important; width: auto !important; max-width: 168px !important; }
#harbor-chat {
  flex: 1 1 auto !important;
  height: auto !important;
  max-height: 100% !important;
  min-height: 0 !important;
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
#harbor-chat .label-wrap, #harbor-chat label { display: none !important; }
#harbor-chat .prose, #harbor-chat .prose *, #harbor-chat .md, #harbor-chat .md *,
#harbor-chat .message, #harbor-chat .message p, #harbor-chat .message span, #harbor-chat .message li,
#harbor-chat button.message, #harbor-chat [class*="message"] {
  color: #1c1c1c !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
  line-height: 1.45 !important;
  background: transparent !important;
}
#harbor-chat .message, #harbor-chat .bubble, #harbor-chat [class*="bubble"],
#harbor-chat [class*="message"] {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}
#composer, #composer .wrap, #composer .input-container {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
}
#composer textarea, #composer input {
  color: #1c1c1c !important;
  background: #ffffff !important;
  border: 1px solid #e2e2e2 !important;
  border-radius: 12px !important;
  font-family: "Nunito Sans", "Segoe UI", sans-serif !important;
  font-size: 1rem !important;
  min-height: 48px !important;
  box-shadow: none !important;
}
button#start-over, button#enter-btn, button#back-btn,
#start-over button, #enter-btn button, #back-btn button {
  display: inline-flex !important;
  visibility: visible !important;
  opacity: 1 !important;
  background: #385750 !important;
  color: #ffffff !important;
  border: none !important;
  border-radius: 12px !important;
  font-weight: 700 !important;
  font-size: 1rem !important;
  min-height: 48px !important;
  box-shadow: none !important;
}
#start-over button { padding: 0 22px !important; min-width: 132px !important; }
footer { display: none !important; }
#session-hold, #session-hold * { display: none !important; height: 0 !important; margin: 0 !important; padding: 0 !important; }
#fn-pop {
  position: fixed;
  top: 168px;
  left: calc(50% + 476px);
  right: auto;
  z-index: 70;
  width: min(220px, calc(50vw - 490px));
  max-height: 180px;
  overflow: hidden;
  display: none;
  box-sizing: border-box;
  background: transparent;
  color: #1c1c1c;
  border: 1px solid rgba(56, 87, 80, 0.28);
  border-radius: 12px;
  box-shadow: none;
  padding: 8px 10px 10px;
  font-family: "Nunito Sans", "Segoe UI", sans-serif;
}
#fn-pop.on { display: block; }
#fn-pop.compact {
  top: auto;
  left: auto;
  right: 8px;
  bottom: 12px;
  width: 128px;
  max-height: 96px;
  padding: 4px 6px 6px;
}
#fn-pop .fn-title {
  margin: 0;
  color: #385750;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
#fn-pop ol {
  margin: 6px 0 0;
  padding-left: 18px;
  color: #1c1c1c;
  font-size: 0.8rem;
  line-height: 1.35;
}
#fn-pop.compact .fn-title { font-size: 0.66rem; }
#fn-pop.compact ol { margin-top: 3px; padding-left: 14px; font-size: 0.66rem; line-height: 1.25; }
@media (max-width: 720px) {
  .gradio-container { width: calc(100% - 16px) !important; max-width: 100% !important; padding-top: 8px !important; gap: 6px !important; }
  .pine-banner { border-radius: 12px !important; padding: 10px 12px 9px !important; }
  .pine-banner h1 { font-size: 1.05rem !important; }
  .pine-banner .sub { font-size: 0.78rem !important; }
  #banner-slot, #banner-slot > .html-container, #banner-slot .prose { min-height: 64px !important; }
  #top-bar { min-height: 40px !important; gap: 8px !important; }
  #who-line, #who-line p, #who-line span { font-size: 0.75rem !important; }
  button#start-over, button#enter-btn, button#back-btn,
  #start-over button, #enter-btn button, #back-btn button {
    min-height: 40px !important;
    font-size: 0.86rem !important;
    border-radius: 10px !important;
  }
  #start-over button { min-width: 96px !important; padding: 0 12px !important; }
  #composer textarea, #composer input { font-size: 16px !important; min-height: 42px !important; }
}
"""

PIN_JS = """
(() => {
  const old = document.getElementById("hp-fixed-banner");
  if (old) old.remove();
  let fitting = false;
  const keepBanner = () => {
    const slot = document.querySelector("#banner-slot");
    if (!slot) return 0;
    slot.style.setProperty("display", "block", "important");
    slot.style.setProperty("visibility", "visible", "important");
    slot.style.setProperty("opacity", "1", "important");
    slot.style.setProperty("height", "auto", "important");
    slot.style.setProperty("min-height", window.innerWidth < 720 ? "64px" : "86px", "important");
    slot.style.setProperty("max-height", "none", "important");
    slot.style.setProperty("flex", "0 0 auto", "important");
    slot.style.setProperty("overflow", "visible", "important");
    return slot.offsetHeight || (window.innerWidth < 720 ? 64 : 86);
  };
  const fit = () => {
    if (fitting) return;
    fitting = true;
    try {
      keepBanner();
      const bar = document.querySelector("#top-bar");
      const dock = document.querySelector("#dock");
      const chat = document.querySelector("#harbor-chat");
      const pop = document.querySelector("#fn-pop");
      const view = window.visualViewport;
      const vh = Math.floor((view && view.height) || window.innerHeight || 640);
      if (bar) {
        bar.style.setProperty("flex", "0 0 auto", "important");
        bar.style.setProperty("height", "auto", "important");
      }
      if (dock) {
        dock.style.setProperty("flex", "0 0 auto", "important");
        dock.style.setProperty("height", "auto", "important");
      }
      const dockH = Math.max((dock && dock.scrollHeight) || 0, 118);
      const top = chat ? Math.ceil(chat.getBoundingClientRect().top) : 200;
      const h = Math.max(120, vh - top - dockH - 18);
      document.documentElement.style.setProperty("--chat-h", h + "px");
      document.documentElement.style.setProperty("--dock-h", dockH + "px");
      if (chat) {
        chat.style.setProperty("height", h + "px", "important");
        chat.style.setProperty("max-height", h + "px", "important");
        chat.style.setProperty("min-height", "0", "important");
        chat.style.setProperty("flex", "0 0 auto", "important");
        chat.style.setProperty("overflow", "hidden", "important");
      }
      if (pop) pop.classList.toggle("compact", window.innerWidth < 1180);
    } finally {
      fitting = false;
    }
  };
  const scroller = () => {
    const root = document.querySelector("#harbor-chat");
    if (!root) return null;
    const nodes = [root, ...root.querySelectorAll("div")];
    return nodes.reverse().find((node) => node.scrollHeight > node.clientHeight + 8) || root;
  };
  const pin = () => {
    const box = scroller();
    if (!box) return;
    box.scrollTop = box.scrollHeight;
  };
  let seen = -1;
  const watch = new MutationObserver(() => {
    const root = document.querySelector("#harbor-chat");
    const count = root ? root.querySelectorAll(".message").length : 0;
    if (count === seen) return;
    seen = count;
    pin();
    setTimeout(pin, 60);
    setTimeout(pin, 240);
  });
  const start = () => {
    fit();
    const root = document.querySelector("#harbor-chat");
    if (root) watch.observe(root, { childList: true, subtree: true });
    else watch.observe(document.body, { childList: true, subtree: true });
    window.addEventListener("resize", fit);
    if (window.visualViewport) window.visualViewport.addEventListener("resize", fit);
    setInterval(fit, 1000);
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
    banner = """
            <div class="pine-banner">
              <h1>Harbor and Pine</h1>
              <p class="sub">Apartment/Rental Search and Maintenance Support Agent</p>
            </div>
            """
    with gr.Blocks(title="Harbor and Pine", fill_height=True) as page:
        gr.HTML(
            banner,
            elem_id="banner-slot",
            padding=False,
            container=False,
            min_height=86,
        )
        with gr.Row(elem_id="top-bar"):
            start_over = gr.Button("Start Over", elem_id="start-over", scale=0, min_width=140)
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
            scale=1,
        )
        with gr.Column(elem_id="dock", scale=0):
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
            with gr.Row(elem_id="action-row"):
                enter = gr.Button("Enter", elem_id="enter-btn", scale=5, min_width=0)
                back = gr.Button("Back 2-Step", elem_id="back-btn", scale=6, min_width=0)
        gate = gr.State(fresh_state())
        trail = gr.State([_snap(opened, fresh_state())])
        session_hold = gr.HTML("", elem_id="session-hold")
        outputs = [chatbot, gate, who, message, trail, session_hold]
        message.submit(respond, [message, chatbot, gate, trail], outputs)
        enter.click(respond, [message, chatbot, gate, trail], outputs)
        back.click(back_two, [chatbot, gate, trail], [chatbot, gate, who, trail])
        start_over.click(reset, [gate], outputs)
        chatbot.clear(reset, [gate], outputs)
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