#!/usr/bin/env python3
"""
Hermes Browser Agent — Autonomous browser agent powered by Hermes API.

Uses Playwright (sync) + Hermes API (OpenAI-compatible) for AI-driven web
navigation, form filling, data extraction, and screenshot capture.

Features:
  - Session/cookie persistence across runs
  - Screenshot capture for visual inspection
  - Context window management (trims old messages)
  - Input sanitization on all JS evaluate calls
  - Graceful error handling at every layer

Usage:
    from hermes_browser import run_agent
    result = run_agent("Go to example.com and tell me the page title")

    # With session persistence:
    result = run_agent("Log in to foo.com", session="mylogin")

    # With screenshots:
    result = run_agent("Check the layout of bar.com", screenshots=True)
"""

import json
import os
import re
import subprocess
import sys
import base64
import time
from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path

from playwright.sync_api import sync_playwright, Page, Browser, Playwright


# ─── Config ────────────────────────────────────────────────────────────────

DEFAULT_API_KEY = os.environ.get(
    "HERMES_API_KEY",
    "hermes-henrique-api-key",
)
DEFAULT_BASE_URL = os.environ.get(
    "HERMES_API_URL",
    "http://localhost:8650/v1",
)
DEFAULT_MODEL = os.environ.get("HERMES_BROWSER_MODEL", "hermes-agent")
SESSION_DIR = Path(os.environ.get("HERMES_BROWSER_SESSIONS", "~/.hermes/browser-sessions")).expanduser()
SCREENSHOT_DIR = Path(os.environ.get("HERMES_BROWSER_SCREENSHOTS", "~/.hermes/browser-screenshots")).expanduser()
MAX_CONTEXT_MESSAGES = 30  # trim conversation history beyond this


@dataclass
class BrowserAction:
    type: str
    params: dict = field(default_factory=dict)


# ─── LLM Client (curl subprocess to avoid blocking Playwright) ─────────────

class LLMClient:
    """Minimal OpenAI-compatible client for Hermes API via subprocess curl."""

    def __init__(self, api_key=DEFAULT_API_KEY,
                 base_url=DEFAULT_BASE_URL,
                 model=DEFAULT_MODEL):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model

    def chat(self, messages, temperature=0.3, max_tokens=2000):
        """Call Hermes API via subprocess curl.

        Uses curl (not requests/aiohttp) to avoid interfering with
        Playwright's internal Node.js process (EPIPE errors).
        """
        payload = json.dumps({
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        })
        try:
            result = subprocess.run(
                ["curl", "-s", "-m", "60",
                 "-X", "POST", f"{self.base_url}/chat/completions",
                 "-H", f"Authorization: Bearer {self.api_key}",
                 "-H", "Content-Type: application/json",
                 "-d", payload],
                capture_output=True, text=True, timeout=70,
            )
        except FileNotFoundError:
            raise RuntimeError("curl not found — install curl to use the browser agent")
        except subprocess.TimeoutExpired:
            raise RuntimeError("LLM API call timed out after 70s")

        stdout = result.stdout.strip()
        if not stdout:
            stderr = result.stderr.strip()
            raise RuntimeError(f"LLM API returned empty response. curl stderr: {stderr}")

        try:
            data = json.loads(stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"LLM API returned invalid JSON: {e}. Response: {stdout[:200]}")

        if "error" in data:
            raise RuntimeError(f"LLM API error: {data['error']}")

        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError):
            raise RuntimeError(f"LLM API unexpected response structure: {stdout[:200]}")


# ─── Action Parser ─────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a browser automation agent. You control a web browser via Playwright.

You can take these actions:
- navigate: Go to a URL → {"action": "navigate", "url": "https://..."}
- click: Click on an element → {"action": "click", "selector": "css selector or text"}
- type: Type text into an input → {"action": "type", "selector": "css selector", "text": "text to type"}
- press_key: Press a keyboard key → {"action": "press_key", "key": "Enter"}
- extract: Get text from the page → {"action": "extract"}
- screenshot: Take a screenshot → {"action": "screenshot"}
- scroll: Scroll the page → {"action": "scroll", "direction": "down", "amount": 500}
- wait: Wait for a moment → {"action": "wait", "ms": 1000}
- done: Task complete → {"action": "done", "result": "final answer"}

Respond with ONLY a JSON action object. No explanation, no markdown, just the JSON.
Current page URL and content will be provided to you.
"""

# Valid action types for validation
VALID_ACTIONS = {"navigate", "click", "type", "press_key", "extract",
                 "screenshot", "scroll", "wait", "done"}


def parse_action(llm_response):
    """Extract a JSON action from the LLM response.

    Uses a non-greedy match to avoid swallowing multiple JSON objects.
    Falls back to extract on any parse failure.
    """
    # Try to find a JSON object — non-greedy to avoid swallowing multiple
    json_match = re.search(r'\{[^{}]*\}', llm_response, re.DOTALL)
    if not json_match:
        # Try greedy as fallback (for nested-ish structures)
        json_match = re.search(r'\{.*?\}', llm_response, re.DOTALL)
    if not json_match:
        return BrowserAction(type="extract", params={})

    try:
        data = json.loads(json_match.group())
        action_type = data.get("action", "extract").lower()
        if action_type not in VALID_ACTIONS:
            return BrowserAction(type="extract", params={})
        params = {k: v for k, v in data.items() if k != "action"}
        return BrowserAction(type=action_type, params=params)
    except (json.JSONDecodeError, KeyError):
        return BrowserAction(type="extract", params={})


def _sanitize_int(value, default=500, minimum=0, maximum=10000):
    """Sanitize an integer parameter from LLM output."""
    try:
        v = int(value)
        return max(minimum, min(maximum, v))
    except (ValueError, TypeError):
        return default


def _sanitize_scroll_direction(direction):
    """Only allow 'up' or 'down'."""
    return "down" if direction not in ("up", "down") else direction


# ─── Browser Controller (sync Playwright) ──────────────────────────────────

class BrowserController:
    """Controls a Playwright browser and executes actions."""

    def __init__(self, session_name=None):
        self.pw = None
        self.browser = None
        self.context = None
        self.page = None
        self.session_name = session_name
        self.session_path = None
        self.screenshot_count = 0

        if session_name:
            SESSION_DIR.mkdir(parents=True, exist_ok=True)
            # Sanitize session name to prevent path traversal
            safe_name = re.sub(r'[^a-zA-Z0-9_\-]', '_', session_name)
            self.session_path = SESSION_DIR / f"{safe_name}.json"

    def start(self):
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
        )

        # Load saved session — must use new_context with storage_state (not new_page)
        storage_state = None
        if self.session_path and self.session_path.exists():
            storage_state = str(self.session_path)

        if storage_state:
            self.context = self.browser.new_context(storage_state=storage_state)
        else:
            self.context = self.browser.new_context()

        self.page = self.context.new_page()
        return self

    def stop(self):
        """Close browser and save session state."""
        save_error = None
        try:
            if self.session_name and self.page and self.context:
                # Save cookies and localStorage via context (not page)
                state = self.context.storage_state()
                if self.session_path:
                    self.session_path.write_text(json.dumps(state))
        except Exception as e:
            save_error = str(e)

        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        try:
            if self.pw:
                self.pw.stop()
        except Exception:
            pass

        return save_error

    def execute(self, action):
        """Execute a browser action and return observation dict."""
        try:
            if action.type == "navigate":
                url = action.params.get("url", "")
                if not url:
                    return {"status": "error", "message": "navigate: missing 'url' parameter"}
                self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
                self.page.wait_for_timeout(1000)
                return {"status": "ok", "title": self.page.title(),
                        "url": self.page.url}

            elif action.type == "click":
                selector = action.params.get("selector", "")
                if not selector:
                    return {"status": "error", "message": "click: missing 'selector' parameter"}
                try:
                    self.page.click(selector, timeout=5000)
                except Exception:
                    try:
                        self.page.click(f"text={selector}", timeout=5000)
                    except Exception as e:
                        return {"status": "error", "message": f"click: element not found: {selector} ({e})"}
                self.page.wait_for_timeout(500)
                return {"status": "ok", "title": self.page.title()}

            elif action.type == "type":
                selector = action.params.get("selector", "")
                text = action.params.get("text", "")
                if not selector:
                    return {"status": "error", "message": "type: missing 'selector' parameter"}
                try:
                    self.page.fill(selector, text, timeout=5000)
                except Exception:
                    try:
                        self.page.locator(f"text={selector}").fill(text, timeout=5000)
                    except Exception as e:
                        return {"status": "error", "message": f"type: element not found: {selector} ({e})"}
                return {"status": "ok"}

            elif action.type == "press_key":
                key = action.params.get("key", "Enter")
                # Sanitize key name — only allow known keys
                safe_keys = {"Enter", "Tab", "Escape", "Backspace",
                             "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight",
                             " ", "Space"}
                if key not in safe_keys:
                    key = "Enter"
                self.page.keyboard.press(key)
                self.page.wait_for_timeout(500)
                return {"status": "ok"}

            elif action.type == "extract":
                try:
                    body = self.page.evaluate("() => document.body ? document.body.innerText : ''")
                except Exception:
                    body = "(could not extract page content)"
                return {
                    "status": "ok",
                    "title": self.page.title(),
                    "url": self.page.url,
                    "content": (body or "")[:3000],
                }

            elif action.type == "screenshot":
                SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
                self.screenshot_count += 1
                ts = int(time.time())
                filepath = SCREENSHOT_DIR / f"screenshot_{ts}_{self.screenshot_count}.png"
                self.page.screenshot(path=str(filepath), full_page=False)
                return {
                    "status": "ok",
                    "screenshot": str(filepath),
                    "title": self.page.title(),
                    "url": self.page.url,
                }

            elif action.type == "scroll":
                direction = _sanitize_scroll_direction(action.params.get("direction", "down"))
                amount = _sanitize_int(action.params.get("amount", 500), default=500, minimum=0, maximum=5000)
                scroll_val = -amount if direction == "up" else amount
                # Use a safe JS call — no f-string injection of user data
                self.page.evaluate("(d) => window.scrollBy(0, d)", scroll_val)
                self.page.wait_for_timeout(300)
                return {"status": "ok"}

            elif action.type == "wait":
                ms = _sanitize_int(action.params.get("ms", 1000), default=1000, minimum=100, maximum=10000)
                self.page.wait_for_timeout(ms)
                return {"status": "ok"}

            elif action.type == "done":
                return {"status": "done", "result": action.params.get("result", "Task completed")}

            else:
                return {"status": "error", "message": f"Unknown action: {action.type}"}

        except Exception as e:
            return {"status": "error", "message": str(e)}

    def get_page_state(self):
        """Get current page state as text for the LLM."""
        try:
            title = self.page.title()
            url = self.page.url
            try:
                body = self.page.evaluate(
                    "() => document.body ? document.body.innerText.substring(0, 3000) : ''"
                )
            except Exception:
                body = "(page content unavailable)"
            return f"URL: {url}\nTitle: {title}\n\nPage content:\n{body[:2000]}"
        except Exception as e:
            return f"Could not get page state: {e}"


# ─── Agent ─────────────────────────────────────────────────────────────────

class HermesBrowser:
    """Browser agent powered by Hermes API."""

    def __init__(self, api_key=DEFAULT_API_KEY,
                 base_url=DEFAULT_BASE_URL,
                 model=DEFAULT_MODEL,
                 max_steps=15,
                 verbose=True,
                 session=None,
                 screenshots=False):
        self.llm = LLMClient(api_key=api_key, base_url=base_url, model=model)
        self.browser = BrowserController(session_name=session)
        self.max_steps = max_steps
        self.verbose = verbose
        self.session = session
        self.screenshots = screenshots
        self.messages = []

    def _log(self, msg):
        if self.verbose:
            print(msg, flush=True)

    def _trim_context(self):
        """Trim conversation history to prevent context explosion."""
        # Keep system prompt + task + last N messages
        if len(self.messages) > MAX_CONTEXT_MESSAGES:
            # Always keep the first 2 (system + task)
            head = self.messages[:2]
            tail = self.messages[-MAX_CONTEXT_MESSAGES + 2:]
            self.messages = head + tail
            if self.verbose:
                print(f"  [context trimmed: {len(head) + len(tail)} messages]", flush=True)

    def run(self, task):
        """Execute a browser task. Returns the final result string."""
        self._log("Launching browser...")
        try:
            self.browser.start()
        except Exception as e:
            return f"Failed to launch browser: {e}"
        self._log("Browser ready.")

        if self.session:
            self._log(f"Session: {self.session}")
        if self.screenshots:
            self._log(f"Screenshots: {SCREENSHOT_DIR}")

        self.messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Task: {task}"},
        ]

        try:
            for step in range(self.max_steps):
                page_state = self.browser.get_page_state()

                step_msg = {
                    "role": "user",
                    "content": f"Step {step + 1}. Page state:\n{page_state}\n\nWhat action do you take next? Reply with ONLY a JSON object.",
                }
                self.messages.append(step_msg)

                self._log(f"Step {step + 1}: asking LLM...")
                try:
                    response = self.llm.chat(self.messages, temperature=0.3, max_tokens=500)
                except Exception as e:
                    self._log(f"  LLM error: {e}")
                    return f"LLM communication failed: {e}"

                self._log(f"  LLM said: {response[:150]}")
                self.messages.append({"role": "assistant", "content": response})

                action = parse_action(response)
                self._log(f"  Action: {action.type} {action.params}")

                observation = self.browser.execute(action)
                self._log(f"  Result: {observation.get('status')}")

                if action.type == "done":
                    result = observation.get("result", "Task completed")
                    self._log(f"\n=== DONE ===\n{result}")
                    return result

                if observation.get("status") == "error":
                    self.messages.append({
                        "role": "user",
                        "content": f"Action failed: {observation.get('message')}. Try a different approach.",
                    })
                    self._log(f"  Error: {observation.get('message')}")

                if action.type == "screenshot":
                    shot_path = observation.get("screenshot", "")
                    if shot_path:
                        self._log(f"  Screenshot saved: {shot_path}")

                # Trim context to prevent token explosion
                self._trim_context()

            self._log("Max steps reached.")
            return "Max steps reached without completing task."

        finally:
            # Always save session and close browser
            self.browser.stop()


# ─── Public API ────────────────────────────────────────────────────────────

def run_agent(task, api_key=DEFAULT_API_KEY,
              base_url=DEFAULT_BASE_URL,
              model=DEFAULT_MODEL,
              max_steps=15, verbose=True,
              session=None, screenshots=False):
    """Synchronous entry point for the Hermes Browser Agent.

    Args:
        task: Natural language task description
        api_key: Hermes API key (default: from env or hardcoded)
        base_url: Hermes API base URL (default: http://localhost:8650/v1)
        model: Model name (default: hermes-agent)
        max_steps: Maximum agent steps before giving up (default: 15)
        verbose: Print step-by-step progress (default: True)
        session: Session name for cookie persistence (default: None)
        screenshots: Enable screenshot capture action (default: False)

    Returns:
        Final result string from the agent
    """
    agent = HermesBrowser(api_key=api_key, base_url=base_url,
                          model=model, max_steps=max_steps, verbose=verbose,
                          session=session, screenshots=screenshots)
    return agent.run(task)


if __name__ == "__main__":
    task = sys.argv[1] if len(sys.argv) > 1 else "Go to example.com and tell me the page title"
    session_name = None
    shot_mode = False
    if "--session" in sys.argv:
        idx = sys.argv.index("--session")
        session_name = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else None
    if "--screenshots" in sys.argv:
        shot_mode = True
    print(f"Running: {task}\n")
    result = run_agent(task, session=session_name, screenshots=shot_mode)
    print(f"\n=== RESULT ===\n{result}")