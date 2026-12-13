"""Local Harbor and Pine chat.

    uv run python run.py chat
"""

from __future__ import annotations

import os
import re
from datetime import datetime

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import gradio as gr
from dotenv import load_dotenv

from nightdesk.db import connect, insert_tenant, lookup_identity, tenant_profile, update_contact
from nightdesk.desk import ask, build_manager
from nightdesk.emailer import send_manager, send_saved, stage_email, visible_email
from nightdesk.guardrails import (
    REFUSAL,
    is_maintenance,
    is_off_topic,
    looks_like_apartment,
    looks_like_name,
    looks_like_phone,
)
from nightdesk.pdf_reader import lookup_vendor

load_dotenv()

GREETING = (
    "Harbor and Pine desk. I can only help with apartment maintenance. "
    "Please first verify by providing first name, last name and apartment number below "
    "to send your maintenance request. If you are first time user then provide first name, "
    "last name, apartment number, phone number and email to save a new tenant"
)
MANAGER_THANKS = (
    "Thank you for contacting Harbor and Pine. We will reach out in 24hr but for emergency "
    "please contact 911 or Harbor and Pine service support at 1-800-900-1000"
)
TICKET_RE = re.compile(r"ticket\D{0,12}(\d+)", re.I)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_EDIT = re.compile(r"^phone\s+(.+)$", re.I)
EMAIL_EDIT = re.compile(r"^email\s+(.+)$", re.I)
NAME_PART = re.compile(r"^[A-Za-z][A-Za-z'\-]{0,40}$")
CHAT_CSS = """
.gradio-container {
  background:
    radial-gradient(900px 220px at 8% -10%, #d7efe4 0%, transparent 55%),
    radial-gradient(700px 200px at 100% 0%, #d5e8f6 0%, transparent 50%),
    #f6f3ec !important;
  max-width: 1280px !important;
  width: 96% !important;
  margin: 0 auto !important;
  padding: 8px 12px !important;
}
.pine-banner {
  background: linear-gradient(120deg, #1d3b32 0%, #1f4d45 48%, #1d5c78 100%);
  border-radius: 14px;
  padding: 8px 16px;
}
.pine-banner p { margin: 0; color: #d7efe4 !important; letter-spacing: 0.12em; text-transform: uppercase; font-size: 0.68rem; }
.pine-banner h1 { margin: 0; color: #ffffff !important; font-size: 1.2rem; line-height: 1.2; }
.form, .gap, .row { gap: 6px !important; }
.block { margin: 0 !important; padding: 2px 4px !important; }
#resident-line { margin: 2px 0 !important; padding: 0 !important; min-height: 0 !important; }
#resident-line, #resident-line .prose, #resident-line p {
  margin: 0 !important; padding: 0 8px !important; min-height: 0 !important;
  color: #1c1917 !important; background: transparent !important; line-height: 1.3 !important;
}
label { margin-bottom: 0 !important; }
label span { font-size: 0.72rem !important; }
input, textarea { min-height: 32px !important; padding: 4px 8px !important; font-size: 0.9rem !important; }
#start-over { max-width: 128px !important; }
.pine-btn button, button.pine-btn {
  border: none !important;
  border-radius: 999px !important;
  min-height: 32px !important;
  background: #e4e7e4 !important;
  color: #7a7a7a !important;
}
.pine-btn button:not(:disabled), button.pine-btn:not(:disabled) {
  background: #1f4d45 !important;
  color: #ffffff !important;
}
.pine-btn button:not(:disabled):hover, button.pine-btn:not(:disabled):hover {
  background: #17382f !important;
}
#harbor-chat, #harbor-chat .wrapper, #harbor-chat .bubble-wrap, #harbor-chat .message-row,
#harbor-chat .message, #harbor-chat .message-content {
  background: #ffffff !important; border: none !important; box-shadow: none !important;
  max-width: 100% !important;
}
#harbor-chat {
  border: 1px solid #e4ece7 !important;
  border-radius: 14px !important;
  overflow-x: hidden !important;
  overflow-y: auto !important;
}
#harbor-chat .message-row, #harbor-chat .message { max-width: 100% !important; }
#harbor-chat .prose, #harbor-chat .prose *, #harbor-chat .md, #harbor-chat .md *,
#harbor-chat .message p, #harbor-chat .message span {
  color: #1c1917 !important;
  background: #d9ecff !important;
  border-radius: 10px !important;
  padding: 6px 10px !important;
  display: inline-block !important;
  width: auto !important;
  max-width: 100% !important;
  white-space: normal !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  box-sizing: border-box !important;
}
"""


def fresh_gate() -> dict:
    return {
        "phase": "identify", "name": "", "first": "", "last": "",
        "apartment": "", "phone": "", "email": "", "tenant_id": None, "session_id": "",
    }


def ticket_from_text(text: str) -> int | None:
    found = TICKET_RE.findall(text or "")
    return int(found[-1]) if found else None


def good_part(value: str) -> bool:
    return NAME_PART.fullmatch(value.strip()) is not None and looks_like_name(value.strip())


def plain_text(content) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(getattr(item, "text", "") or getattr(item, "content", "")))
        text = "\n".join(parts)
    else:
        text = str(getattr(content, "text", "") or getattr(content, "content", "") or content)
    return text.replace("**", "").strip()


def snapshot(history, resident_name: str) -> str:
    who_user = resident_name.strip() or "Resident"
    lines = []
    for item in history or []:
        if isinstance(item, dict):
            role = item.get("role")
            content = item.get("content", "")
        else:
            role = getattr(item, "role", None)
            content = getattr(item, "content", "")
        text = plain_text(content)
        if not text or text.startswith("To:"):
            continue
        who = who_user if role == "user" else "Agent"
        lines.append(f"{who}: {text}")
    return "\n\n".join(lines)


def profile_view(row: dict | None, note: str = "") -> str:
    if row is None:
        return note or "Not verified yet."
    first = row.get("first_name") or row["full_name"].split()[0]
    last = row.get("last_name") or " ".join(row["full_name"].split()[1:])
    body = (
        f"**Verified:** {first} {last}, apartment {row['apartment']}, "
        f"phone {row['phone']}, email {row['email']}"
    )
    return f"{body} — {note}" if note else body


def names_update(first: str, last: str, apartment: str, editable: bool):
    return (
        gr.update(value=first, interactive=editable),
        gr.update(value=last, interactive=editable),
        gr.update(value=apartment, interactive=editable),
    )


def next_step_for(kind: str, summary: str, emergency: int) -> str | None:
    if kind == "parking":
        return summary
    section = {"water": "water", "electrical": "electrical"}.get(kind)
    if kind == "lockout":
        section = "locksmith" if emergency else "office"
    if section is None:
        return None
    hit = lookup_vendor(section)
    if not hit.found or not hit.name or not hit.phone:
        return None
    return f"{hit.name}, {hit.phone}"


def load_ticket(ticket_id: int):
    with connect() as conn:
        return conn.execute(
            """
            SELECT t.kind, t.summary, t.emergency, n.full_name, n.apartment, n.email
            FROM tickets t JOIN tenants n ON n.id = t.tenant_id
            WHERE t.id = ?
            """,
            (ticket_id,),
        ).fetchone()


def add_turn(history, message, answer):
    history.append({"role": "user", "content": message})
    history.append({"role": "assistant", "content": answer})
    return history


def idle_button():
    return gr.update(value="Stage email, do not send", interactive=False)


def stage_button_on():
    return gr.update(value="Stage email, do not send", interactive=True)


def chat_locked():
    off = gr.update(interactive=False)
    return (off, off, off, off, off, off, idle_button(), off, off)


def chat_ready():
    on = gr.update(interactive=True)
    return (on, on, on, on, on, on, idle_button(), on, on)


def build_page(agent):
    def verify(first, last, apartment, gate):
        gate = dict(gate or fresh_gate())
        first, last, apartment = (first or "").strip(), (last or "").strip(), (apartment or "").strip()
        locked_phone = gr.update(value="", interactive=False)
        if not good_part(first) or not good_part(last) or not looks_like_apartment(apartment):
            text = "Enter a first name, a last name, and an apartment such as 4B."
            return (text, gate, *names_update(first, last, apartment, True), locked_phone, locked_phone, gr.update(interactive=False), *chat_locked())
        hit = lookup_identity(first, last, apartment)
        if hit.status == "matched" and hit.tenant_id is not None:
            row = tenant_profile(hit.tenant_id)
            gate.update(
                phase="ready", tenant_id=hit.tenant_id, first=row["first_name"], last=row["last_name"],
                name=row["full_name"], apartment=row["apartment"], phone=row["phone"], email=row["email"],
                session_id=gate.get("session_id") or "gradio-" + datetime.now().strftime("%Y%m%d-%H%M%S"),
            )
            return (
                profile_view(row), gate,
                *names_update(row["first_name"], row["last_name"], row["apartment"], False),
                gr.update(value=row["phone"], interactive=False),
                gr.update(value=row["email"], interactive=False),
                gr.update(interactive=False),
                *chat_ready(),
            )
        if hit.status == "other_apartment":
            text = f"{hit.full_name} is already registered in apartment {hit.other_apartment}. A second apartment was not created."
            return (text, gate, *names_update(first, last, apartment, True), locked_phone, locked_phone, gr.update(interactive=False), *chat_locked())
        if hit.status == "apartment_taken":
            text = f"Apartment {apartment} belongs to {hit.full_name}. Enter your own apartment."
            return (text, gate, *names_update(first, last, apartment, True), locked_phone, locked_phone, gr.update(interactive=False), *chat_locked())
        gate.update(phase="register", first=first, last=last, apartment="".join(apartment.split()).upper())
        text = "No matching resident. Enter a phone number and email, then save the new tenant."
        on = gr.update(value="", interactive=True)
        return (text, gate, *names_update(first, last, gate["apartment"], True), on, on, gr.update(interactive=True), *chat_locked())

    def register(phone, email, gate):
        gate = dict(gate or fresh_gate())
        unchanged = (gr.update(), gr.update(), gr.update(), gr.update(), gr.update(), gr.update())
        if gate.get("phase") != "register":
            return (profile_view(None, "Verify your name and apartment first."), gate, *unchanged, *chat_locked())
        phone, email = (phone or "").strip(), (email or "").strip()
        if not looks_like_phone(phone) or EMAIL_RE.fullmatch(email) is None:
            return (profile_view(None, "Enter a real phone number and email before saving."), gate, *unchanged, *chat_locked())
        try:
            tenant_id = insert_tenant(f"{gate['first']} {gate['last']}", gate["apartment"], phone, email)
        except ValueError as exc:
            return (str(exc), gate, *unchanged, *chat_locked())
        row = tenant_profile(tenant_id)
        gate.update(
            phase="ready", tenant_id=tenant_id, name=row["full_name"], first=row["first_name"],
            last=row["last_name"], apartment=row["apartment"], phone=row["phone"], email=row["email"],
            session_id=gate.get("session_id") or "gradio-" + datetime.now().strftime("%Y%m%d-%H%M%S"),
        )
        return (
            profile_view(row, "The new tenant is saved."), gate,
            *names_update(row["first_name"], row["last_name"], row["apartment"], False),
            gr.update(value=row["phone"], interactive=False),
            gr.update(value=row["email"], interactive=False),
            gr.update(interactive=False),
            *chat_ready(),
        )

    def reply(message, history, gate, ticket_text, email_text):
        message = (message or "").strip()
        history = list(history or [])
        gate = dict(gate or fresh_gate())
        row = tenant_profile(int(gate["tenant_id"])) if gate.get("tenant_id") else None
        shown = profile_view(row)
        if gate.get("phase") != "ready":
            return history, gate, ticket_text, email_text, message, gr.update(), shown
        if not message:
            return history, gate, ticket_text, email_text, "", gr.update(), shown
        phone_edit = PHONE_EDIT.fullmatch(message)
        email_edit = EMAIL_EDIT.fullmatch(message)
        if phone_edit or email_edit:
            if phone_edit:
                row = update_contact(int(gate["tenant_id"]), phone=phone_edit.group(1))
            else:
                typed = email_edit.group(1).strip()
                if EMAIL_RE.fullmatch(typed) is None:
                    add_turn(history, message, "That is not an email address. Nothing was changed.")
                    return history, gate, ticket_text, email_text, "", gr.update(), shown
                row = update_contact(int(gate["tenant_id"]), email=typed)
            gate["phone"] = row["phone"]
            gate["email"] = row["email"]
            add_turn(history, message, "Saved.")
            return history, gate, ticket_text, row["email"], "", gr.update(), profile_view(row, "Contact updated.")
        if is_off_topic(message) or not is_maintenance(message):
            add_turn(history, message, REFUSAL)
            return history, gate, ticket_text, email_text, "", gr.update(), shown
        answer = ask(
            agent, gate["session_id"],
            f"Verified resident {gate['name']}, apartment {gate['apartment']}. {message}",
        )
        add_turn(history, message, answer)
        found = ticket_from_text(answer)
        if found is None:
            return history, gate, ticket_text, email_text, "", gr.update(), shown
        ticket = load_ticket(found)
        if ticket is None:
            return history, gate, str(found), email_text, "", gr.update(), shown
        on_file = ticket["email"] or gate.get("email") or ""
        history.append({"role": "assistant", "content": f"Ticket {found} is ready. You can email this maintenance request."})
        return history, gate, str(found), on_file, "", stage_button_on(), shown

    def use_ticket(history, ticket_text, email_text, gate):
        history = list(history or [])
        if (gate or {}).get("phase") != "ready":
            history.append({"role": "assistant", "content": "Verify the resident before looking up a ticket."})
            return history, ticket_text, email_text, idle_button()
        ticket_id = ticket_from_text(f"ticket {ticket_text}") if (ticket_text or "").strip() else None
        if ticket_id is None:
            history.append({"role": "assistant", "content": "Enter a ticket number first."})
            return history, ticket_text, email_text, idle_button()
        row = load_ticket(ticket_id)
        if row is None:
            history.append({"role": "assistant", "content": f"Ticket {ticket_id} is not in the database."})
            return history, ticket_text, email_text, idle_button()
        history.append({"role": "assistant", "content": f"Ticket {ticket_id} belongs to {row['full_name']} in {row['apartment']}."})
        return history, str(ticket_id), row["email"] or "", stage_button_on()

    def on_mail(history, ticket_text, typed_email, outbox_id, mode, gate):
        history = list(history or [])
        if (gate or {}).get("phase") != "ready":
            history.append({"role": "assistant", "content": "Verify the resident before emailing a maintenance request."})
            return history, ticket_text or "", None, "stage", idle_button()
        if mode == "send" and outbox_id:
            history.append({"role": "assistant", "content": send_saved(int(outbox_id))})
            return history, str(ticket_text or ""), outbox_id, "send", gr.update(value="Send email", interactive=False)
        ticket_id = ticket_from_text(f"ticket {ticket_text}") if (ticket_text or "").strip() else None
        if ticket_id is None:
            blob = "\n".join(str(item.get("content", "")) for item in history if isinstance(item, dict))
            ticket_id = ticket_from_text(blob)
        if ticket_id is None:
            history.append({"role": "assistant", "content": "No ticket yet. Nothing was staged."})
            return history, ticket_text or "", None, "stage", idle_button()
        row = load_ticket(ticket_id)
        if row is None:
            history.append({"role": "assistant", "content": f"Ticket {ticket_id} is not in the database."})
            return history, str(ticket_id), None, "stage", idle_button()
        step = next_step_for(row["kind"], row["summary"], int(row["emergency"]))
        if not step:
            history.append({"role": "assistant", "content": "No next step in the packet. Nothing was staged."})
            return history, str(ticket_id), None, "stage", stage_button_on()
        staged = stage_email(
            row["full_name"], row["apartment"], ticket_id, row["email"], typed_email,
            row["summary"], step, snapshot(history, row["full_name"]), "",
        )
        if not staged.ok or staged.outbox_id is None:
            history.append({"role": "assistant", "content": staged.message})
            return history, str(ticket_id), None, "stage", stage_button_on()
        with connect() as conn:
            saved = conn.execute(
                "SELECT to_email, subject, body FROM outbox WHERE id = ?",
                (staged.outbox_id,),
            ).fetchone()
        history.append({"role": "assistant", "content": visible_email(saved["to_email"], saved["subject"], saved["body"])})
        return history, str(ticket_id), int(staged.outbox_id), "send", gr.update(value="Send email", interactive=True)

    def tell_manager(text, gate, ticket_text):
        text = (text or "").strip()
        if not text or is_off_topic(text) or not is_maintenance(text):
            raise gr.Error(
                "Only a maintenance request can be sent to the property manager. Rewrite the request and try again."
            )
        gate = gate or {}
        if gate.get("phase") != "ready":
            raise gr.Error("Verify your first name, last name, and apartment first.")
        ticket_id = ticket_from_text(f"ticket {ticket_text}") if (ticket_text or "").strip() else None
        ticket_line = f"Ticket: {ticket_id}\n" if ticket_id else ""
        body = (
            f"Maintenance request from {gate.get('name')}, apartment {gate.get('apartment')}.\n"
            f"Phone: {gate.get('phone')}\nResident email: {gate.get('email')}\n{ticket_line}\n{text}"
        )
        send_manager("Harbor and Pine maintenance request", body)
        return MANAGER_THANKS

    def reset_chat():
        blank = gr.update(value="", interactive=True)
        off = gr.update(value="", interactive=False)
        return (
            [{"role": "assistant", "content": GREETING}],
            fresh_gate(),
            profile_view(None),
            blank, blank, blank,
            off, off, gr.update(interactive=False),
            *chat_locked(),
            "",
            None,
            "stage",
        )

    with gr.Blocks(title="Harbor and Pine") as page:
        gr.HTML(
            """
            <div class="pine-banner">
              <p>Everett, Washington</p>
              <h1>Harbor and Pine, Everett. Maintenance requests only</h1>
            </div>
            """
        )
        start_over = gr.Button("Start over", elem_id="start-over", elem_classes=["pine-btn"], scale=0)
        chatbot = gr.Chatbot(value=[{"role": "assistant", "content": GREETING}], height=480, elem_id="harbor-chat")
        profile = gr.Markdown("Not verified yet.", elem_id="resident-line")
        with gr.Row():
            first_box = gr.Textbox(label="First name", lines=1, scale=2)
            last_box = gr.Textbox(label="Last name", lines=1, scale=2)
            apt_box = gr.Textbox(label="Apartment", lines=1, scale=1)
            verify_btn = gr.Button("Verify", elem_classes=["pine-btn"], scale=1)
        with gr.Row():
            phone_box = gr.Textbox(label="Phone for a new tenant", lines=1, interactive=False, scale=2)
            reg_email = gr.Textbox(label="Email for a new tenant", lines=1, interactive=False, scale=2)
            register_btn = gr.Button("Save new tenant", elem_classes=["pine-btn"], interactive=False, scale=1)
        with gr.Row():
            message = gr.Textbox(label="Message", placeholder="Please enter your request here", lines=1, interactive=False, scale=6)
            send = gr.Button("Enter", elem_classes=["pine-btn"], interactive=False, scale=1)
        with gr.Row():
            ticket_box = gr.Textbox(label="Ticket number", lines=1, interactive=False, scale=2)
            ticket_enter = gr.Button("Enter", elem_classes=["pine-btn"], interactive=False, scale=1)
            email = gr.Textbox(label="Email me the maintenance request", lines=1, interactive=False, scale=3)
            email_enter = gr.Button("Enter", elem_classes=["pine-btn"], interactive=False, scale=1)
            mail_button = gr.Button("Stage email, do not send", elem_classes=["pine-btn"], interactive=False, scale=2)
        with gr.Row():
            manager_box = gr.Textbox(
                label="Send email to property manager",
                placeholder="Please enter your request here",
                lines=1,
                interactive=False,
                scale=6,
            )
            manager_enter = gr.Button("Enter", elem_classes=["pine-btn"], interactive=False, scale=1)
        manager_status = gr.Markdown("")
        gate = gr.State(None)
        outbox_id = gr.State(None)
        mail_mode = gr.State("stage")
        identity_outputs = [
            profile, gate, first_box, last_box, apt_box, phone_box, reg_email, register_btn,
            message, send, ticket_box, ticket_enter, email, email_enter, mail_button, manager_box, manager_enter,
        ]
        verify_btn.click(verify, [first_box, last_box, apt_box, gate], identity_outputs)
        register_btn.click(register, [phone_box, reg_email, gate], identity_outputs)
        reply_outputs = [chatbot, gate, ticket_box, email, message, mail_button, profile]
        send.click(reply, [message, chatbot, gate, ticket_box, email], reply_outputs)
        message.submit(reply, [message, chatbot, gate, ticket_box, email], reply_outputs)
        ticket_enter.click(use_ticket, [chatbot, ticket_box, email, gate], [chatbot, ticket_box, email, mail_button])
        ticket_box.submit(use_ticket, [chatbot, ticket_box, email, gate], [chatbot, ticket_box, email, mail_button])
        mail_inputs = [chatbot, ticket_box, email, outbox_id, mail_mode, gate]
        mail_outputs = [chatbot, ticket_box, outbox_id, mail_mode, mail_button]
        email_enter.click(on_mail, mail_inputs, mail_outputs)
        email.submit(on_mail, mail_inputs, mail_outputs)
        mail_button.click(on_mail, mail_inputs, mail_outputs)
        manager_enter.click(tell_manager, [manager_box, gate, ticket_box], [manager_status])
        manager_box.submit(tell_manager, [manager_box, gate, ticket_box], [manager_status])
        start_over.click(
            reset_chat,
            None,
            [
                chatbot, gate, profile, first_box, last_box, apt_box,
                phone_box, reg_email, register_btn,
                message, send, ticket_box, ticket_enter, email, email_enter, mail_button, manager_box, manager_enter,
                manager_status, outbox_id, mail_mode,
            ],
        )
    return page


def main() -> None:
    key = os.getenv("OPENAI_API_KEY") or ""
    if not key.startswith("sk-"):
        raise SystemExit("OPENAI_API_KEY is missing from .env. Do not paste the key into chat.")
    build_page(build_manager()).launch(server_name="127.0.0.1", server_port=7860, inbrowser=True, css=CHAT_CSS)


if __name__ == "__main__":
    main()