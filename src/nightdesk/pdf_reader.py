"""Read a vendor section back out of the packet.

From the project root:
    uv run python src/nightdesk/pdf_reader.py
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
PDF_PATH = ROOT / "data" / "vendors" / "harbor-pine-vendors.pdf"
SECTIONS = ("OFFICE", "WATER", "ELECTRICAL", "LOCKSMITH")


@dataclass
class Vendor:
    kind: str
    found: bool
    name: str | None = None
    phone: str | None = None
    detail: str = ""


def read_pdf(path: Path = PDF_PATH) -> str:
    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def section_text(kind: str, document: str | None = None) -> str:
    key = kind.strip().upper()
    if key not in SECTIONS:
        return ""
    text = read_pdf() if document is None else document
    current: str | None = None
    chunks: dict[str, list[str]] = {name: [] for name in SECTIONS}
    for raw in text.splitlines():
        heading = raw.strip().upper()
        if heading in SECTIONS:
            current = heading
            continue
        if current is not None:
            chunks[current].append(raw.strip())
    return "\n".join(line for line in chunks[key] if line)


def lookup_vendor(kind: str) -> Vendor:
    key = kind.strip().upper()
    body = section_text(key)
    if not body:
        return Vendor(kind=key, found=False, detail="That section is not in the vendor packet.")
    name = _field(body, "Name")
    phone = _field(body, "Phone")
    if not name or not phone:
        return Vendor(kind=key, found=False, detail=body)
    return Vendor(kind=key, found=True, name=name, phone=phone, detail=body)


def _field(body: str, label: str) -> str | None:
    match = re.search(rf"^{label}:\s*(.+)$", body, re.MULTILINE)
    return match.group(1).strip() if match else None


def main() -> None:
    document = read_pdf()
    print(f"read {PDF_PATH}")
    for kind in ("water", "electrical", "locksmith", "parking"):
        hit = lookup_vendor(kind)
        if hit.found:
            print(f"{kind} -> {hit.name} {hit.phone}")
        else:
            print(f"{kind} -> missing")
    if "Soundview Plumbing" not in document:
        raise SystemExit("PDF text did not contain Soundview Plumbing")


if __name__ == "__main__":
    main()