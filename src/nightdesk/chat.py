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
from nightdesk.emailer import stage_email
from nightdesk.guardrails import REFUSAL, is_off_topic
from nightdesk.pdf_reader import lookup_vendor

load_dotenv()

GREETING = "Harbor and Pine desk. I can only help with apartment maintenance. What is your full name?"
TICKET_RE = re.compile(r"ticket\D{0,12}(\d+)", re.I)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_EDIT = re.compile(r"^phone\s+(.+)$", re.I)
EMAIL_EDIT = re.compile(r"^email\s+(.+)$", re.I)
CHAT_CSS = """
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
  overflow-x: auto !important;
}
#harbor-chat .prose,
#harbor-chat .md,
#harbor-chat .message p {
  background: #d6ebff !important;
  border-radius: 12px !important;
  padding: 8px 12px !important;
  display: inline-block !important;
  width: auto !important;
  max-width: none !important;
  white-space: nowrap !important;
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
        if not text:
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
            if is_off_topic(message):
                add_turn(history, message, REFUSAL)
                return history, gate, ticket_text, email_text, "", gr.update()
            gate["name"] = message
            gate["phase"] = "apartment"
            add_turn(history, message, "What is your apartment number?")
            return history, gate, ticket_text, email_text, "", gr.update()

        if phase == "apartment":
            gate["apartment"] = message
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
                add_turn(history, message, profile_text(row, confirmed=False))
            elif hit.status == "name_mismatch":
                gate["phase"] = "name"
                add_turn(
                    history,
                    message,
                    f"Apartment {hit.apartment} belongs to {hit.full_name}. "
                    "I will not register someone else there. What is your full name?",
                )
            else:
                gate["phase"] = "register_phone"
                add_turn(
                    history,
                    message,
                    "I could not find that resident. What phone number should I store for the new tenant?",
                )
            return history, gate, ticket_text, email_text, "", gr.update()

        if phase == "register_phone":
            gate["phone"] = message
            gate["phase"] = "register_email"
            add_turn(history, message, "What email address should I store?")
            return history, gate, ticket_text, email_text, "", gr.update()

        if phase == "register_email":
            if EMAIL_RE.fullmatch(message) is None:
                add_turn(history, message, "That is not an email address. What email should I store?")
                return history, gate, ticket_text, email_text, "", gr.update()
            try:
                tenant_id = insert_tenant(gate["name"], gate["apartment"], gate["phone"], message)
            except ValueError as exc:
                gate["phase"] = "name"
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
                add_turn(history, message, "Reply yes if this is you, or no if it is not.")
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
                    "You can type a free-text note below. Then stage the email."
                ),
            }
        )
        return history, gate, str(found), on_file, "", gr.update(interactive=True)

    def use_ticket(history, ticket_text, email_text):
        history = list(history or [])
        ticket_id = ticket_from_text(f"ticket {ticket_text}") if (ticket_text or "").strip() else None
        if ticket_id is None:
            history.append({"role": "assistant", "content": "Enter a ticket number first."})
            return history, ticket_text, email_text, gr.update(interactive=False)
        row = load_ticket(ticket_id)
        if row is None:
            history.append({"role": "assistant", "content": f"Ticket {ticket_id} is not in the database."})
            return history, ticket_text, email_text, gr.update(interactive=False)
        on_file = row["email"] or ""
        history.append(
            {
                "role": "assistant",
                "content": (
                    f"Ticket {ticket_id} belongs to {row['full_name']} in {row['apartment']}. "
                    f"The address on file is {on_file}. Add a free-text note if you want, then stage it."
                ),
            }
        )
        return history, str(ticket_id), on_file, gr.update(interactive=True)

    def stage(history, ticket_text, typed_email, note):
        history = list(history or [])
        ticket_id = ticket_from_text(f"ticket {ticket_text}") if (ticket_text or "").strip() else None
        if ticket_id is None:
            blob = "\n".join(str(item.get("content", "")) for item in history if isinstance(item, dict))
            ticket_id = ticket_from_text(blob)
        if ticket_id is None:
            history.append({"role": "assistant", "content": "No ticket yet. Nothing was staged."})
            return history, ticket_text or "", gr.update(interactive=False)
        row = load_ticket(ticket_id)
        if row is None:
            history.append({"role": "assistant", "content": f"Ticket {ticket_id} is not in the database."})
            return history, str(ticket_id), gr.update(interactive=False)
        step = next_step_for(row["kind"], row["summary"], int(row["emergency"]))
        if not step:
            history.append({"role": "assistant", "content": "No next step in the packet. Nothing was staged."})
            return history, str(ticket_id), gr.update(interactive=True)
        staged = stage_email(
            row["full_name"],
            row["apartment"],
            ticket_id,
            row["email"],
            typed_email,
            row["summary"],
            step,
            snapshot(history),
            note or "",
        )
        text = staged.message
        if staged.ok and staged.outbox_id is not None:
            with connect() as conn:
                saved = conn.execute(
                    "SELECT subject, body FROM outbox WHERE id = ?",
                    (staged.outbox_id,),
                ).fetchone()
            text += f"\n\n{saved['subject']}\n\n{saved['body']}"
        history.append({"role": "assistant", "content": text})
        return history, str(ticket_id), gr.update(interactive=True)

    with gr.Blocks(title="Harbor and Pine", css=CHAT_CSS) as page:
        gr.Markdown("# **Harbor and Pine, Everett. Maintenance requests only**")
        gate = gr.State(None)
        chatbot = gr.Chatbot(value=[{"role": "assistant", "content": GREETING}], height=480, elem_id="harbor-chat")
        with gr.Row():
            message = gr.Textbox(label="Message", placeholder="Your full name", scale=5)
            send = gr.Button("Enter", scale=1)
        with gr.Row():
            ticket_box = gr.Textbox(label="Ticket number", scale=5)
            ticket_enter = gr.Button("Enter", scale=1)
        with gr.Row():
            email = gr.Textbox(label="Email for the ticket note", scale=5)
            email_enter = gr.Button("Enter", scale=1)
        note = gr.Textbox(label="Free text to include in the email", lines=2)
        stage_button = gr.Button("Stage email, do not send", interactive=False)
        outputs = [chatbot, gate, ticket_box, email, message, stage_button]
        send.click(reply, [message, chatbot, gate, ticket_box, email], outputs)
        message.submit(reply, [message, chatbot, gate, ticket_box, email], outputs)
        ticket_enter.click(use_ticket, [chatbot, ticket_box, email], [chatbot, ticket_box, email, stage_button])
        ticket_box.submit(use_ticket, [chatbot, ticket_box, email], [chatbot, ticket_box, email, stage_button])
        email_enter.click(stage, [chatbot, ticket_box, email, note], [chatbot, ticket_box, stage_button])
        email.submit(stage, [chatbot, ticket_box, email, note], [chatbot, ticket_box, stage_button])
        stage_button.click(stage, [chatbot, ticket_box, email, note], [chatbot, ticket_box, stage_button])
    return page


def main() -> None:
    key = os.getenv("OPENAI_API_KEY") or ""
    if not key.startswith("sk-"):
        raise SystemExit("OPENAI_API_KEY is missing from .env. Do not paste the key into chat.")
    build_page(build_manager()).launch(server_name="127.0.0.1", server_port=7860, inbrowser=True)


if __name__ == "__main__":
    main()