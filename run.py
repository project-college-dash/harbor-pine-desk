"""Start a nightdesk module with src on the path.

Examples:
    uv run python run.py evals
    uv run python run.py desk
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import runpy

if len(sys.argv) < 2:
    raise SystemExit("Usage: uv run python run.py evals")

name = sys.argv[1]
module_name = name if name.startswith("nightdesk.") else f"nightdesk.{name}"
sys.argv = [module_name, *sys.argv[2:]]
runpy.run_module(module_name, run_name="__main__")