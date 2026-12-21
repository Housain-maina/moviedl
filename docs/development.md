# Development

- [Setup](#setup)
- [Code layout](#code-layout)
- [Tests](#tests)
- [Packaging](#packaging)
- [Extending MovieDL](#extending-moviedl)
- [LLM layer](#llm-layer)
- [Design decisions](#design-decisions)

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[build]"          # add ",qt" on Linux for the native window
moviedl install-browser
moviedl doctor
```

Run the app against a throwaway data folder so you don't touch your real recipes:

```bash
MOVIEDL_HOME=/tmp/moviedl-dev moviedl serve
```

## Code layout

```
moviedl/
  __main__.py     CLI and desktop launcher (pywebview → falls back to the web browser)
  server.py       FastAPI app: REST API, WebSocket events, static GUI
  jobs.py         JobManager - the orchestration described in how-it-works.md
  request.py      parse "Title S01E02-05" → Request; episode/season label parsing
  recipes.py      Recipe model, RecipeStore, validation, replay stages
  agent.py        LearningAgent: prompt, tool specs, loop, verify-before-save
  browser.py      BrowserSession (Playwright): snapshot, actions, download/media detection
  downloader.py   resumable HTTP, yt-dlp, browser fallback
  llm.py          provider-agnostic Conversation + Anthropic / OpenAI-compatible adapters
  config.py       Settings, provider presets, data paths
  static/         index.html, app.js, style.css (no build step, no framework)
scripts/
  build.py        PyInstaller build for the current OS
  entry.py        PyInstaller entry point
tests/            see below
.github/workflows/build.yml   CI builds for Windows, macOS, Linux
```

Read [How it works](how-it-works.md) first; it explains how these modules fit together.

## Tests

The tests are plain scripts. Run them from the repo root. They talk to the real site (thenkiri.com),
but **stub out the final file transfer**, so they stop as soon as the real download link is found
and never download a film.

| Test | Needs | What it covers |
|---|---|---|
| `python tests/test_e2e_mock_llm.py native` / `json` | network | The full learn → verify → save → replay loop, driven by a **scripted mock LLM** (a fake OpenAI-compatible server). Checks that a second film replays with 0 LLM calls and a missing film is reported without re-learning. Covers both tool modes. |
| `python tests/test_series.py` | network | Series handling with a hand-written recipe and no LLM: explicit episodes, being asked, a missing season, unreleased episodes, film vs. series with the same name. |
| `python tests/test_live.py --provider P --model M --key-file F --site URL --film "…" [--film2 "…"]` | network + real LLM | A real model learns a site from scratch; prints the recipe and token usage, then replays a second title. |
| `python tests/test_live_series.py --provider P --model M --key-file F` | network + real LLM | Starting from a film-only recipe, a real model must learn the series part; then a name-only request must ask. |

Each test uses a temporary `MOVIEDL_HOME`, so it never touches your recipes. Put API keys in a file
(e.g. `.deepseek_key`, which is git-ignored) rather than on the command line.

When changing site-facing behaviour, run `test_e2e_mock_llm.py` and `test_series.py`. Both are
quick and need no API key.

## Packaging

```bash
pip install -e ".[build]"        # Linux: ".[build,qt]"
python scripts/build.py          # → dist/MovieDL/  (dist/MovieDL.app on macOS)
python scripts/build.py --onefile    # any extra args are passed to PyInstaller
```

- PyInstaller can't cross-compile: build on each OS, or use the CI workflow
  (`.github/workflows/build.yml`), which builds all three on every `v*` tag or a manual run and
  uploads them as artifacts.
- The Chromium engine is **not bundled**. It downloads on first launch, or the app can use an
  installed Chrome or Edge (Settings → Browser).
- An icon is used if `assets/icon.ico` (Windows) or `assets/icon.icns` (macOS) exists.
- Smoke-test a build: `dist/MovieDL/MovieDL doctor` and `dist/MovieDL/MovieDL serve`.

## Extending MovieDL

### Add a recipe action

1. Add it to `ACTIONS` in `recipes.py` (required and optional arguments). Validation and the agent's
   prompt pick it up automatically.
2. Implement it in `run_step()` in `recipes.py`, usually by calling a new `BrowserSession` method
   in `browser.py`.
3. If the agent should use it while exploring, add a `ToolSpec` in `tool_specs()` and a branch in
   `LearningAgent._exec()` in `agent.py`.
4. Document it in [recipes.md](recipes.md#actions).

### Add an LLM provider preset

If it speaks the OpenAI chat-completions protocol, add an entry to `PROVIDER_PRESETS` in
`config.py`, and optionally its key's environment variable in `Settings.resolved_api_key()`. No
other change is needed.

For a provider with its own protocol, subclass `Conversation` in `llm.py`, implementing `send()`
(and `aclose()`). Keep the provider's native message history inside the adapter and return a
`Turn`. Then route to it in `make_conversation()`.

### Support a new kind of download

Downloads and streams are detected in `BrowserSession._on_download` and `_on_response`
(`browser.py`), and the resulting `Found.kind` is dispatched in `downloader.fetch()`. Add a kind
there, e.g. a torrent/magnet handler, if you need one.

## LLM layer

- **Anthropic:** uses the official `anthropic` SDK via `client.beta.messages.create`. The default
  model is `claude-opus-5-5`, with prompt caching (`cache_control`) and `output_config.effort`. For
  current Claude models (`claude-opus-5-5`, `claude-opus-5`, `claude-fable-5-1`, `claude-fable-5-2`,
  `claude-sonnet-5-5`) it sends the beta `server-side-fallback-2026-07-01` with `fallbacks:
  "default"`, so a safety refusal is retried on a fallback model server-side. Remove it in
  `AnthropicConversation.send()` if you don't want that. The full `response.content` is appended
  back unchanged, so thinking blocks are preserved.
- **OpenAI-compatible:** plain `httpx` POSTs to `{base_url}/chat/completions`. The adapter passes
  back `tool_calls` and, when present, `reasoning_content`, which DeepSeek requires during tool
  loops.
- **JSON mode:** the tools' JSON schemas are listed in the system prompt; the first JSON object in
  the reply (fenced or not) with a `tool` key is executed.

The agent loop is MovieDL's own, rather than a hosted agent service, because its tools must drive a
browser on the user's machine.

## Design decisions

| Decision | Why |
|---|---|
| Recipes are JSON data, not generated code | Safe to run, deterministic, diffable, easy to edit and share. The LLM can't run arbitrary code on your machine. |
| Every recipe is verified by a fresh-browser replay before saving | The agent's claim isn't trusted; only behaviour that can be reproduced is stored. |
| After learning, the job replays the recipe rather than using the agent's session | The same code path runs on every download, so a recipe that worked once keeps working. |
| Hard-coded titles are rejected | The commonest way an LLM writes a recipe that passes verification but works for only one title. |
| Downloads are detected and cancelled in the browser, then re-fetched with `httpx` | Resumable downloads with progress, and the browser can close. The browser fallback covers one-time links. |
| A failure re-learns only the broken part | Cheaper, and keeps parts that work (e.g. search) untouched. |
| Health check before re-learning a search | Distinguishes "title not on this site" from "recipe broken" without spending AI calls. |
| One `Conversation` interface over provider adapters | Any LLM works; provider-specific details stay inside the adapter. |
