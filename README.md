# Hermes Browser Agent

Autonomous browser agent powered by Hermes API — Playwright + LLM for AI-driven web navigation, form filling, and data extraction.

## What it does

A browser automation agent that uses Hermes (OpenAI-compatible API) as its brain. Give it a task in natural language, and it navigates, clicks, types, fills forms, and extracts data — all autonomously.

```
$ python3 scripts/hermes_browser.py "Go to example.com and tell me the page title"

Launching browser...
Browser ready.
Step 1: asking LLM...
  LLM said: {"action": "navigate", "url": "https://example.com"}
  Action: navigate {'url': 'https://example.com'}
  Result: ok
Step 2: asking LLM...
  LLM said: {"action": "done", "result": "The page title is \"Example Domain\""}
  Action: done
=== DONE ===
The page title is "Example Domain"
```

## Features

- **Natural language tasks** — describe what you want, the agent figures out the steps
- **Session persistence** — save and restore cookies across runs (`--session name`)
- **Screenshots** — capture page screenshots (`--screenshots`)
- **Context trimming** — prevents token explosion on long tasks
- **Input sanitization** — all parameters validated before execution
- **Error recovery** — self-healing when selectors fail (tries alternative approaches)
- **Graceful error handling** — every layer (API, JSON parse, browser) handles failures

## Quick Start

### Prerequisites

- Python 3.12+
- Hermes API server running on port 8650 (or configure `HERMES_API_URL`)
- `curl` in PATH

### Install

```bash
# Install uv (if not installed)
curl -LsSf https://astral.sh/uv/install.sh | bash
export PATH="$HOME/.local/bin:$PATH"

# Create venv and install dependencies
uv venv ~/.hermes/browser-agent-venv --python 3.12
source ~/.hermes/browser-agent-venv/bin/activate
uv pip install playwright requests
python3 -m playwright install chromium
```

### Usage

```bash
source ~/.hermes/browser-agent-venv/bin/activate

# Basic task
python3 scripts/hermes_browser.py "Go to example.com and tell me the page title"

# With session persistence (cookies saved between runs)
python3 scripts/hermes_browser.py "Log in to mysite.com" --session mylogin

# With screenshots
python3 scripts/hermes_browser.py "Check the layout of news.ycombinator.com" --screenshots
```

### As a Python library

```python
from scripts.hermes_browser import run_agent

# Basic
result = run_agent("Go to example.com and tell me the page title")

# With session
result = run_agent("Log in to foo.com", session="mylogin")

# With screenshots
result = run_agent("Check bar.com layout", screenshots=True)
```

## Available Actions

The LLM can choose between these actions:

| Action | JSON | Description |
|--------|------|-------------|
| `navigate` | `{"action": "navigate", "url": "https://..."}` | Go to a URL |
| `click` | `{"action": "click", "selector": "css or text"}` | Click an element |
| `type` | `{"action": "type", "selector": "css", "text": "..."}` | Type into an input |
| `press_key` | `{"action": "press_key", "key": "Enter"}` | Press a keyboard key |
| `extract` | `{"action": "extract"}` | Get page text content |
| `screenshot` | `{"action": "screenshot"}` | Capture page screenshot |
| `scroll` | `{"action": "scroll", "direction": "down", "amount": 500}` | Scroll the page |
| `wait` | `{"action": "wait", "ms": 1000}` | Wait N milliseconds |
| `done` | `{"action": "done", "result": "answer"}` | Task complete |

## Examples

### Extract data from a form

```bash
python3 scripts/hermes_browser.py "Go to httpbin.org/forms/post and list all form fields"
```

### Fill and submit a form

```bash
python3 scripts/hermes_browser.py "Go to httpbin.org/forms/post, fill custname with 'Test User', select Large pizza, check Bacon, and submit"
```

### Screenshot a page

```bash
python3 scripts/hermes_browser.py "Go to news.ycombinator.com and take a screenshot" --screenshots
```

### Persistent session (login)

```bash
# First run: log in
python3 scripts/hermes_browser.py "Log in to httpbin.org with user admin and pass secret" --session mysite

# Second run: cookie is still there
python3 scripts/hermes_browser.py "Go to httpbin.org/cookies and check if I'm logged in" --session mysite
```

## Architecture

```
┌──────────────────────────────────────────────────┐
│              Hermes Browser Agent                 │
│                                                   │
│  ┌──────────┐    ┌───────────────────────────┐   │
│  │  Task     │───▶│  LLM Client (curl)        │   │
│  │  (text)   │    │  Hermes API :8650          │   │
│  └──────────┘    └──────────┬────────────────┘   │
│                             │                     │
│                    ┌────────▼──────────┐          │
│                    │  Action Parser    │          │
│                    │  (JSON → Action)  │          │
│                    └────────┬──────────┘          │
│                             │                     │
│                    ┌────────▼──────────┐          │
│                    │ Browser Controller│          │
│                    │ (Playwright sync) │          │
│                    └────────┬──────────┘          │
│                             │                     │
│                    ┌────────▼──────────┐          │
│                    │  Chromium headless│          │
│                    └───────────────────┘          │
└──────────────────────────────────────────────────┘
```

## Configuration

Environment variables (optional):

| Variable | Default | Description |
|----------|---------|-------------|
| `HERMES_API_KEY` | `hermes-henrique-api-key` | API key for Hermes |
| `HERMES_API_URL` | `http://localhost:8650/v1` | Hermes API base URL |
| `HERMES_BROWSER_MODEL` | `hermes-agent` | Model name |
| `HERMES_BROWSER_SESSIONS` | `~/.hermes/browser-sessions` | Session storage directory |
| `HERMES_BROWSER_SCREENSHOTS` | `~/.hermes/browser-screenshots` | Screenshot storage directory |

## Limitations

- **No vision** — reads text only (innerText), doesn't see images
- **No persistent sessions by default** — must use `--session` flag
- **Anti-bot detection** — Google, Bing, DuckDuckGo block headless Chromium
- **No JavaScript-heavy SPAs** — may not fully render complex single-page apps
- **Max 15 steps by default** — increase with `max_steps` parameter

## Troubleshooting

### API not responding

```bash
curl -s http://localhost:8650/v1/models -H "Authorization: Bearer hermes-henrique-api-key"
```

### Playwright can't find Chromium

```bash
source ~/.hermes/browser-agent-venv/bin/activate
python3 -m playwright install chromium
```

### EPIPE error

This was a known issue with `aiohttp` + Playwright. The script uses `subprocess curl` instead — this is already fixed.

## License

MIT
