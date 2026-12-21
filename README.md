# MovieDL: a self-learning film downloader

Give MovieDL a film **name** or a **link**. The first time it meets a site, an AI agent drives a real
browser and works out how that site delivers its files. It then writes down what it learned as a
**recipe**: a small, deterministic JSON program. From then on that site is handled by replaying the
recipe, with **no AI involved**: fast, free and repeatable. If a site changes and the recipe breaks,
the agent re-learns it automatically.

Runs as a **desktop app** (Windows, macOS, Linux), as a **web app**, or from the **command line**.
Works with **any LLM**: Claude, OpenAI, Gemini, OpenRouter, Groq, DeepSeek, or local open-source
models via Ollama, LM Studio, vLLM or llama.cpp.

```
 "The Cat in the Hat"                                ┌───────────────────────────┐
        │                                            │ recipes/thenkiri.com.json │
        ▼                                            │  search:  goto ?s={query} │
 for each site in your catalogue:                    │           pick h2 a       │
   recipe exists? ── yes ──► replay it (no AI) ──────┤  download: follow …       │
        │                         │ broken?          │            click …        │
        no                        ▼                  └───────────────────────────┘
        └────────► AI agent explores in a browser ──► writes recipe ──► verified by
                                                       replay in a fresh browser ──► saved
   ▼
 download: resumable HTTP · HLS/DASH via yt-dlp · or via the browser itself
```

📖 **Full documentation: [docs/](docs/README.md)**: [getting started](docs/getting-started.md), [user guide](docs/user-guide.md), [AI models](docs/ai-models.md), [recipes](docs/recipes.md), [HTTP API](docs/http-api.md), [troubleshooting](docs/troubleshooting.md).

## Quick start (from source)

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e .                                      # Linux desktop window: pip install -e ".[qt]"
moviedl install-browser                               # one-time Chromium download (~150 MB)
moviedl doctor                                        # checks browser, model, ffmpeg
moviedl                                               # opens the desktop app
```

Then open **Settings**, pick a provider and model, and paste an API key (not needed for local models).

| Mode | Command |
|---|---|
| Desktop app | `moviedl` |
| Web app | `moviedl serve` and open http://127.0.0.1:8765. To use it from other devices: `moviedl serve --host 0.0.0.0 --token SECRET`, then open `http://<ip>:8765/?token=SECRET` |
| Terminal | `moviedl get "Mouse 2026"`, `moviedl get https://site/film-page/`, `moviedl get "Mouse" --site thenkiri.com` |
| Series | `moviedl get "Sacred Jewel S01E03"`, `"… s1 e2-5"`, `"… season 2 episodes 1,3,5-7"`, `"… season 1 complete"`, `"Mouse series"`, or just the name: you'll be asked which episodes |
| List learned sites | `moviedl recipes` |

## Choosing a model

| Provider | Notes |
|---|---|
| **Anthropic (Claude)** | Default: `claude-opus-5-5`. Uses the official SDK, with screenshots, adaptive thinking and server-side refusal fallback. |
| OpenAI / Gemini / OpenRouter / Groq / DeepSeek / Together | Any OpenAI-compatible `/chat/completions` endpoint. Type the model ID your account offers. |
| **Ollama / LM Studio / vLLM / llama.cpp** (local, open-source) | Base URL is pre-filled, no key needed. Use a model that supports tool calling (e.g. a recent Qwen or Llama instruct model). If yours doesn't, set **Tool mode → JSON in text**. Turn off **Send screenshots** unless it is a vision model. |

Learning a site is the only step that uses the model. It is a multi-step browsing task, so stronger
models learn faster and write more general recipes. Once a recipe exists, the model doesn't matter.

## Films and series

When the title turns out to be a series, MovieDL never just grabs one episode:

- If you named the season and episodes ("S01E02-05", "season 2 episodes 1,3"), it downloads exactly
  those. Episodes that aren't on the site yet are reported, not silently skipped.
- If you only gave the name, the job pauses and asks. The app shows the season's episodes as
  checkboxes, plus buttons for the other seasons it found; the terminal prompts you instead. Then it
  downloads your choice, one episode at a time.
- If you asked for a season the site doesn't have, it tells you which seasons it does have and lets
  you pick, instead of quietly downloading the wrong one.
- "Mouse series" (or "drama", "show", "k-drama") means you want the series, not a film with the same
  name.
- Each series is saved in its own folder, `<Show>/Season 01/`; films stay together in the download
  folder.

## Recipes: the saved learning

Recipes live in your data folder (`moviedl doctor` prints it), one JSON file per site, with every
version kept in `recipes/history/`. You can view, edit or delete them on the **Recipes** tab. Here is
the recipe for thenkiri.com produced during testing:

```json
{
  "domain": "thenkiri.com",
  "search": [
    {"action": "goto", "url": "{base}/?s={query_url}"},
    {"action": "pick", "selector": "h2.entry-title a", "prefer": "Movie", "avoid": "Drama|Series|S\\d{2}"}
  ],
  "download": [
    {"action": "follow", "selector": "a:has-text(\"Download Movie\")"},
    {"action": "click",  "selector": "#downloadbtn"},
    {"action": "click",  "selector": "a:has-text(\"Start download\")"},
    {"action": "expect_download", "timeout": 20}
  ]
}
```

For series, a recipe also has `episodes` (a selector matching one link per episode on a season
page) and `episode_download` (the steps after opening one episode's link). On thenkiri these are
`{"selector": "a:has-text(\"Download Episode\")"}`, then `click #downloadbtn` and
`follow "Start download"`. If a recipe only knows films and you ask for a series, the agent is sent
straight to the series page to learn just that part.

The recipe language has these actions: `goto`, `click` (with `expect: navigation` to beat ad
pop-unders), `follow`, `fill`, `press`, `pick` (fuzzy-matches the film title across search results),
`wait`, `wait_for`, `switch_tab`, `close_other_tabs`, `scroll` and `expect_download`. Templates:
`{query}`, `{query_url}`, `{query_slug}`, `{film_url}`, `{base}`.

Recipes are data, not code. The app never runs code that an LLM wrote, which keeps replay
deterministic and safe.

How the app keeps recipes healthy:
- **Verified before saving.** A new recipe is only stored after it reproduces the download in a
  fresh browser.
- **Self-healing.** If a step fails, the agent is shown the old recipe and the error, and re-learns
  the site.
- **No false alarms.** If a search finds nothing, MovieDL re-runs the recipe with the title it was
  verified on. If that still works, the film simply isn't on that site, so it moves on to the next
  site without re-learning.

## Building native apps

```bash
pip install -e ".[build]"        # Linux: ".[build,qt]"
python scripts/build.py          # → dist/MovieDL/ (or dist/MovieDL.app on macOS)
```

PyInstaller can't cross-compile, so build on each OS. The included GitHub Actions workflow
(`.github/workflows/build.yml`) builds for Windows, macOS and Linux on every `v*` tag. Packaged apps
download Chromium on first launch. Alternatively, set **Browser** to your installed Chrome or Edge.

## Tests

```bash
python tests/test_e2e_mock_llm.py native   # or: json - full learn→replay loop with a scripted mock LLM
python tests/test_series.py                # series: explicit episodes, asking, missing seasons/episodes (no LLM)
python tests/test_live.py --provider deepseek --model deepseek-v4-pro --key-file .deepseek_key \
       --site https://thenkiri.com/ --film "Mouse" --film2 "The Cat in the Hat"   # real LLM
python tests/test_live_series.py --provider deepseek --model deepseek-v4-pro --key-file .deepseek_key
```

A scripted mock LLM teaches the agent thenkiri.com, so no API key is needed. The test then checks
that a different film replays with zero LLM calls, and that a missing film is reported as "not
found" without re-learning. The final file transfer is stubbed out, so no film is downloaded.

## Project layout

```
moviedl/
  llm.py         provider-agnostic LLM layer (Anthropic SDK + OpenAI-compatible, native or JSON tools)
  agent.py       the learning agent: tools, prompt, verify-then-save
  browser.py     Playwright session: page snapshots, ad-resistant actions, download/stream detection
  recipes.py     recipe format, store, deterministic replay, health check
  downloader.py  resumable HTTP, yt-dlp for HLS/DASH, browser fallback
  jobs.py        orchestration: replay → re-learn → download, live events
  server.py      FastAPI API + WebSocket events; serves the GUI
  static/        GUI (shared by desktop and web)
  __main__.py    CLI / desktop launcher (pywebview)
```

## Notes

- **Proxies:** `HTTPS_PROXY` / `MOVIEDL_PROXY` are passed to the browser and the downloader.
- **HLS/DASH** streams need `ffmpeg` on your PATH.
- **Not supported:** DRM-protected streams (Netflix and similar). MovieDL will not try to get around
  DRM, CAPTCHAs, logins or paywalls; the agent gives up instead.
- **Your responsibility:** only download content you have the right to download. Much of what film
  sites host is copyrighted, and the laws on downloading it vary by country.
