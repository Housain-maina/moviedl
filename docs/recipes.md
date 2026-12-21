# Recipes

A recipe is what MovieDL learned about one website, stored as JSON. It is **data, not code**:
MovieDL interprets a fixed set of actions and never runs code an AI wrote. That keeps replays
deterministic and safe, and makes recipes easy to read and edit.

## Where recipes live

```
<data dir>/recipes/
  thenkiri.com.json            ← current recipe
  history/
    thenkiri.com.v1.json       ← every saved version
    thenkiri.com.v2.json
```

`moviedl doctor` prints `<data dir>`; [Configuration](configuration.md#files-and-folders) lists
the defaults. To roll back, copy a history file over the current one.

## A complete example

This recipe was learned for thenkiri.com by `deepseek-v4-pro`: the film part first, then the series
part.

```json
{
  "domain": "thenkiri.com",
  "base_url": "https://thenkiri.com/",
  "search": [
    {"action": "goto", "url": "https://thenkiri.com/?s={query_url}"},
    {"action": "pick", "selector": "h2.search-entry-title > a", "query": "{query}",
     "prefer": "Movie", "avoid": "Korean Drama|TV Series|Anime|Foreign"}
  ],
  "download": [
    {"action": "follow", "selector": "a:has-text(\"Download Movie\")"},
    {"action": "click",  "selector": "#downloadbtn"},
    {"action": "follow", "selector": "a:has-text(\"Start download\")"},
    {"action": "expect_download", "timeout": 60}
  ],
  "episodes": {"selector": "a:has-text(\"Download Episode\")"},
  "episode_download": [
    {"action": "click",  "selector": "#downloadbtn"},
    {"action": "follow", "selector": "a:has-text(\"Start download\")"},
    {"action": "expect_download", "timeout": 60}
  ],
  "notes": "WordPress search uses ?s={query}. Film pages have one 'Download Movie' link to downloadwella.com …",
  "aliases": [],
  "sample_query": "Mouse",
  "version": 2,
  "learned_with": "deepseek/deepseek-v4-pro",
  "stats": {"success": 14, "fail": 0}
}
```

## Fields

| Field | Type | Meaning |
|---|---|---|
| `domain` | string | Site domain without `www.`. Also the file name. |
| `base_url` | string | Site home page; available as `{base}`. |
| `search` | steps | From nothing to the title's own page (film page or season page). |
| `download` | steps | From a **film** page until the download starts. |
| `episodes` | object | On a **series/season** page: `{"selector": "...", "attr": "href"}`. Matches one element per episode; the element's `attr` (default `href`) is that episode's link. |
| `episode_download` | steps | Run after opening **one episode's** link, until its download starts. May be empty if the episode link is the file itself. |
| `notes` | string | Free text: how the site works. |
| `aliases` | list | Other domains for the same site, e.g. a mirror domain. |
| `sample_query` | string | A title known to work; used by the search health check. |
| `version` | int | Increased on every save. |
| `learned_with` | string | `provider/model` that produced it. |
| `stats` | object | Success / failure counts. |
| `created`, `updated` | number | Unix timestamps. |

A site with only films needs `search` + `download`; a site with only series needs `search` +
`episodes` (+ `episode_download`). Parts the site doesn't need can be left out.

## Actions

Each step is an object with an `action` and its arguments. Any step may also carry a `note`.

| Action | Required | Optional | What it does |
|---|---|---|---|
| `goto` | `url` | | Navigate the current tab. |
| `click` | `selector` | `nth` (0), `expect` (`any`), `timeout` (15 s) | Click an element. With `expect: "navigation"`, if the click only opens a pop-up ad and the page doesn't move, the pop-up is closed and the click retried (up to 3 times). `expect: "popup"` switches to the tab the click opens. |
| `follow` | `selector` | `nth` (0), `attr` (`href`) | Read the element's link and open it **in the same tab**. Preferred over `click` for plain links because it sidesteps pop-up ads. |
| `fill` | `selector`, `text` | | Type into an input. |
| `press` | `key` | `selector` | Press a key, e.g. `Enter`. |
| `pick` | `selector` | `query` (`{query}`), `prefer`, `avoid`, `attr` | Among **all** elements matching `selector` (e.g. every search-result title), open the one best matching the title. `prefer`/`avoid` are regexes that raise or lower a result's score. |
| `wait` | `seconds` | | Sleep, e.g. for a countdown (max 120). |
| `wait_for` | `selector` | `timeout` (30 s) | Wait until an element is visible. |
| `switch_tab` | | `url_contains` or `index` | Make another tab active. |
| `close_other_tabs` | | | Close every tab except the active one. |
| `scroll` | | `direction` (`down`) | Scroll the page. |
| `expect_download` | | `timeout` (30 s) | Wait for a download or stream to start; fail if none does. |

Steps stop early as soon as a download is detected, so the last steps may never run.

### Selectors

Selectors are [Playwright selectors](https://playwright.dev/python/docs/selectors):

| Kind | Example |
|---|---|
| CSS | `h2.entry-title a`, `#downloadbtn`, `a[href*="download"]` |
| Contains text | `a:has-text("Download Episode")` |
| Exact text | `text="Start download"` |
| Nth match | `a.download >> nth=1` |

### Template variables

Any string value may contain:

| Variable | Value for "The Cat in the Hat" |
|---|---|
| `{query}` | `The Cat in the Hat` |
| `{query_url}` | `The+Cat+in+the+Hat` |
| `{query_slug}` | `the-cat-in-the-hat` |
| `{film_url}` | URL of the title's page (in download / episode steps) |
| `{base}` | `base_url` without the trailing `/` |

For series requests, `{query}` is the show title only. `Sacred Jewel S01E02` searches for
`Sacred Jewel`.

## Rules a recipe must pass

MovieDL checks these when the agent saves a recipe and when you save one in the editor:

- Every action is known, required fields are present, and there are no unknown fields.
- `episodes` is an object with a non-empty `selector`.
- *(Agent-saved recipes only)* No `[data-mdl-ref=…]` selectors, which exist only during
  exploration.
- *(Agent-saved recipes only)* No hard-coded title: the title, its URL-encoded, slug and dotted
  forms, and the title page's URL or slug may not appear in any step.
- *(Agent-saved recipes only)* A replay in a fresh browser must reach a download.

## Editing recipes by hand

Use **Recipes → Edit JSON** in the app, or edit the file while the app is stopped. Typical edits:

- **Prefer another quality:** change a `follow` selector from `a:has-text("480p")` to
  `a:has-text("720p")`.
- **Fix a renamed button:** update the selector text.
- **Add a mirror domain:** add it to `aliases`.

Hand edits are not verified by replay. Test them with one download. If you break a recipe, MovieDL
notices on the next failure and re-learns the broken part.

## Writing a recipe for a new site without AI

You can create a recipe by hand and skip learning:

1. Open the site in your browser and note the search URL format and the selectors for results and
   download buttons (right-click → *Inspect*).
2. Use `PUT /api/recipes/<domain>` (see [HTTP API](http-api.md#recipes)) or save a JSON file in
   the recipes folder.
3. Download something from the site to test it.
