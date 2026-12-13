"""Write the Harbor & Pine vendor packet.

From the project root:
    uv run python src/nightdesk/make_vendors.py
"""

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[2]
PDF_PATH = ROOT / "data" / "vendors" / "harbor-pine-vendors.pdf"

LINES = [
    "HARBOR AND PINE VENDOR PACKET",
    "Everett, Washington. Practice document, not a live vendor list.",
    "",
    "OFFICE",
    "Name: Harbor and Pine Leasing",
    "Phone: (425) 555-0100",
    "Hours: 7:00 AM to 7:00 PM",
    "Address: 14 Pacific Ave, Everett, WA",
    "",
    "WATER",
    "Name: Soundview Plumbing",
    "Phone: (425) 555-0182",
    "Use for: leaks, no water, and a toilet that will not stop running.",
    "Wait until morning: a slow drip that is not spreading.",
    "",
    "ELECTRICAL",
    "Name: Northsound Electric",
    "Phone: (425) 555-0177",
    "Use for: no power, a burning smell, or a sparking outlet.",
    "Residents must not open the breaker panel.",
    "",
    "LOCKSMITH",
    "Name: Everett Key and Lock",
    "Phone: (425) 555-0190",
    "Dispatch only from 7:00 PM to 7:00 AM.",
    "From 7:00 AM to 7:00 PM the resident comes to the office.",
]


def main() -> None:
    PDF_PATH.parent.mkdir(parents=True, exist_ok=True)
    sheet = canvas.Canvas(str(PDF_PATH), pagesize=letter)
    y = 740
    for line in LINES:
        sheet.drawString(54, y, line)
        y -= 16
    sheet.save()
    print(f"wrote {PDF_PATH}")


if __name__ == "__main__":
    main()