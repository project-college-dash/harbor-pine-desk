"""Hugging Face entry. Local check: uv run python app.py"""

from __future__ import annotations

import sys
from pathlib import Path
from nightdesk.chat import CHAT_CSS, build_page
from nightdesk.desk import build_manager

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from nightdesk.chat import build_page
from nightdesk.desk import build_manager

demo = build_page(build_manager())

if __name__ == "__main__":
    import os

    demo.launch(
        server_name="0.0.0.0",
        server_port=int(os.environ.get("PORT", "7860")),
        css=CHAT_CSS,
    )