---
title: Harbor and Pine Desk
emoji: "🌲"
colorFrom: green
colorTo: gray
sdk: gradio
sdk_version: 6.33.0
app_file: app.py
pinned: false
---

# Harbor and Pine

One chat window for maintenance, leases, and homes in any US city, including small towns.

The desk is a Python manager. It does not call a paid model. `search_homes` is required before a rent is named. `read_maintenance_guide` is required before a ticket. `checkout_lease` is required before a lease is called signed. A model is used only if you set `NIGHTDESK_CLERK=1`, and then only `gpt-5.4-nano` unless you change `OPENAI_MODEL`.

Kimi is not a free API. This project does not send chats to it.

## Run on your Mac

```bash
cd /Users/dashd/Documents/projects/nightdesk
uv sync
uv run python run.py evals
uv run python run.py chat