# How it works

This page explains MovieDL's architecture and follows one request from start to finish. For the
recipe format itself, see [Recipes](recipes.md).

## Components

```mermaid
flowchart TB
    subgraph UI["Interfaces"]
        GUI["GUI (static/)<br/>desktop window or web browser"]
        CLI["CLI (__main__.py)"]
    end
    subgraph Core
        SRV["server.py<br/>FastAPI + WebSocket"]
        JOBS["jobs.py<br/>JobManager"]
        REQ["request.py<br/>parse 'S01E02…'"]
        REC["recipes.py<br/>store + replay"]
        AG["agent.py<br/>LearningAgent"]
        LLM["llm.py<br/>provider-agnostic"]
        BR["browser.py<br/>Playwright session"]
        DL["downloader.py<br/>HTTP / yt-dlp / browser"]
    end
    GUI <--> SRV
    SRV --> JOBS
    CLI --> JOBS
    JOBS --> REQ
    JOBS --> REC
    JOBS --> AG
    JOBS --> DL
    REC --> BR
    AG --> BR
    AG --> LLM
    LLM --> P1["Anthropic SDK"]
    LLM --> P2["OpenAI-compatible<br/>/chat/completions"]
```

| Module | Responsibility |
|---|---|
| `request.py` | Turns what you typed into a `Request`: title, season, episodes, "wants series". |
| `jobs.py` | Orchestrates a download: try sites in order, replay recipes, call the agent for missing or broken parts, ask the user about episodes, fetch files. Emits live events. |
| `recipes.py` | The recipe data model, the on-disk store (with version history), validation, and the deterministic replay engine. |
| `browser.py` | A Playwright Chromium session: page snapshots for the AI, ad-resistant actions (`click`, `follow`, `pick`, …), and automatic detection of downloads and video streams. |
| `agent.py` | The learning agent: system prompt, tools, the agent loop, and verifying a recipe in a fresh browser before saving it. |
| `llm.py` | One `Conversation` interface over two adapters: Anthropic and OpenAI-compatible (native tools or JSON-in-text). |
| `downloader.py` | Fetches the resolved file: resumable HTTP, yt-dlp for HLS/DASH, or the browser itself as a fallback. |
| `server.py` | HTTP API and WebSocket event stream for the GUI. See [HTTP API](http-api.md). |
| `config.py` | Settings, provider presets, data folders. |

## The life of a request

```mermaid
sequenceDiagram
    autonumber
    actor U as You
    participant J as JobManager
    participant R as Recipe replay
    participant A as Learning agent
    participant B as Browser
    participant D as Downloader

    U->>J: "Sacred Jewel S01E02"
    J->>J: parse → title, season 1, episode 2
    loop each site in catalogue
        J->>R: open_title (search steps)
        R->>B: goto ?s=Sacred+Jewel, pick best result
        alt film page
            R->>B: download steps
        else series page
            R->>B: list episodes
            opt you didn't name episodes
                J-->>U: WAITING: which episodes?
                U->>J: [2]
            end
            R->>B: open episode 2 link, episode_download steps
        end
        alt recipe missing or a step failed
            J->>A: learn the missing / broken part
            A->>B: explore (observe, click, follow…)
            A->>A: save_recipe → verify in a fresh browser
            A-->>J: verified recipe
            J->>R: replay again, deterministically
        end
        B-->>J: download detected (URL, filename, cookies)
        J->>D: fetch (resumable)
        D-->>U: file saved
    end
```

### 1. Understanding the request

`parse_request()` pulls the season and episode markers out of the text (`S01E02`, `season 2
episodes 1-4`, `complete`, `series`, …) and leaves the title. A `Request` that mentions any of
these is a *series request*. That changes how search results are ranked: towards `S01`/`Season 1`
pages and away from films.

### 2. Getting to the title's page

The recipe's **search** steps run (typically `goto` a search URL, then `pick`). `pick` scores
every result link against the title:

- **coverage**: the share of the title's words that appear in the result (stop-words ignored)
- **similarity** of the result's leading text to the title
- **prefer / avoid** regexes from the recipe. These are replaced by season-aware ones for series
  requests.

A result needs at least 60% coverage. If there are none, the film is simply **not on this site**.
If the search page itself looks broken, MovieDL runs a **health check**: it replays the search with
the title the recipe was verified on. If that still works, the recipe is fine and the title is
reported as not found; if it fails, the search part is re-learned.

### 3. Film or series?

- If the recipe knows how to list episodes (`episodes.selector`) and that finds two or more
  episodes, the page is a **series**. One episode also counts when you asked for a series or the
  page title looks like one.
- If the recipe has no episode part, the page title is checked for series markers (`S01`,
  `Season 2`, `Episode`, `TV Series`, `K-Drama`…).

### 4a. Films

The **download** steps run from the film page until a download starts. Then the file is fetched.

### 4b. Series

Episodes are listed and numbered from the link text, URL or surrounding text (`S01E03`,
`Episode 3`, `E03`), falling back to page order. Then:

- Episodes you named are used directly; ones not on the page are reported as missing.
- Otherwise the job **asks** (status `WAITING`), offering the episodes and any other seasons found
  in the search results.
- For each chosen episode: open its link, run **episode_download**, fetch the file into
  `<download folder>/<Show>/Season NN/`.

Your answer is remembered for the job, so if a re-learn happens part-way, you aren't asked again.

### 5. Retry before re-learning

Sites and file hosts are often slow or flaky. Actions wait up to 10 seconds for their element to
appear, and a failed film or episode download is retried once before MovieDL decides the recipe is
broken. Re-learning costs AI calls, so it only happens for failures that repeat.

### 6. Self-healing: learning only what's missing

Every failure is mapped to the part that needs (re)learning:

| Situation | Agent is asked to learn | Starting page |
|---|---|---|
| No recipe for the site | search + download / episodes | site home page |
| Search failed and the health check failed too | search (+ the rest if needed) | site home page |
| Film page, but no `download` steps, or they failed | download | the film page |
| Series page, but no `episodes`, or the first episode failed | episodes + episode_download | the series page |

The agent is shown the existing recipe and the error, so it fixes what's broken instead of starting
over. After learning, the job always **replays the new recipe deterministically**: the agent never
"just downloads" something itself. A job re-learns at most twice before giving up.

## The learning agent

The agent controls a real Chromium browser through tools that mirror recipe actions:

| Tool | Purpose |
|---|---|
| `observe` | Page URL, title, up to 140 interactive elements (each with a `ref` and a suggested selector) and the first 2,500 characters of page text. |
| `screenshot` | Only when *Send screenshots* is on. |
| `goto`, `click`, `follow`, `fill`, `press`, `pick`, `switch_tab`, `close_other_tabs`, `wait`, `scroll` | Act on the page. Action results include what happened (navigation, new tabs, detected downloads) and a fresh observation. |
| `list_episodes` | Test an episode selector on a series page. |
| `save_recipe` | Submit the recipe parts it learned. |
| `give_up` | CAPTCHA, login, paywall or no download option. |

**The browser detects downloads automatically.** It watches for file downloads and for large video
or HLS/DASH responses on the network. When one appears, the tool result says *DOWNLOAD/MEDIA
DETECTED*, and the agent's next step is to save the recipe. The browser cancels the download at
once; the real download happens later, using MovieDL's own downloader.

### Recipe verification

`save_recipe` doesn't trust the agent. Before saving anything it:

1. **Validates** the structure: known actions, required fields, a valid `episodes` object.
2. **Rejects exploration-only selectors** (`[data-mdl-ref=…]`).
3. **Rejects hard-coded titles**: the title, its URL-encoded, slug and dotted forms, and the title
   page's URL or slug must not appear in any step, so the recipe works for other titles.
4. **Replays the recipe in a fresh browser** with no shared state, from the right starting point,
   until a download is detected again.

If any check fails, the error and the replay log go back to the agent, which tries again, up to 4
attempts. Only a recipe that passes is stored.

## The LLM layer

`llm.py` hides provider differences behind one interface:

```python
conv = make_conversation(settings, system_prompt, tools)
turn = await conv.send(user_text="…")            # → Turn(text, tool_calls, stop, usage)
turn = await conv.send(tool_results=[ToolResult(…)])
```

Each adapter keeps the provider's own message history, so provider-specific data is passed back
unchanged: Claude's thinking blocks, OpenAI tool-call IDs, DeepSeek's `reasoning_content`.

| Adapter | Used for | Details |
|---|---|---|
| `AnthropicConversation` | Claude | Official SDK; prompt caching; `output_config.effort`; server-side refusal fallback on current models; screenshots as image blocks. |
| `OpenAIConversation`, native mode | Everything OpenAI-compatible | `tools` / `tool_calls`; screenshots sent as a user message with `image_url` (most servers reject images in tool messages). |
| `OpenAIConversation`, JSON mode | Models without tool support | Tools are described in the system prompt; the model replies with `{"tool": …, "args": …}`, parsed from plain text. |

## Downloading

When a download is resolved, `downloader.fetch()` chooses a method:

1. **HLS/DASH stream** → yt-dlp, with the page's referer and cookies. Needs ffmpeg.
2. **File** → MovieDL's resumable HTTP downloader, using the browser's cookies, user agent and
   referer. It writes `name.part`, resumes with a `Range` request after an interruption, and
   renames the file when complete. Names come from `Content-Disposition`, the site's suggested
   name, or the URL.
3. **Fallback:** if the server returns HTML or an error instead of the file (one-time links,
   cookie checks), the steps are replayed in a new browser that is allowed to download the file
   itself.

YouTube, Vimeo, archive.org and other links that yt-dlp supports directly skip all of the above.
