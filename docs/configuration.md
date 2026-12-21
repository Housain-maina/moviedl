# Configuration

Almost everything is set in the app under **Settings**. The values are stored in `settings.json` in
the data folder and shared by the desktop app, web app and terminal.

## Settings reference

| Setting (`settings.json` key) | Default | Description |
|---|---|---|
| Provider (`provider`) | `anthropic` | One of `anthropic`, `openai`, `openrouter`, `gemini`, `groq`, `deepseek`, `together`, `ollama`, `lmstudio`, `vllm`. See [AI models](ai-models.md). |
| Model (`model`) | `claude-opus-5-5` | Model ID for the provider. |
| API key (`api_key`) | empty | Falls back to the provider's environment variable (see below). Never sent back to the browser; the UI only shows its last 4 characters. |
| Base URL (`base_url`) | provider default | Override the API endpoint, e.g. a remote Ollama server. |
| Tool mode (`tool_mode`) | `native` | `native` or `json`. Use `json` for models without tool calling. |
| Send screenshots (`vision`) | `true` | Send page screenshots while learning. Vision models only. |
| Effort (`effort`) | `high` | Claude only: `low`, `medium`, `high`, `xhigh`, `max`, or empty for the model default. |
| Max agent steps (`max_agent_steps`) | `60` | Limit on actions per learning run. |
| Download folder (`download_dir`) | `~/Downloads/MovieDL` | Where files are saved. Created if missing. Films go directly in it; each series goes in `<Show>/Season NN/` ([details](user-guide.md#where-files-are-saved)). |
| Quality preference (`quality_preference`) | `highest available quality` | Free text passed to the agent when a site offers several versions. |
| Browser (`browser_channel`) | bundled Chromium | `""` = bundled Chromium, `chrome` = your installed Google Chrome, `msedge` = Microsoft Edge. Using an installed browser skips the 150 MB engine download. |
| Parallel downloads (`max_parallel_jobs`) | `2` | Jobs running at once; the rest queue. Takes effect after a restart. |
| Show the browser while it works (`headless` = false) | off | Shows the browser window during learning and replay. Useful for watching or debugging. |
| Catalogue (`catalog`) | `["https://thenkiri.com/"]` | Sites searched by name, in order. Managed on the Sites tab. |

## Environment variables

| Variable | Purpose |
|---|---|
| `MOVIEDL_HOME` | Use a different data folder (settings, recipes). Handy for testing or portable installs. |
| `MOVIEDL_TOKEN` | Require this token for the web API. Same as `moviedl serve --token`. |
| `MOVIEDL_PROXY` | Proxy for the browser, e.g. `http://user:pass@host:3128`. Takes precedence over the variables below. |
| `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY` | Standard proxy settings, used by the browser, the downloader and the AI client. |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY`, `TOGETHER_API_KEY` | API keys, used when the Settings field is empty. |
| `PLAYWRIGHT_BROWSERS_PATH` | Where the browser engine is stored (Playwright's default otherwise). |

## Files and folders

The data folder holds:

```
settings.json        all settings above (chmod 600 - it may contain your API key)
recipes/             one <domain>.json per learned site
recipes/history/     every saved version: <domain>.v<N>.json
```

Its default location:

| OS | Data folder |
|---|---|
| Linux | `~/.local/share/moviedl` |
| macOS | `~/Library/Application Support/moviedl` |
| Windows | `%LOCALAPPDATA%\moviedl` |

Run `moviedl doctor` to see the folder actually in use.

Partly downloaded files are kept next to the final file as `<name>.part` and resumed on the next
attempt.

## Backing up and moving

Copy the data folder to keep your settings and every learned site. On a new machine, put it in the
same place (or point `MOVIEDL_HOME` at it) and everything works without learning any site again.
Recipes don't contain secrets, so the `recipes/` folder is safe to share.
