"""Fetch a resolved download: resumable HTTP, yt-dlp for HLS/DASH streams,
or (last resort) let the browser itself finish the download."""
from __future__ import annotations

import asyncio
import re
import time
import urllib.parse as up
from pathlib import Path
from typing import Callable

import httpx

from .browser import UA, BrowserSession, Found

Progress = Callable[[int, int | None, float], None]  # done bytes, total bytes, bytes/sec


class NotAFile(Exception):
    pass


class Cancelled(Exception):
    pass


def safe_name(name: str, fallback: str = "film") -> str:
    name = up.unquote(name or "").strip().replace("\x00", "")
    name = re.sub(r"\s*:\s+", " - ", name)  # "Sound: Track" → "Sound - Track" (':' is illegal on Windows)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return (name or fallback)[:180]


def filename_from_headers(h: httpx.Headers) -> str | None:
    cd = h.get("content-disposition") or ""
    m = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", cd)
    if m:
        return up.unquote(m.group(1).strip('"'))
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd)
    return m.group(1).strip() if m else None


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    i = 1
    while True:
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
        i += 1


def ytdlp_supports(url: str) -> bool:
    """True when yt-dlp has a dedicated extractor (YouTube, Vimeo, archive.org, …)."""
    try:
        from yt_dlp.extractor import gen_extractor_classes
    except ImportError:
        return False
    for ie in gen_extractor_classes():
        if ie.ie_key() != "Generic" and ie.suitable(url):
            return True
    return False


async def download_http(found: Found, dest_dir: Path, fallback_name: str, progress: Progress,
                        cancel: asyncio.Event, cookie: str = "") -> Path:
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if found.referer:
        headers["Referer"] = found.referer
    if cookie:
        headers["Cookie"] = cookie
    dest_dir.mkdir(parents=True, exist_ok=True)
    timeout = httpx.Timeout(30.0, read=120.0)
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, headers=headers) as client:
        async with client.stream("GET", found.url) as r:
            if r.status_code >= 400:
                raise NotAFile(f"HTTP {r.status_code} from {found.url}")
            ct = (r.headers.get("content-type") or "").lower()
            if "text/html" in ct or "json" in ct:
                raise NotAFile(f"server returned {ct}, not a file")
            name = filename_from_headers(r.headers) or found.filename or Path(up.urlparse(str(r.url)).path).name
            name = safe_name(name, fallback_name)
            if "." not in name[-6:]:
                ext = {"video/mp4": ".mp4", "video/x-matroska": ".mkv", "video/webm": ".webm"}.get(ct.split(";")[0], ".mp4")
                name += ext
            final = dest_dir / name
            part = final.with_name(final.name + ".part")
            total = int(r.headers["content-length"]) if (r.headers.get("content-length") or "").isdigit() else None
            have = part.stat().st_size if part.exists() else 0
            resumable = have > 0 and r.headers.get("accept-ranges", "").lower() == "bytes"
            if not resumable:
                return await _stream_to(r, part, final, 0, total, progress, cancel)
        # resume with a Range request
        async with client.stream("GET", found.url, headers={"Range": f"bytes={have}-"}) as r2:
            if r2.status_code == 206:
                return await _stream_to(r2, part, final, have, (have + int(r2.headers.get("content-length", 0))) or total,
                                        progress, cancel)
            return await _stream_to(r2, part, final, 0, total, progress, cancel)


async def _stream_to(r: httpx.Response, part: Path, final: Path, start: int, total: int | None,
                     progress: Progress, cancel: asyncio.Event) -> Path:
    done = start
    t0, last, done0 = time.monotonic(), 0.0, start
    with open(part, "ab" if start else "wb") as f:
        async for chunk in r.aiter_bytes(1 << 20):
            if cancel.is_set():
                raise Cancelled()
            f.write(chunk)
            done += len(chunk)
            now = time.monotonic()
            if now - last > 0.5:
                progress(done, total, (done - done0) / max(now - t0, 1e-6))
                last = now
    if total and done < total:
        raise IOError(f"connection closed early ({done}/{total} bytes) - run again to resume")
    progress(done, total or done, 0)
    out = unique_path(final)
    part.replace(out)
    return out


async def download_ytdlp(url: str, dest_dir: Path, progress: Progress, cancel: asyncio.Event,
                         referer: str | None = None, cookie: str = "", title: str | None = None) -> Path:
    import yt_dlp

    dest_dir.mkdir(parents=True, exist_ok=True)
    result: dict = {}

    def hook(d):
        if cancel.is_set():
            raise Cancelled()
        if d.get("status") == "downloading":
            progress(int(d.get("downloaded_bytes") or 0), d.get("total_bytes") or d.get("total_bytes_estimate"),
                     float(d.get("speed") or 0))
        elif d.get("status") == "finished":
            result["file"] = d.get("filename")

    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    if cookie:
        headers["Cookie"] = cookie
    outtmpl = str(dest_dir / (safe_name(title) + ".%(ext)s" if title else "%(title).150B.%(ext)s"))
    opts = {"outtmpl": outtmpl, "http_headers": headers, "progress_hooks": [hook], "quiet": True,
            "no_warnings": True, "noprogress": True, "format": "bv*+ba/b", "merge_output_format": "mp4",
            "concurrent_fragment_downloads": 8, "continuedl": True}

    def run():
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            result["file"] = ydl.prepare_filename(info)
            if info.get("requested_downloads"):
                result["file"] = info["requested_downloads"][0].get("filepath") or result["file"]

    await asyncio.to_thread(run)
    return Path(result["file"])


async def download_via_browser(found: Found, dest_dir: Path, fallback_name: str, progress: Progress,
                               cancel: asyncio.Event) -> Path:
    """The browser already started this download (keep_downloads=True); wait and move it."""
    d = found.download
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = unique_path(dest_dir / safe_name(d.suggested_filename or fallback_name))
    progress(0, None, 0)
    task = asyncio.ensure_future(d.save_as(final))
    while not task.done():
        if cancel.is_set():
            await d.cancel()
            raise Cancelled()
        await asyncio.sleep(1)
        if final.exists():
            progress(final.stat().st_size, None, 0)
    await task
    return final


async def fetch(found: Found, session: BrowserSession, dest_dir: Path, title: str, progress: Progress,
                cancel: asyncio.Event, log: Callable[[str], None]) -> Path:
    cookie = await session.cookie_header(found.url) if session and session.context else ""
    if found.kind in ("hls", "dash"):
        log(f"⬇️  Stream ({found.kind}) → yt-dlp")
        return await download_ytdlp(found.url, dest_dir, progress, cancel, found.referer, cookie, title)
    if found.download and session.keep_downloads:
        return await download_via_browser(found, dest_dir, title, progress, cancel)
    log(f"⬇️  {found.url[:160]}")
    return await download_http(found, dest_dir, title, progress, cancel, cookie)
