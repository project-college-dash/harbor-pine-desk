"""Maintenance packet. The text file is what the desk reads. The PDF is the same words."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT_PATH = ROOT / "data" / "guides" / "maintenance.txt"
PDF_PATH = ROOT / "data" / "guides" / "maintenance.pdf"


DEFAULT_GUIDE = """WATER
Name: Soundview Plumbing
Phone: (425) 555-0182
If water is leaking, shut off the fixture if you can do that without tools. Do not open a wall. Tell the desk where the water is coming from.

ELECTRICAL
Name: Northsound Electric
Phone: (425) 555-0177
Stop using a warm or sparking outlet. Do not open the breaker panel. If you see smoke, leave and call 911.

GAS
Name: Cascade Gas Service
Phone: (425) 555-0164
If you smell gas, leave the building and call 911. Do not use switches, phones, or elevators inside the unit.

LOCK
Name: Everett Key and Lock
Phone: (425) 555-0190
After 7 PM and before 7 AM Pacific, the locksmith is used. Below 45 F, wait in the lobby. Daytime lockouts go to the leasing office.

APPLIANCES
Name: Harbor Appliance Care
Phone: (425) 555-0155
Unplug the appliance if you can reach the plug safely. Do not take the machine apart.
"""


def ensure_guide() -> None:
    TEXT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not TEXT_PATH.exists() or not TEXT_PATH.read_text(encoding="utf-8").strip():
        TEXT_PATH.write_text(DEFAULT_GUIDE, encoding="utf-8")
    if not PDF_PATH.exists():
        PDF_PATH.write_bytes(_pdf_bytes(TEXT_PATH.read_text(encoding="utf-8")))


def guide_text() -> str:
    ensure_guide()
    return TEXT_PATH.read_text(encoding="utf-8")


def guide_section(kind: str) -> str:
    key = kind.strip().upper()
    aliases = {
        "WATER": "WATER",
        "ELECTRICAL": "ELECTRICAL",
        "GAS": "GAS",
        "LOCK": "LOCK",
        "LOCKOUT": "LOCK",
        "APPLIANCES": "APPLIANCES",
    }
    want = aliases.get(key, key)
    chunks: dict[str, list[str]] = {}
    current: str | None = None
    for raw in guide_text().splitlines():
        heading = raw.strip().upper()
        if heading in {"WATER", "ELECTRICAL", "GAS", "LOCK", "APPLIANCES"}:
            current = heading
            chunks[current] = []
            continue
        if current:
            chunks[current].append(raw.strip())
    lines = [line for line in chunks.get(want, []) if line]
    return " ".join(lines)


def _pdf_bytes(text: str) -> bytes:
    lines = []
    for raw in text.splitlines():
        safe = raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")[:90]
        lines.append(safe)
    body = ["BT /F1 11 Tf 48 760 Td 14 TL"]
    for line in lines[:55]:
        body.append(f"({line}) Tj T*")
    body.append("ET")
    stream = "\n".join(body).encode("latin-1", "replace")
    objects = []
    objects.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    objects.append(b"2 0 obj << /Type /Pages /Count 1 /Kids [3 0 R] >> endobj\n")
    objects.append(
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
    )
    objects.append(b"4 0 obj << /Length " + str(len(stream)).encode() + b" >> stream\n" + stream + b"\nendstream endobj\n")
    objects.append(b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n")
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(out)