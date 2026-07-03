---
name: hermes-browser-agent
version: 2.0.0
description: "Browser automation agent powered by Hermes API — Playwright + LLM for autonomous web navigation, form filling, data extraction, session persistence, and screenshots."
tags: [browser, automation, playwright, web, agent, scraping, forms, session, screenshots]
---

# Hermes Browser Agent

Navegador autônomo controlado pelo Hermes via API OpenAI-compatível. Usa Playwright (sync) + Hermes API para navegar sites, clicar, preencher formulários, extrair dados, salvar sessões e capturar screenshots — tudo via linguagem natural.

## Visão Geral

O agente recebe um **task** em linguagem natural, e executa um loop:

1. Lê o estado da página atual (URL, título, texto)
2. Envia para o LLM (Hermes API na porta 8650)
3. Recebe uma **ação** em JSON (navigate, click, type, extract, screenshot, scroll, done)
4. Executa a ação no navegador via Playwright
5. Repete até `done` ou atingir `max_steps`
6. **Sempre** salva sessão (cookies) e fecha o browser no `finally`

## Pré-requisitos

### 1. Venv com Playwright

```bash
curl -LsSf https://astral.sh/uv/install.sh | bash
export PATH="$HOME/.local/bin:$PATH"

uv venv ~/.hermes/browser-agent-venv --python 3.12
source ~/.hermes/browser-agent-venv/bin/activate
uv pip install playwright requests
python3 -m playwright install chromium
```

### 2. Hermes API Server ativo

```bash
curl -s http://localhost:8650/v1/models -H "Authorization: Bearer hermes-henrique-api-key"
```

### 3. Script do agente

```
~/.hermes/skills/software-development/hermes-browser-agent/scripts/hermes_browser.py
```

## Uso

### CLI básico

```bash
source ~/.hermes/browser-agent-venv/bin/activate
cd ~/.hermes/skills/software-development/hermes-browser-agent
python3 scripts/hermes_browser.py "Go to example.com and tell me the page title"
```

### Com sessão persistente (cookies salvos entre execuções)

```bash
# Sessão 1: setar cookie
python3 scripts/hermes_browser.py "Go to https://httpbin.org/cookies/set?token=abc123" --session mylogin
# Sessão 2: cookie persiste automaticamente
python3 scripts/hermes_browser.py "Go to https://httpbin.org/cookies and list all cookies" --session mylogin
```

### Com screenshots

```bash
python3 scripts/hermes_browser.py "Go to example.com and take a screenshot" --screenshots
# Screenshots salvos em ~/.hermes/browser-screenshots/
```

### Sessão + screenshots

```bash
python3 scripts/hermes_browser.py "Log in to X and screenshot the dashboard" --session mylogin --screenshots
```

### Via terminal tool (pelo Hermes)

```bash
source ~/.hermes/browser-agent-venv/bin/activate && \
cd ~/.hermes/skills/software-development/hermes-browser-agent && \
python3 scripts/hermes_browser.py "Go to news.ycombinator.com and list the top 3 story titles"
```

### Via execute_code

```python
import subprocess
result = subprocess.check_output(
    "source ~/.hermes/browser-agent-venv/bin/activate && "
    "cd ~/.hermes/skills/software-development/hermes-browser-agent && "
    "python3 scripts/hermes_browser.py 'Go to example.com and tell me the page title'",
    shell=True, text=True, timeout=120
)
print(result)
```

## Ações Disponíveis

| Ação | JSON | Descrição |
|------|------|-----------|
| navigate | `{"action": "navigate", "url": "https://..."}` | Navega para uma URL |
| click | `{"action": "click", "selector": "css ou text"}` | Clica em um elemento (fallback: tenta `text=` se CSS falhar) |
| type | `{"action": "type", "selector": "css", "text": "..."}` | Digita texto em um input |
| press_key | `{"action": "press_key", "key": "Enter"}` | Tecla (whitelist: Enter, Tab, Escape, Backspace, arrows, Space) |
| extract | `{"action": "extract"}` | Captura o texto da página |
| screenshot | `{"action": "screenshot"}` | Salva screenshot PNG em `~/.hermes/browser-screenshots/` |
| scroll | `{"action": "scroll", "direction": "down", "amount": 500}` | Rola a página (amount sanitizado 0-5000, direction: up/down) |
| wait | `{"action": "wait", "ms": 1000}` | Espera N ms (sanitizado 100-10000) |
| done | `{"action": "done", "result": "resposta"}` | Finaliza a tarefa |

## Exemplos Práticos

### Exemplo 1: Extrair título

```bash
python3 scripts/hermes_browser.py "Go to example.com and tell me the page title"
# → The page title is "Example Domain"
```

### Exemplo 2: Preencher e submeter formulário

```bash
python3 scripts/hermes_browser.py "Go to httpbin.org/forms/post, fill custname with 'Test User', select Large pizza, check Bacon, and submit"
# → Form submitted: custname=Test User, size=large, topping=bacon
```

### Exemplo 3: Sessão persistente

```bash
python3 scripts/hermes_browser.py "Go to https://httpbin.org/cookies/set?token=abc" --session sessao1
python3 scripts/hermes_browser.py "Go to https://httpbin.org/cookies and tell me the token" --session sessao1
# → The cookie 'token' is 'abc'
```

### Exemplo 4: Screenshot

```bash
python3 scripts/hermes_browser.py "Go to example.com and take a screenshot" --screenshots
# → Screenshot saved: ~/.hermes/browser-screenshots/screenshot_1783099086_1.png
```

## Arquitetura

```
┌─────────────────────────────────────────────────────┐
│                Hermes Browser Agent v2              │
│                                                     │
│  ┌──────────┐    ┌──────────────────────────────┐  │
│  │  Task     │───▶│  LLM Client (subprocess curl) │  │
│  │  (texto)  │    │  Hermes API :8650             │  │
│  └──────────┘    └──────────┬───────────────────┘  │
│                             │                       │
│                    ┌────────▼──────────────────┐   │
│                    │  Action Parser (non-greedy)│   │
│                    │  + Input Sanitization      │   │
│                    └────────┬──────────────────┘   │
│                             │                       │
│                    ┌────────▼──────────────────┐   │
│                    │  Browser Controller         │   │
│                    │  (Playwright sync + context)│   │
│                    │  ┌──────────────────────┐  │   │
│                    │  │ Context (cookies)     │  │   │
│                    │  │ └── Page              │  │   │
│                    │  └──────────────────────┘  │   │
│                    └────────┬──────────────────┘   │
│                             │                       │
│                    ┌────────▼──────────────────┐   │
│                    │  Chromium headless         │   │
│                    └───────────────────────────┘   │
│                                                     │
│  ┌─────────────────┐  ┌─────────────────────────┐ │
│  │ Session Manager  │  │ Screenshot Manager      │ │
│  │ ~/.hermes/       │  │ ~/.hermes/              │ │
│  │ browser-sessions/│  │ browser-screenshots/    │ │
│  └─────────────────┘  └─────────────────────────┘ │
└─────────────────────────────────────────────────────┘
```

## Bug Catch (v2.0 — 12 bugs corrigidos)

### Bugs críticos

1. **EPIPE crash** — `requests.post()` e `aiohttp` bloqueiam o IPC pipe do Playwright node. Após navegação, segunda chamada LLM causa EPIPE. **Fix**: `subprocess.run(["curl", ...])`.

2. **Session não salvava** — `browser.new_page(storage_state=path)` não salva cookies. **Fix**: `context = browser.new_context(storage_state=path)` + `page = context.new_page()`. `storage_state()` no `context`.

3. **stop() nunca chamado** — `run()` retornava sem chamar `stop()`. **Fix**: `try/finally` com `self.browser.stop()`.

4. **JS injection em scroll** — f-string injetava dados do LLM no JS. **Fix**: `evaluate("(d) => window.scrollBy(0, d)", scroll_val)`.

### Bugs médios

5. **Regex gulodice** — `\{.*\}` engolia múltiplos JSONs. **Fix**: não-gulodice primeiro.
6. **amount não sanitizado** — string do JSON causava erro. **Fix**: `_sanitize_int()`.
7. **scroll direction não sanitizado** — aceitava qualquer valor. **Fix**: `_sanitize_scroll_direction()`.
8. **press_key sem allowlist** — LLM mandava qualquer tecla. **Fix**: whitelist.
9. **curl não encontrado** — crash sem mensagem. **Fix**: `FileNotFoundError` tratado.
10. **curl vazio** — `json.loads("")` crashava. **Fix**: verificação de stdout vazio.
11. **extract em página sem body** — `document.body.innerText` falhava. **Fix**: ternário `document.body ? ... : ''`.
12. **Mensagens cresciam infinitamente** — contexto explodia. **Fix**: `_trim_context()` com 30 mensagens.

## Armadilhas Comuns

| Problema | Causa | Solução |
|----------|-------|---------|
| **EPIPE crash** | **HTTP sync library bloqueia IPC pipe do Playwright** | **Usar `subprocess curl`. NUNCA usar `requests`/`aiohttp`.** |
| **Session não salva** | **`new_page()` em vez de `new_context()`** | **Usar `browser.new_context(storage_state=...)`** |
| **stop() não chamado** | **Return sem finally** | **Envolver loop em `try/finally`** |
| LLM timeout | API server não está rodando | Verificar porta 8650 |
| Browser não abre | Playwright não instalado | `python3 -m playwright install chromium` |
| Captcha/anti-bot | Google, Bing bloqueiam headless | Usar sites sem proteção |
| Selector não encontrado | LLM gera selector errado | Agente se auto-recupera com fallback `text=` |

## Limitações

1. **Anti-bot**: sites com captcha bloqueiam Chromium headless
2. **SPAs complexas**: podem não carregar com `domcontentloaded`
3. **max_steps**: tarefas longas precisam de mais passos
4. **Sem downloads**: arquivos baixados não são capturados
5. **Sem multi-tab**: apenas uma aba por vez

## Config Env Vars

```bash
HERMES_API_KEY=hermes-henrique-api-key     # API key
HERMES_API_URL=http://localhost:8650/v1    # API base URL
HERMES_BROWSER_MODEL=hermes-agent          # Model name
HERMES_BROWSER_SESSIONS=~/.hermes/browser-sessions
HERMES_BROWSER_SCREENSHOTS=~/.hermes/browser-screenshots
```

## Referências

- **[Playwright + Hermes Pitfalls](references/playwright-hermes-pitfalls.md)** — EPIPE debugging, session persistence, context vs page
- [Playwright Python docs](https://playwright.dev/python/)
- [Hermes API server](https://hermes-agent.nousresearch.com/docs)
- [browser-use](https://github.com/browser-use/browser-use) — lib alternativa (não usada: bugs CDP)