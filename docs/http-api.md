# HTTP API

The GUI is a thin client over a local JSON API served by `moviedl serve` (or by the desktop app on
a random local port). You can use the same API to script MovieDL or build another front end.

- Base URL: `http://127.0.0.1:8765` by default.
- All bodies are JSON.
- **Auth:** if a token is set (`--token` or `MOVIEDL_TOKEN`), every `/api/*` request needs the
  header `X-Token: <token>` or the query parameter `?token=<token>`. Without it the server returns
  `401`.

## Jobs

### Start a download: `POST /api/jobs`

```json
{"input": "Sacred Jewel S01E02", "site": "https://thenkiri.com/"}
```

`input` is a title (with optional season/episodes) or a URL. `site` is optional and limits the job
to one site. The response is a [job object](#job-object).

```bash
curl -X POST localhost:8765/api/jobs -H 'Content-Type: application/json' \
     -d '{"input": "Mouse 2026"}'
```

### List jobs: `GET /api/jobs`

All jobs, newest first, without logs.

### One job, with its log: `GET /api/jobs/{id}`

Includes `log`: the last 300 lines.

### Answer an episode question: `POST /api/jobs/{id}/answer`

Only while the job's `status` is `waiting`. Send one of:

```json
{"episodes": [1, 2, 5]}
{"episodes": "1-3, 5"}
{"all": true}
{"season_url": "https://thenkiri.com/sacred-jewel-s02-…/"}
```

`season_url` (one of the `question.seasons[].url` values) switches season; the job then asks again
for that season. The server returns `409` if the job isn't waiting or the answer is empty.

### Cancel: `POST /api/jobs/{id}/cancel`

### Remove from the list: `DELETE /api/jobs/{id}`

Cancels the job if it's running. Downloaded files are kept.

### Job object

```json
{
  "id": "3f9c0a1b2d",
  "input": "Sacred Jewel",
  "site": null,
  "status": "waiting",
  "message": "Choose which episodes to download",
  "done_bytes": 0,
  "total_bytes": null,
  "speed": 0,
  "file": null,
  "files": [],
  "source": "thenkiri.com",
  "learned": false,
  "question": {
    "title": "Sacred Jewel S01 (Episode 6 Added) | Korean Drama",
    "season": 1,
    "url": "https://thenkiri.com/sacred-jewel-s01-complete-korean-drama/",
    "note": "",
    "requested": "",
    "episodes": [
      {"index": 0, "number": 1, "season": 1, "label": "Download Episode",
       "href": "https://downloadwella.com/…/Sacred.Jewel.S01E01.(THENKIRI.COM).mkv.html"}
    ],
    "seasons": [
      {"season": 1, "label": "Sacred Jewel S01 …", "url": "https://…", "current": true}
    ]
  },
  "selection": null,
  "created": 1797863624.5,
  "log": []
}
```

| Field | Meaning |
|---|---|
| `status` | `queued`, `resolving`, `learning`, `waiting`, `downloading`, `done`, `not_found`, `error`, `cancelled` |
| `message` | Human-readable state or result. |
| `done_bytes`, `total_bytes`, `speed` | Progress of the current file (`total_bytes` may be `null`; `speed` is bytes/s). |
| `file` / `files` | Last saved file / all saved files (several for series). |
| `source` | Domain currently being used. |
| `learned` | `true` if the AI learned something during this job. |
| `question` | Present only while `status == "waiting"`. |
| `selection` | The episode numbers chosen, once answered. |

## Live events: `WS /api/events`

Connect a WebSocket to `/api/events` (append `?token=…` if a token is set). Each message is one
JSON event:

| `type` | Fields | When |
|---|---|---|
| `job` | `job` (job object, no log) | Any status or message change, including when a question appears. |
| `progress` | `job_id`, `done`, `total`, `speed` | About twice a second while downloading. |
| `log` | `job_id`, `line` | Every log line. |
| `removed` | `job_id` | A job was removed. |

```js
const ws = new WebSocket("ws://127.0.0.1:8765/api/events");
ws.onmessage = m => {
  const ev = JSON.parse(m.data);
  if (ev.type === "job" && ev.job.status === "waiting") console.log("asks:", ev.job.question);
};
```

## Settings

### `GET /api/settings`

Returns `{"settings": {…}, "presets": {…}}`. `settings.api_key` is always `""`. Instead you get
`has_key`, `key_hint` (last 4 characters) and `llm_problem` (why the AI can't be used yet, or
`null`). `presets` lists the providers with their default base URL and model.

### `PUT /api/settings`

Send any subset of [settings keys](configuration.md#settings-reference). An empty `api_key` keeps
the stored key. Changing `provider` without `model` resets `model` to that provider's default.

```bash
curl -X PUT localhost:8765/api/settings -H 'Content-Type: application/json' \
     -d '{"provider": "deepseek", "model": "deepseek-v4-pro", "api_key": "sk-…", "vision": false}'
```

## Catalogue

| Request | Body | Effect |
|---|---|---|
| `GET /api/catalog` | | `[{url, domain, learned, version}]` in search order |
| `POST /api/catalog` | `{"url": "example.com"}` | Add a site (`https://` is added if missing; duplicates ignored). |
| `DELETE /api/catalog/{domain}` | | Remove a site. Its recipe is kept. |
| `POST /api/catalog/move` | `{"domain": "example.com", "delta": -1}` | Move a site up (`-1`) or down (`1`). |

All four return the updated catalogue.

## Recipes

| Request | Body | Effect |
|---|---|---|
| `GET /api/recipes` | | All recipes ([format](recipes.md#fields)). |
| `PUT /api/recipes/{domain}` | recipe JSON | Validate and save (the version is increased). Returns `400` with the problems if invalid. |
| `DELETE /api/recipes/{domain}` | | Delete; the site is re-learned on next use. |

## GUI

| Path | |
|---|---|
| `/` | The single-page app. |
| `/static/*` | Its JS and CSS. |
