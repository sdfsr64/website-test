# loadtest-agent

Conversational load-testing agent built with the **Mistral Agent SDK**. You talk to it in
plain language, it controls a fixed set of tools, and it answers with real numbers from
real runs.

**Only test websites you own or are authorized to test.** The agent's instructions enforce
this and it has no code-execution capability.

## Features

- **Target URLs**: 1–5 URLs, each validated to start with `https://`
- **Browser Count**: 1–10 simultaneous workers ("Chrome windows")
- **Run Mode**: `run_once` (one batch then stop) or `loop_mode` (runs until stopped)
- **Geo Proxy** (the proxy page): paste a proxy as `host:port:username:password` with a
  country label, so the same site can be tested from different countries and results are
  reported **per country**
- **Config UI**: two pages matching the screenshots — Main Config (Target URLs, Browser
  Count, Run Mode, Apply Changes / Reload, Start/Stop, live status table) and Geo Proxy
  (Current Proxy Status, Paste Your Proxy, Live Preview, Apply Changes / Reload / Remove)
- **Fixed tools only** — no arbitrary code execution
- **Memory**: the agent keeps the session, so follow-ups work without re-explaining

## Files

| File | Purpose |
|---|---|
| `main.py` | The agent + its 6 fixed tools |
| `runner.py` | Load-test engine (async workers, per-URL + per-country stats) |
| `server.py` + `webui/index.html` | Local config UI on `http://127.0.0.1:8077` |
| `config.json` | Saved config (created on first save; contains proxy passwords — gitignored) |
| `tests_smoke.py` | End-to-end smoke test against a loopback HTTPS target |

## Setup

```bash
# 1. Install the Mistral CLI (latest) if you don't have it
curl -fsSL https://mistral.ai/cli/install.sh | bash

# 2. Install dependencies
uv sync

# 3. Put your Mistral API key in .env
echo 'MISTRAL_API_KEY=your-key' > .env
```

## Run locally

```bash
# One message through the agent
uv run --env-file .env python main.py

# Interactive chat in your terminal (tool calls stream as they run)
uv run --env-file .env mistral agents chat
```

## Config UI

```bash
uv run python server.py
# open http://127.0.0.1:8077  (listens on 127.0.0.1 only)
```

The UI reads/writes the same `config.json` the agent uses, so changes made in the UI are
visible to the agent and vice versa.

## Deploy to Mistral Cloud (managed deployment)

```bash
mistral agents deploy
```

This runs the same `main.py` on Mistral as a managed deployment. Each turn is traced in
Mistral Studio (one span per model call and tool call).

> Note: `start_run` launches the load in the deployment process; a `loop_mode` run keeps
> going while the deployment is live — say "stop" (or use Stop Run in the UI) to end it.

## Interacting through Vibe

Once deployed, ask Vibe (this coding agent) things like:

- "Call my loadtest-agent deployment and show the current config"
- "Start a run against my deployment and report the status"

Or talk to the agent directly in `mistral agents chat` on your machine:

```
> validate https://mysite.com and https://mysite.eu, save 5 browsers in loop mode
> start the run
> how is mysite.com performing compared to mysite.eu?
> which country has the highest average response time?
> stop the run
```

## The 6 fixed tools

| Tool | Does |
|---|---|
| `validate_urls` | Checks 1–5 URLs, each must start with `https://` |
| `save_config` | Saves URLs, browser count (1–10), run mode, optional proxies |
| `load_config` | Returns the saved config |
| `start_run` | Starts the load test (fails if one is running) |
| `stop_run` | Stops the running test (cancels in-flight requests) |
| `get_status` | Requests sent, success/errors, min/avg/max ms, status codes — per URL and per country |
