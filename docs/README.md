# MovieDL documentation

MovieDL is a self-learning film and series downloader. The first time it meets a website, an AI
agent drives a real browser to work out how that site delivers its files. It then saves what it
learned as a **recipe**, a small deterministic program that is replayed for every later download
from that site, with no AI involved.

## Start here

| If you want to… | Read |
|---|---|
| Install it and download your first film | [Getting started](getting-started.md) |
| Learn everyday use: films, series, sites, recipes | [User guide](user-guide.md) |
| Pick or set up an AI model (Claude, DeepSeek, OpenAI, local Ollama, …) | [AI models](ai-models.md) |
| Fix something that isn't working | [Troubleshooting](troubleshooting.md) |

## Reference

| Topic | Read |
|---|---|
| Every setting, environment variable and file location | [Configuration](configuration.md) |
| The recipe format: parts, actions, templates, examples | [Recipes](recipes.md) |
| The local HTTP + WebSocket API behind the GUI | [HTTP API](http-api.md) |

## For developers

| Topic | Read |
|---|---|
| Architecture and the life of a download | [How it works](how-it-works.md) |
| Code layout, tests, packaging, extending | [Development](development.md) |

## The idea in one picture

```mermaid
flowchart LR
    A["You: 'Sacred Jewel S01E02'"] --> B{Recipe for<br/>this site?}
    B -- yes --> C[Replay recipe<br/>no AI]
    B -- no / broken --> D[AI agent explores<br/>in a real browser]
    D --> E[Writes recipe]
    E --> F[Verify by replaying<br/>in a fresh browser]
    F -- passes --> G[(Save recipe)]
    F -- fails --> D
    G --> C
    C --> H[Download file]
```

Learning costs a few AI calls once per site. Every download after that is a fast, free and
repeatable replay. If the site changes and the recipe breaks, MovieDL re-learns only the broken
part.
