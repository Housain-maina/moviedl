# Troubleshooting

Start with:

```bash
moviedl doctor
```

and open the job's **Log** in the app. Most problems are explained there.

## Installation and startup

### `browser: ❌ … Executable doesn't exist`

The browser engine isn't installed. Run `moviedl install-browser`, or choose **Settings → Browser →
Installed Google Chrome / Microsoft Edge**.

### The app opens in my web browser instead of its own window (Linux)

No GUI toolkit for pywebview is installed. Run `pip install -e ".[qt]"`, or use the GTK backend
with `pip install -e ".[gtk]"` plus your distribution's WebKitGTK packages. The web-browser
fallback works fine too.

### `moviedl: command not found`

Activate the virtual environment (`source .venv/bin/activate`, or `.venv\Scripts\activate` on
Windows), or run `python -m moviedl`.

## AI model

### "Learning this needs an AI model, but no API key is set…"

The site (or a part of it) hasn't been learned yet and no model is configured. Set one in
**Settings → AI model**; see [AI models](ai-models.md). Sites already learned work without a model.

### `LLM server returned 400 … (this model may not support tool calling…)`

Switch **Tool mode** to `JSON in text`, or choose a model with tool support.

### `Model not found` / `LLM server returned 404`

The model ID is wrong for that provider. List the valid IDs with the provider's `/models` endpoint,
e.g.:

```bash
curl https://api.deepseek.com/models -H "Authorization: Bearer $DEEPSEEK_API_KEY"
```

### `Anthropic rejected the API key` / `401`

Re-paste the key in Settings, and check there's no stray space or quote around it.

### "The model stopped calling tools without saving a recipe" / "Gave up after 60 steps"

The model couldn't work the site out. Try, in order:

1. A stronger model (see [AI models](ai-models.md)).
2. Turn on **Show the browser while it works** and watch where it gets stuck.
3. Turn on **Send screenshots** if your model can read images.
4. Raise **Max agent steps** for sites with many hops.

### "Agent gave up: CAPTCHA / login required"

MovieDL doesn't solve CAPTCHAs or log in to accounts. Use a different site.

## Finding titles

### `NOT FOUND` but the film is on the site

- Check the spelling, and try with or without the year.
- If a series and a film share a name, add `series` (`Mouse series`) or a season (`S01`).
- Open the log: `pick` prints its ranking (`Ranking: 1.55 'Mouse (2026) …'; 0.75 …`). If the right
  result scored low, the recipe's `prefer`/`avoid` may be too strict. Edit them on the
  [Recipes](recipes.md) tab.

### It downloaded the wrong title

Look at the `pick` ranking in the log and make the request more specific (add the year or the
season). For a site that consistently mis-ranks, tune `prefer`/`avoid` in its recipe.

### It downloaded only one episode / didn't ask about episodes

Recipes learned before series support didn't know how to list episodes. On the next series
request MovieDL detects this ("this title is a series but the recipe doesn't know how to list
episodes") and learns just that part. If it still treats a series page as a film, delete the
site's recipe on the Recipes tab so it is learned from scratch.

### "Season 5 isn't on this site"

The site doesn't have that season. Pick one of the seasons offered, or add another site to your
catalogue.

## Downloading

### `Direct fetch failed (server returned text/html…)`

Not an error by itself. The site's file link needs the browser, so MovieDL falls back to letting
the browser download it. Progress is less detailed in this mode.

### The download stopped part-way

Run the same request again. The `.part` file is resumed from where it stopped, if the server
supports it.

### HLS/DASH stream fails

Install ffmpeg and make sure it's on your PATH (`moviedl doctor` shows it).

### DRM-protected services (Netflix and similar)

Not supported, and they won't be: MovieDL doesn't get around DRM.

## A site changed and now fails

Nothing to do. When a recipe step fails, MovieDL logs `⚠️ … Re-learning…` or `🧩 … learning that
part` and fixes the broken part automatically, keeping the old version in `recipes/history/`. If
re-learning keeps failing, delete the recipe to start fresh, or try another model.

## Network and proxies

- Behind a proxy: set `HTTPS_PROXY` (and `NO_PROXY` for local addresses), or `MOVIEDL_PROXY` for
  the browser only.
- Corporate networks or ad blockers may block the file hosts some sites use. The log shows the
  host that failed.

## Still stuck?

Turn on **Show the browser while it works**, run the job again and watch it. Then compare what you
see with the job's **Log** and the site's recipe on the Recipes tab.
