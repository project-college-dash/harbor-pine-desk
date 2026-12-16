"""Hugging Face and Render entry. Local: uv run python app.py"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from nightdesk.chat import CHAT_CSS, PIN_JS, SSE_JS, build_page

demo = build_page()

if __name__ == "__main__":
    demo.launch(
        server_name="0.0.0.0",
        server_port=int(os.environ.get("PORT", "7860")),
        css=CHAT_CSS,
        head="<script>\n" + PIN_JS + "\n" + SSE_JS + "\n</script>",
        allowed_paths=[str(ROOT / "data")],
    )
