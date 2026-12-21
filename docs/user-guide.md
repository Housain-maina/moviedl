# User guide

- [Ways to run MovieDL](#ways-to-run-moviedl)
- [Downloading films](#downloading-films)
- [Downloading series](#downloading-series)
- [The catalogue (Sites tab)](#the-catalogue-sites-tab)
- [Recipes tab](#recipes-tab)
- [Jobs: statuses, logs, cancelling](#jobs-statuses-logs-cancelling)
- [Terminal commands](#terminal-commands)
- [Using it from your phone or another computer](#using-it-from-your-phone-or-another-computer)

## Ways to run MovieDL

| Mode | Command | Notes |
|---|---|---|
| Desktop app | `moviedl` | Native window on Windows (WebView2), macOS (WebKit) and Linux (Qt or GTK). Falls back to your web browser if no window toolkit is available. |
| Web app | `moviedl serve` | Open <http://127.0.0.1:8765>. Same interface. |
| Terminal | `moviedl get "…"` | Same engine, prints progress, asks questions inline. |

All three share the same settings, catalogue and recipes.

## Downloading films

Type the title, optionally with the year, or paste the film page's URL:

```
The Cat in the Hat
Mouse 2026
https://thenkiri.com/mouse-2026-download-hollywood-movie/
```

What happens:

1. **By name:** each site in your catalogue is tried in order. The site's search runs, the
   result best matching your title is opened, and the download steps run. If the film isn't on
   a site, it moves on to the next one.
2. **By URL:** only that site is used, starting directly on the page you gave.
3. **YouTube, Vimeo, archive.org and similar:** if the link is one that
   [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports directly, it is downloaded with yt-dlp,
   with no learning needed.

When a site has both a film and a series with the same name, a plain title means the **film**. Add
`series` to get the show (see below).

## Downloading series

### Say exactly what you want

| Type | Meaning |
|---|---|
| `Sacred Jewel S01E03` | Season 1, episode 3 |
| `Sacred Jewel s1e2-5` / `S01E02-E05` | Season 1, episodes 2 to 5 |
| `Sacred Jewel season 2 episodes 1,3,5-7` | Season 2, episodes 1, 3, 5, 6, 7 |
| `The Last of Us s2 e1 and 3` | Season 2, episodes 1 and 3 |
| `Sacred Jewel season 1 complete` / `… all episodes` | Every episode of season 1 |
| `Sacred Jewel S02` / `season 2` | Season 2: you'll be asked which episodes |
| `Mouse series` / `Mouse drama` / `Mouse k-drama` / `Mouse show` | The series, not the film called *Mouse* |

### Or just give the name, and you'll be asked

If the title turns out to be a series and you didn't say which episodes, the job pauses with the
status **WAITING** and shows a picker:

- **Season buttons**, when the site has more than one season of the show. Click one to switch.
- **Episode checkboxes.** Episodes you already named are pre-ticked.
- A box where you can type a list, e.g. `1-3, 5`.
- **Download N selected** or **Download all**.

In the terminal you get a prompt instead:

```
📺 Sacred Jewel S01 (Episode 6 Added) | Korean Drama - season 1
   Episodes available: 1-6
   Seasons on this site: [s1] S01 (this one), [s2] S02
   Which episodes? e.g. 1-3,5 · 'all' · s2 to switch season · 'q' to cancel:
```

A waiting job gives up after one hour without an answer.

### What you'll see in other cases

- **Episodes that aren't out yet:** asking for `S01E05-09` when only 6 episodes exist downloads 5
  and 6, and the result says `not on site: episode 7-9`.
- **A season the site doesn't have:** you are asked, with a note such as *"Season 5 isn't on this
  site (found season 1)"*, instead of getting the wrong season.
- **File names** come from the site, usually including `S01E03`. Episodes are downloaded one at a
  time; the job shows `S01E03 (2 of 4)`.

### Where files are saved

Films go straight into your download folder. Each **series gets its own folder**, with one
sub-folder per season, the layout Plex, Jellyfin and Kodi expect:

```
~/Downloads/MovieDL/
├── Mouse.(THENKIRI.COM).2026.WEBRip.mkv          ← films stay together
├── The.Cat.In.The.Hat.2026.mkv
├── Sacred Jewel/
│   └── Season 01/
│       ├── Sacred.Jewel.S01E01.(THENKIRI.COM).mkv
│       └── Sacred.Jewel.S01E02.(THENKIRI.COM).mkv
└── Mouse/                                        ← site gave no season number
    └── Mouse.E01.(NKIRI.COM).mkv
```

The folder name is the show's title as the site lists it, cleaned of extras such as `S01`,
`(Episode 6 Added)` or `| Korean Drama`. Characters that aren't allowed in file names are
replaced; `Sound: Track` becomes `Sound - Track`.

## The catalogue (Sites tab)

The catalogue is the list of sites searched when you type a name.

- **Add site:** paste its home page address. It shows *not learned yet* until the first download.
- **↑ / ↓:** change the order. Sites higher up are tried first.
- **Remove:** stops searching that site. Its recipe is kept on the Recipes tab.

The **site selector** next to the search box restricts one download to a single site.

## Recipes tab

Each learned site has a recipe. The tab shows:

- the version, success and failure counts, and which AI model learned it
- the agent's notes on how the site works
- the steps for **search**, **download** (films) and **episodes / episode download** (series)

**Edit JSON** lets you change a recipe by hand; it is validated when you save.
**Delete** removes it, and the site is re-learned on its next use. Old versions are kept on
disk (see [Configuration → Files](configuration.md#files-and-folders)).

You rarely need to touch recipes. If a site changes, MovieDL notices the failure and re-learns the
broken part by itself. [Recipes](recipes.md) documents the format.

## Jobs: statuses, logs, cancelling

| Status | Meaning |
|---|---|
| `QUEUED` | Waiting for a free slot (see *Parallel downloads* in Settings). |
| `RESOLVING` | Replaying the recipe: searching, opening pages. |
| `LEARNING` | The AI agent is exploring the site. Only the first time, or after a site changes. |
| `WAITING` | Paused for you to choose episodes. |
| `DOWNLOADING` | Transferring the file(s), with progress and speed. |
| `DONE` | Saved. The path is shown. |
| `NOT FOUND` | No site in your catalogue has it. |
| `ERROR` | Something failed. Open **Log** to see why. |
| `CANCELLED` | You cancelled it. |

- **Log** shows the full, live log: every step, what the AI decided, and verification results.
- **Cancel** stops a running job. A partly downloaded file is kept as `name.part` and resumes
  next time.
- **✕** removes the job from the list. It does not delete downloaded files.

## Terminal commands

```text
moviedl                         open the desktop app
moviedl serve [--host H] [--port P] [--token T]
                                run the web app (default 127.0.0.1:8765)
moviedl get "TITLE or URL" [--site DOMAIN]
                                download from the terminal
moviedl recipes                 list learned sites
moviedl doctor                  check browser engine, model settings and ffmpeg
moviedl install-browser         download the browser engine
```

Examples:

```bash
moviedl get "Mouse 2026"
moviedl get "Sacred Jewel S01E01-03"
moviedl get "Sacred Jewel" --site thenkiri.com      # asks which episodes
moviedl get https://thenkiri.com/mouse-2026-download-hollywood-movie/
```

`moviedl get` exits with code 0 on success and 1 otherwise, so you can use it in scripts.

## Using it from your phone or another computer

Run the web app on a network interface and protect it with a token:

```bash
moviedl serve --host 0.0.0.0 --port 8765 --token choose-a-long-secret
```

Then open `http://<computer-ip>:8765/?token=choose-a-long-secret` on the other device. Downloads
are saved on the computer running MovieDL, not on the device you're browsing from.

> ⚠️ Without `--token`, anyone on your network can use the app and see your settings, though
> API keys are never sent back to the browser. Don't expose it to the internet.
