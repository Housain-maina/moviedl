"""MovieDL command line.

  moviedl                       open the desktop app (falls back to your web browser)
  moviedl serve [--host --port] run the web app (open http://host:port)
  moviedl get "Film name"|URL   download from the terminal
  moviedl recipes               list learned sites
  moviedl doctor                check browser engine, model config and ffmpeg
  moviedl install-browser       pre-download the browser engine
"""
from __future__ import annotations

import argparse
import asyncio
import socket
import sys
import threading
import time
import webbrowser


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(host: str, port: int, token: str | None):
    import uvicorn

    from .server import create_app

    if host not in ("127.0.0.1", "localhost") and not token:
        print("⚠️  Serving on a public interface without --token: anyone on your network can use this app.")
    uvicorn.run(create_app(token), host=host, port=port, log_level="warning")


def desktop():
    import uvicorn

    from .server import create_app

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}/"
    try:
        import webview  # pywebview: native window (WebView2 on Windows, WebKit on macOS, GTK/Qt on Linux)

        webview.create_window("MovieDL", url, width=1180, height=820, min_size=(760, 560))
        webview.start()
    except Exception as e:  # no GUI toolkit available - use the default browser
        print(f"Native window unavailable ({e}); opening {url} in your browser. Ctrl+C to quit.")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    server.should_exit = True


async def _cli_get(text: str, site: str | None):
    from .config import load_settings
    from .jobs import JobManager
    from .recipes import RecipeStore

    settings = load_settings()
    mgr = JobManager(lambda: settings, RecipeStore())
    q: asyncio.Queue = asyncio.Queue()
    mgr.subscribers.add(q)
    job = mgr.submit(text, site)
    last = 0.0
    while True:
        ev = await q.get()
        if ev["type"] == "log":
            print(ev["line"])
        elif ev["type"] == "progress" and time.time() - last > 1:
            last = time.time()
            tot = ev["total"]
            pct = f"{ev['done'] / tot * 100:5.1f}%" if tot else f"{ev['done'] / 1e6:.0f} MB"
            print(f"\r⬇️  {pct}  {ev['speed'] / 1e6:.2f} MB/s   ", end="", flush=True)
        elif ev["type"] == "job" and ev["job"]["status"] == "waiting" and ev["job"]["question"]:
            answer = await asyncio.to_thread(_ask_episodes, ev["job"]["question"])
            if answer is None:
                mgr.cancel(job.id)
            else:
                mgr.answer(job.id, answer)
        elif ev["type"] == "job" and ev["job"]["status"] in ("done", "error", "not_found", "cancelled"):
            print(f"\n{ev['job']['status'].upper()}: {ev['job']['message']}")
            for f in ev["job"]["files"]:
                print("  ", f)
            return 0 if ev["job"]["status"] == "done" else 1


def _ask_episodes(q: dict) -> dict | None:
    from .request import compact, parse_numbers

    print(f"\n📺 {q['title']}" + (f" - season {q['season']}" if q["season"] else ""))
    if q.get("note"):
        print(f"   ⚠️  {q['note']}")
    nums = [e["number"] for e in q["episodes"]]
    print(f"   Episodes available: {compact(nums)}")
    seasons = q.get("seasons") or []
    if seasons:
        print("   Seasons on this site: " + ", ".join(
            f"[s{i + 1}] {('S%02d' % o['season']) if o['season'] else o['label'][:30]}{' (this one)' if o['current'] else ''}"
            for i, o in enumerate(seasons)))
    hint = q.get("requested") or ""
    while True:
        try:
            raw = input(f"   Which episodes? e.g. 1-3,5 · 'all'{' · s2 to switch season' if seasons else ''} · 'q' to cancel"
                        + (f" [{hint}]" if hint else "") + ": ").strip() or hint
        except EOFError:
            return None
        if raw.lower() in ("q", "quit", "cancel"):
            return None
        if raw.lower() in ("a", "all"):
            return {"all": True}
        if seasons and raw.lower().startswith("s") and raw[1:].isdigit() and 1 <= int(raw[1:]) <= len(seasons):
            return {"season_url": seasons[int(raw[1:]) - 1]["url"]}
        picked = [n for n in parse_numbers(raw) if n in nums]
        if picked:
            return {"episodes": picked}
        print("   Didn't catch that - try again.")


async def _doctor() -> int:
    import shutil

    from .browser import BrowserSession
    from .config import DATA_DIR, load_settings

    s = load_settings()
    ok = True
    print(f"data dir      : {DATA_DIR}")
    print(f"downloads     : {s.download_dir}")
    print(f"LLM           : {s.provider} / {s.model or '(no model set)'}  tool_mode={s.tool_mode}")
    if s.protocol == "anthropic" and not s.resolved_api_key():
        print("                ⚠️  no API key (set it in Settings or ANTHROPIC_API_KEY)")
    print(f"ffmpeg        : {shutil.which('ffmpeg') or '⚠️  not found (needed only for HLS/DASH streams)'}")
    try:
        async with BrowserSession(headless=True, channel=s.browser_channel) as b:
            await b.page.set_content("<title>ok</title>")
            print(f"browser       : OK ({b.browser.browser_type.name} {b.browser.version})")
    except Exception as e:
        ok = False
        print(f"browser       : ❌ {e}")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="moviedl", description="Self-learning film downloader")
    sub = ap.add_subparsers(dest="cmd")
    sp = sub.add_parser("serve", help="run the web app")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--token", help="require this token (use when exposing on a network)")
    gp = sub.add_parser("get", help="download a film by name or URL")
    gp.add_argument("input")
    gp.add_argument("--site", help="only use this site")
    sub.add_parser("recipes", help="list learned sites")
    sub.add_parser("install-browser", help="download the browser engine")
    sub.add_parser("desktop", help="open the desktop app (default)")
    sub.add_parser("doctor", help="check browser, model and tools")
    a = ap.parse_args(argv)

    if a.cmd == "serve":
        serve(a.host, a.port, a.token)
    elif a.cmd == "get":
        sys.exit(asyncio.run(_cli_get(a.input, a.site)))
    elif a.cmd == "recipes":
        from .recipes import RecipeStore

        for r in RecipeStore().all():
            print(f"{r.domain:30} v{r.version:<3} search={len(r.search)} download={len(r.download)} "
                  f"ok={r.stats.get('success', 0)} fail={r.stats.get('fail', 0)}  learned with {r.learned_with}")
    elif a.cmd == "doctor":
        sys.exit(asyncio.run(_doctor()))
    elif a.cmd == "install-browser":
        from .browser import ensure_browser_installed

        ensure_browser_installed()
    else:
        desktop()


if __name__ == "__main__":
    main()
