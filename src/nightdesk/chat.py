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

from nightdesk.db import connect, find_tenant, insert_tenant, tenant_profile, update_contact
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

GREETING = "Harbor and Pine desk. I can only help with apartment maintenance. What is your full name?"
TICKET_RE = re.compile(r"ticket\D{0,12}(\d+)", re.I)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_EDIT = re.compile(r"^phone\s+(.+)$", re.I)
EMAIL_EDIT = re.compile(r"^email\s+(.+)$", re.I)
CHAT_CSS = """
.gradio-container {
  background:
    radial-gradient(900px 280px at 10% -10%, #d7efe4 0%, transparent 55%),
    radial-gradient(700px 240px at 100% 0%, #d5e8f6 0%, transparent 50%),
    #f6f3ec !important;
  max-width: 920px !important;
  margin: 0 auto !important;
  padding: 18px !important;
}
.pine-banner {
  background: linear-gradient(120deg, #1d3b32 0%, #1f4d45 48%, #1d5c78 100%);
  border-radius: 20px;
  padding: 22px 26px 18px;
  box-shadow: 0 12px 30px rgba(29, 59, 50, 0.18);
}
.pine-banner p {
  margin: 0 0 6px;
  color: #d7efe4 !important;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  font-size: 0.75rem;
}
.pine-banner h1 {
  margin: 0;
  color: #ffffff !important;
  font-size: 1.7rem;
  line-height: 1.25;
}
#harbor-chat,
#harbor-chat .wrapper,
#harbor-chat .bubble-wrap,
#harbor-chat .message-row,
#harbor-chat .message,
#harbor-chat .message-content {
  background: #ffffff !important;
  border: none !important;
  box-shadow: none !important;
}
#harbor-chat {
  border: 1px solid #e4ece7 !important;
  border-radius: 18px !important;
  overflow-x: auto !important;
}
#harbor-chat .prose,
#harbor-chat .prose *,
#harbor-chat .md,
#harbor-chat .md *,
#harbor-chat .message p,
#harbor-chat .message span {
  color: #1c1917 !important;
  background: #d9ecff !important;
  border-radius: 12px !important;
  padding: 8px 12px !important;
  display: inline-block !important;
  width: auto !important;
  max-width: none !important;
  white-space: nowrap !important;
}
button {
  border-radius: 999px !important;
}
button:hover {
  transform: translateY(-1px);
}
"""


def fresh_gate() -> dict:
    return {
        "phase": "name",
        "name": "",
        "apartment": "",
        "phone": "",
        "email": "",
        "tenant_id": None,
        "session_id": "",
    }


def ticket_from_text(text: str) -> int | None:
    found = TICKET_RE.findall(text or "")
    return int(found[-1]) if found else None


def snapshot(history) -> str:
    lines = []
    for item in history or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("content", "")).strip()
        if not text or text.startswith("From:"):
            continue
        who = "Resident" if item.get("role") == "user" else "Desk"
        lines.append(f"{who}: {text}")
    return "\n".join(lines)


def profile_text(row: dict, *, confirmed: bool) -> str:
    body = (
        f"Name: {row['full_name']}\n"
        f"Apartment: {row['apartment']}\n"
        f"Email: {row['email']}\n"
        f"Phone: {row['phone']}"
    )
    if confirmed:
        return (
            "You are confirmed.\n"
            + body
            + "\nTell me the maintenance problem: water, electrical, lockout, or parking.\n"
            "To change the record, type phone (425) 555-0100 or email name@example.com."
        )
    return "Please confirm this tenant record:\n" + body + "\nReply yes if this is you, or no if it is not."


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
            FROM tickets t
            JOIN tenants n ON n.id = t.tenant_id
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


def build_page(agent):
    def reply(message, history, gate, ticket_text, email_text):
        message = (message or "").strip()
        history = list(history or [])
        gate = dict(gate or fresh_gate())
        if not message:
            return history, gate, ticket_text, email_text, "", gr.update()
        if not gate.get("session_id"):
            gate["session_id"] = "gradio-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        phase = gate.get("phase", "name")

        if phase == "name":
            if is_off_topic(message) or not looks_like_name(message):
                add_turn(history, message, REFUSAL + " What is your full name?")
                return history, gate, ticket_text, email_text, "", gr.update()
            gate["name"] = " ".join(message.split())
            gate["phase"] = "apartment"
            add_turn(history, message, "What is your apartment number?")
            return history, gate, ticket_text, email_text, "", gr.update()

        if phase == "apartment":
            if is_off_topic(message) or not looks_like_apartment(message):
                add_turn(history, message, REFUSAL + " What is your apartment number?")
                return history, gate, ticket_text, email_text, "", gr.update()
            gate["apartment"] = "".join(message.split()).upper()
            gate["phase"] = "phone"
            add_turn(history, message, "What phone number should I use?")
            return history, gate, ticket_text, email_text, "", gr.update()

        if phase == "phone":
            if is_off_topic(message) or not looks_like_phone(message):
                add_turn(history, message, REFUSAL + " What phone number should I use?")
                return history, gate, ticket_text, email_text, "", gr.update()
            gate["typed_phone"] = message.strip()
            gate["phase"] = "email"
            add_turn(history, message, "What email address should I use?")
            return history, gate, ticket_text, email_text, "", gr.update()

        if phase == "email":
            if is_off_topic(message) or EMAIL_RE.fullmatch(message) is None:
                add_turn(history, message, REFUSAL + " What email address should I use?")
                return history, gate, ticket_text, email_text, "", gr.update()
            gate["typed_email"] = message.strip()
            hit = find_tenant(gate["name"], gate["apartment"])
            if hit.status == "matched" and hit.tenant_id is not None:
                row = tenant_profile(hit.tenant_id)
                gate.update(
                    phase="confirm",
                    tenant_id=hit.tenant_id,
                    name=row["full_name"],
                    apartment=row["apartment"],
                    phone=row["phone"],
                    email=row["email"],
                )
                note = ""
                if row["phone"] != gate["typed_phone"] or row["email"].lower() != gate["typed_email"].lower():
                    note = (
                        f"\nYou typed phone {gate['typed_phone']} and email {gate['typed_email']}. "
                        "Yes keeps the saved record. You can change it after you confirm."
                    )
                add_turn(history, message, profile_text(row, confirmed=False) + note)
            elif hit.status == "name_mismatch":
                session_id = gate["session_id"]
                gate = fresh_gate()
                gate["session_id"] = session_id
                add_turn(
                    history,
                    message,
                    f"Apartment {hit.apartment} belongs to {hit.full_name}. "
                    "I will not register someone else there. What is your full name?",
                )
            else:
                try:
                    tenant_id = insert_tenant(
                        gate["name"], gate["apartment"], gate["typed_phone"], gate["typed_email"]
                    )
                except ValueError as exc:
                    session_id = gate["session_id"]
                    gate = fresh_gate()
                    gate["session_id"] = session_id
                    add_turn(history, message, f"{exc} What is your full name?")
                    return history, gate, ticket_text, email_text, "", gr.update()
                row = tenant_profile(tenant_id)
                gate.update(
                    phase="confirm",
                    tenant_id=tenant_id,
                    name=row["full_name"],
                    apartment=row["apartment"],
                    phone=row["phone"],
                    email=row["email"],
                )
                add_turn(history, message, "The new tenant is saved.\n" + profile_text(row, confirmed=False))
            return history, gate, ticket_text, email_text, "", gr.update()

        if phase == "confirm":
            answer = message.lower()
            if answer in {"yes", "y", "yep"}:
                row = tenant_profile(int(gate["tenant_id"]))
                gate["phase"] = "ready"
                add_turn(history, message, profile_text(row, confirmed=True))
            elif answer in {"no", "n", "nope"}:
                session_id = gate["session_id"]
                gate = fresh_gate()
                gate["session_id"] = session_id
                add_turn(history, message, "Let's start again. What is your full name?")
            else:
                reply_text = REFUSAL if is_off_topic(message) else "Reply yes if this is you, or no if it is not."
                add_turn(history, message, reply_text)
            return history, gate, ticket_text, email_text, "", gr.update()

        phone_edit = PHONE_EDIT.fullmatch(message)
        email_edit = EMAIL_EDIT.fullmatch(message)
        if phone_edit or email_edit:
            if phone_edit:
                row = update_contact(int(gate["tenant_id"]), phone=phone_edit.group(1))
            else:
                typed = email_edit.group(1).strip()
                if EMAIL_RE.fullmatch(typed) is None:
                    add_turn(history, message, "That is not an email address. Nothing was changed.")
                    return history, gate, ticket_text, email_text, "", gr.update()
                row = update_contact(int(gate["tenant_id"]), email=typed)
            gate["phone"] = row["phone"]
            gate["email"] = row["email"]
            add_turn(history, message, "Saved.\n" + profile_text(row, confirmed=True))
            return history, gate, ticket_text, row["email"], "", gr.update()

        if is_off_topic(message) or not is_maintenance(message):
            add_turn(history, message, REFUSAL)
            return history, gate, ticket_text, email_text, "", gr.update()

        answer = ask(
            agent,
            gate["session_id"],
            f"Verified resident {gate['name']}, apartment {gate['apartment']}. {message}",
        )
        add_turn(history, message, answer)
        found = ticket_from_text(answer)
        if found is None:
            return history, gate, ticket_text, email_text, "", gr.update()
        row = load_ticket(found)
        if row is None:
            return history, gate, str(found), email_text, "", gr.update()
        on_file = row["email"] or gate.get("email") or ""
        history.append(
            {
                "role": "assistant",
                "content": (
                    f"Ticket {found} is ready. The address on file is {on_file}. "
                    "Stage the email when the note looks right."
                ),
            }
        )
        return history, gate, str(found), on_file, "", stage_button_on()

    def use_ticket(history, ticket_text, email_text):
        history = list(history or [])
        ticket_id = ticket_from_text(f"ticket {ticket_text}") if (ticket_text or "").strip() else None
        if ticket_id is None:
            history.append({"role": "assistant", "content": "Enter a ticket number first."})
            return history, ticket_text, email_text, idle_button()
        row = load_ticket(ticket_id)
        if row is None:
            history.append({"role": "assistant", "content": f"Ticket {ticket_id} is not in the database."})
            return history, ticket_text, email_text, idle_button()
        on_file = row["email"] or ""
        history.append(
            {
                "role": "assistant",
                "content": (
                    f"Ticket {ticket_id} belongs to {row['full_name']} in {row['apartment']}. "
                    f"The address on file is {on_file}."
                ),
            }
        )
        return history, str(ticket_id), on_file, stage_button_on()

    def on_mail(history, ticket_text, typed_email, outbox_id, mode):
        history = list(history or [])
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
            row["full_name"],
            row["apartment"],
            ticket_id,
            row["email"],
            typed_email,
            row["summary"],
            step,
            snapshot(history),
            "",
        )
        if not staged.ok or staged.outbox_id is None:
            history.append({"role": "assistant", "content": staged.message})
            return history, str(ticket_id), None, "stage", stage_button_on()
        with connect() as conn:
            saved = conn.execute(
                "SELECT to_email, subject, body FROM outbox WHERE id = ?",
                (staged.outbox_id,),
            ).fetchone()
        history.append(
            {"role": "assistant", "content": visible_email(saved["to_email"], saved["subject"], saved["body"])}
        )
        return history, str(ticket_id), int(staged.outbox_id), "send", gr.update(value="Send email", interactive=True)

    def tell_manager(text, gate, ticket_text):
        text = (text or "").strip()
        if not text or is_off_topic(text) or not is_maintenance(text):
            raise gr.Error(
                "Only a maintenance request can be sent to the property manager. Rewrite the request and try again."
            )
        gate = gate or {}
        if gate.get("phase") != "ready":
            raise gr.Error("Confirm your name, apartment, phone, and email before emailing the property manager.")
        ticket_id = ticket_from_text(f"ticket {ticket_text}") if (ticket_text or "").strip() else None
        ticket_line = f"Ticket: {ticket_id}\n" if ticket_id else ""
        body = (
            f"Maintenance request from {gate.get('name')}, apartment {gate.get('apartment')}.\n"
            f"Phone: {gate.get('phone')}\n"
            f"Resident email: {gate.get('email')}\n"
            f"{ticket_line}\n"
            f"{text}"
        )
        return send_manager("Harbor and Pine maintenance request", body)

    def reset_chat():
        return (
            [{"role": "assistant", "content": GREETING}],
            fresh_gate(),
            "",
            "",
            "",
            "",
            None,
            "stage",
            idle_button(),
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
        start_over = gr.Button("Start over")
        gate = gr.State(None)
        outbox_id = gr.State(None)
        mail_mode = gr.State("stage")
        chatbot = gr.Chatbot(
            value=[{"role": "assistant", "content": GREETING}],
            height=480,
            elem_id="harbor-chat",
        )
        with gr.Row():
            message = gr.Textbox(label="Message", placeholder="Please enter your request here", scale=5)
            send = gr.Button("Enter", scale=1)
        with gr.Row():
            ticket_box = gr.Textbox(label="Ticket number", scale=5)
            ticket_enter = gr.Button("Enter", scale=1)
        with gr.Row():
            email = gr.Textbox(label="Email for the ticket note", scale=5)
            email_enter = gr.Button("Enter", scale=1)
        mail_button = gr.Button("Stage email, do not send", interactive=False)
        with gr.Row():
            manager_box = gr.Textbox(
                label="Send email to property manager",
                placeholder="Please enter your request here",
                scale=5,
            )
            manager_enter = gr.Button("Enter", scale=1)
        manager_status = gr.Textbox(label="Property manager", interactive=False)
        outputs = [chatbot, gate, ticket_box, email, message, mail_button]
        send.click(reply, [message, chatbot, gate, ticket_box, email], outputs)
        message.submit(reply, [message, chatbot, gate, ticket_box, email], outputs)
        ticket_enter.click(use_ticket, [chatbot, ticket_box, email], [chatbot, ticket_box, email, mail_button])
        ticket_box.submit(use_ticket, [chatbot, ticket_box, email], [chatbot, ticket_box, email, mail_button])
        mail_inputs = [chatbot, ticket_box, email, outbox_id, mail_mode]
        mail_outputs = [chatbot, ticket_box, outbox_id, mail_mode, mail_button]
        email_enter.click(on_mail, mail_inputs, mail_outputs)
        email.submit(on_mail, mail_inputs, mail_outputs)
        mail_button.click(on_mail, mail_inputs, mail_outputs)
        manager_enter.click(tell_manager, [manager_box, gate, ticket_box], [manager_status])
        manager_box.submit(tell_manager, [manager_box, gate, ticket_box], [manager_status])
        start_over.click(
            reset_chat,
            None,
            [chatbot, gate, ticket_box, email, message, manager_box, outbox_id, mail_mode, mail_button],
        )
    return page


def main() -> None:
    key = os.getenv("OPENAI_API_KEY") or ""
    if not key.startswith("sk-"):
        raise SystemExit("OPENAI_API_KEY is missing from .env. Do not paste the key into chat.")
    build_page(build_manager()).launch(
        server_name="127.0.0.1",
        server_port=7860,
        inbrowser=True,
        css=CHAT_CSS,
    )


if __name__ == "__main__":
    main()