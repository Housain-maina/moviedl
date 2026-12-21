"""Playwright browser session + the primitive actions shared by the learning
agent (exploration) and the recipe replayer (deterministic execution)."""
from __future__ import annotations

import asyncio
import base64
import os
import re
import subprocess
import sys
import time
import urllib.parse as up
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Callable

from playwright.async_api import Download, Error as PWError, Page, Response, async_playwright

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MEDIA_EXT = re.compile(r"\.(mp4|mkv|webm|avi|mov|m4v|wmv|flv)(\?|$)", re.I)
MIN_MEDIA_BYTES = 20 * 1024 * 1024  # ignore ad clips / previews smaller than this
STOPWORDS = {"the", "a", "an", "of", "and", "in", "on", "to", "download", "movie", "film", "full", "hd"}


class StepError(Exception):
    """A recipe step could not be executed - the site changed or the recipe is wrong."""


class NotFoundOnSite(Exception):
    """The site works, but has no matching film."""


class SearchStepError(StepError):
    """A step of the *search* part failed (could be a broken recipe or just no results)."""


NO_RESULTS = re.compile(r"\b(no results|nothing found|nothing matched|no posts found|0 results|no matches|"
                        r"did not match any|couldn.t find|could not find|no movies found)\b", re.I)


@dataclass
class Found:
    url: str
    kind: str  # file | hls | dash | media
    filename: str | None = None
    size: int | None = None
    referer: str | None = None
    via: str = "download-event"
    download: Download | None = field(default=None, repr=False)

    def describe(self) -> str:
        sz = f", {self.size / 1e6:.1f} MB" if self.size else ""
        return f"{self.kind} via {self.via}: {self.filename or ''} {self.url[:200]}{sz}"


def proxy_from_env() -> dict | None:
    raw = os.environ.get("MOVIEDL_PROXY") or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") \
        or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    if not raw:
        return None
    u = up.urlparse(raw if "://" in raw else "http://" + raw)
    if not u.hostname:
        return None
    px = {"server": f"{u.scheme}://{u.hostname}:{u.port or 80}"}
    if u.username:
        px["username"] = up.unquote(u.username)
        px["password"] = up.unquote(u.password or "")
    no = os.environ.get("NO_PROXY") or os.environ.get("no_proxy")
    if no:
        px["bypass"] = no
    return px


def ensure_browser_installed(log: Callable[[str], None] = print) -> None:
    """Download Playwright's Chromium if missing (first run of a packaged app)."""
    from playwright._impl._driver import compute_driver_executable, get_driver_env

    node, cli = compute_driver_executable()
    log("Installing browser engine (one-time, ~150 MB)…")
    subprocess.run([node, cli, "install", "chromium"], env=get_driver_env(), check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)


def norm_tokens(s: str) -> list[str]:
    s = s.lower().replace("’", "'").replace("&", " and ")
    s = re.sub(r"[^a-z0-9']+", " ", s)
    return [t.strip("'") for t in s.split() if t.strip("'")]


def match_score(query: str, text: str, prefer: str | None = None, avoid: str | None = None) -> float:
    q = [t for t in norm_tokens(query) if t not in STOPWORDS] or norm_tokens(query)
    if not q:
        return 0.0
    tt = set(norm_tokens(text))
    coverage = sum(1 for t in q if t in tt) / len(q)
    head = re.split(r"[|(\[]", text, maxsplit=1)[0]
    ratio = SequenceMatcher(None, " ".join(norm_tokens(query)), " ".join(norm_tokens(head))).ratio()
    score = coverage + 0.25 * ratio
    if prefer and re.search(prefer, text, re.I):
        score += 0.3
    if avoid and re.search(avoid, text, re.I):
        score -= 0.5
    return score if coverage >= 0.6 else min(score, 0.59)


SNAPSHOT_JS = r"""
(maxEls) => {
  document.querySelectorAll('[data-mdl-ref]').forEach(e => e.removeAttribute('data-mdl-ref'));
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, [role=button], [onclick], summary';
  const vis = e => { const r = e.getBoundingClientRect(); const st = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && st.visibility !== 'hidden' && st.display !== 'none' && st.opacity !== '0'; };
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const esc = s => s.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const els = [...document.querySelectorAll(sel)].filter(vis);
  const textCount = {};
  const label = e => clean(e.innerText || e.value || e.getAttribute('aria-label') || e.title || e.placeholder || e.alt || (e.querySelector('img') && e.querySelector('img').alt) || '').slice(0, 90);
  els.forEach(e => { const k = e.tagName + '|' + label(e); textCount[k] = (textCount[k] || 0) + 1; });
  const out = [];
  els.slice(0, maxEls).forEach((e, i) => {
    e.setAttribute('data-mdl-ref', String(i));
    const tag = e.tagName.toLowerCase(), t = label(e);
    let s = '';
    if (e.id && !/\d{3,}/.test(e.id) && document.querySelectorAll('#' + CSS.escape(e.id)).length === 1) s = '#' + CSS.escape(e.id);
    else if (e.name) s = `${tag}[name="${esc(e.name)}"]`;
    else if (t && textCount[e.tagName + '|' + t] === 1 && t.length < 60) s = `${tag}:has-text("${esc(t)}")`;
    else {
      const cls = [...e.classList].filter(c => !/\d{3,}/.test(c)).slice(0, 2).map(c => '.' + CSS.escape(c)).join('');
      const p = e.parentElement; const pc = p ? [...p.classList].slice(0, 1).map(c => '.' + CSS.escape(c)).join('') : '';
      s = (p ? p.tagName.toLowerCase() + pc + ' > ' : '') + tag + cls;
    }
    const href = e.href && !String(e.href).startsWith('javascript') ? e.href : (e.getAttribute('href') || '');
    out.push({ref: i, tag, text: t, href: href.slice(0, 160), type: e.type || '', sel: s,
               target: e.target || '', inForm: !!e.form});
  });
  const text = clean(document.body ? document.body.innerText : '').slice(0, 2500);
  return {url: location.href, title: document.title, elements: out, total: els.length, text,
          iframes: [...document.querySelectorAll('iframe')].filter(vis).map(f => f.src).filter(Boolean).slice(0, 5)};
}
"""


class BrowserSession:
    def __init__(self, headless: bool = True, channel: str = "", log: Callable[[str], None] = print,
                 keep_downloads: bool = False):
        self.headless = headless
        self.channel = channel
        self.log = log
        self.keep_downloads = keep_downloads  # let the browser finish downloads (fallback mode)
        self.found: list[Found] = []
        self.pages: list[Page] = []
        self.page: Page | None = None
        self._pw = None
        self.browser = None
        self.context = None
        self._found_event = asyncio.Event()
        self.pick_bias: dict | None = None
        self.last_candidates: list[dict] = []

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def start(self):
        self._pw = await async_playwright().start()
        kw = dict(headless=self.headless, proxy=proxy_from_env(),
                  args=["--disable-blink-features=AutomationControlled"])
        if self.channel:
            kw["channel"] = self.channel
        try:
            self.browser = await self._pw.chromium.launch(**kw)
        except PWError as e:
            if "Executable doesn't exist" not in str(e):
                raise
            await asyncio.to_thread(ensure_browser_installed, self.log)
            self.browser = await self._pw.chromium.launch(**kw)
        self.context = await self.browser.new_context(user_agent=UA, accept_downloads=True, locale="en-US",
                                                      viewport={"width": 1366, "height": 900})
        await self.context.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        self.context.on("page", self._attach)
        self.page = await self.context.new_page()
        self._attach(self.page)

    async def close(self):
        for obj in (self.context, self.browser):
            try:
                if obj:
                    await obj.close()
            except Exception:
                pass
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
        self._pw = None

    # ------------------------------------------------------------------ events
    def _attach(self, page: Page):
        if page in self.pages:
            return
        self.pages.append(page)
        page.on("download", lambda d: asyncio.ensure_future(self._on_download(page, d)))
        page.on("response", self._on_response)
        page.on("close", lambda p: self.pages.remove(p) if p in self.pages else None)

    async def _on_download(self, page: Page, d: Download):
        f = Found(url=d.url, kind="file", filename=d.suggested_filename, referer=page.url, via="download-event", download=d)
        self.found.append(f)
        self._found_event.set()
        if not self.keep_downloads:
            try:
                await d.cancel()  # we re-fetch with our own resumable downloader
            except Exception:
                pass

    def _on_response(self, resp: Response):
        try:
            url = resp.url
            if not url.startswith("http"):
                return
            h = resp.headers
            ct = (h.get("content-type") or "").lower()
            low = url.lower().split("?")[0]
            size = None
            cr = h.get("content-range")
            if cr and "/" in cr and cr.rsplit("/", 1)[1].isdigit():
                size = int(cr.rsplit("/", 1)[1])
            elif (h.get("content-length") or "").isdigit():
                size = int(h["content-length"])
            kind = None
            if "mpegurl" in ct or low.endswith(".m3u8"):
                kind = "hls"
            elif "dash+xml" in ct or low.endswith(".mpd"):
                kind = "dash"
            elif "mp2t" in ct or low.endswith(".ts"):
                return
            elif ct.startswith("video/") or (MEDIA_EXT.search(url) and ("octet-stream" in ct or "binary" in ct)):
                if size is not None and size < MIN_MEDIA_BYTES:
                    return
                kind = "media"
            if not kind or any(f.url == url for f in self.found):
                return
            ref = None
            try:
                ref = resp.request.headers.get("referer") or resp.frame.page.url
            except Exception:
                pass
            self.found.append(Found(url=url, kind=kind, size=size, referer=ref, via="network"))
            self._found_event.set()
        except Exception:
            pass

    def best_found(self) -> Found | None:
        if not self.found:
            return None
        order = {"file": 0, "media": 1, "hls": 2, "dash": 3}
        return sorted(self.found, key=lambda f: (order.get(f.kind, 9), -(f.size or 0)))[0]

    async def wait_for_found(self, seconds: float) -> Found | None:
        if self.found:
            return self.best_found()
        self._found_event.clear()
        try:
            await asyncio.wait_for(self._found_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass
        return self.best_found()

    # ------------------------------------------------------------------ helpers
    def resolve_selector(self, selector: str | None = None, ref: int | None = None) -> str:
        if ref is not None and str(ref).strip() != "":
            return f'[data-mdl-ref="{int(ref)}"]'
        if not selector:
            raise StepError("No selector or ref given")
        return selector

    async def _settle(self, page: Page, seconds: float = 3.0):
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=int(seconds * 1000))
        except Exception:
            pass
        await asyncio.sleep(0.8)

    async def _present(self, selector: str, timeout: float = 10) -> int:
        """Wait (up to `timeout` s) for `selector` to exist - pages often finish rendering after
        'domcontentloaded'. Returns how many elements match (0 if it never appeared)."""
        loc = self.page.locator(selector)
        try:
            await loc.first.wait_for(state="attached", timeout=int(timeout * 1000))
        except PWError:
            return 0
        return await loc.count()

    async def snapshot(self, max_elements: int = 140) -> dict:
        try:
            return await self.page.evaluate(SNAPSHOT_JS, max_elements)
        except PWError:
            await self._settle(self.page)
            return await self.page.evaluate(SNAPSHOT_JS, max_elements)

    async def observe_text(self, max_elements: int = 140) -> str:
        snap = await self.snapshot(max_elements)
        lines = [f"URL: {snap['url']}", f"TITLE: {snap['title']}",
                 f"TABS: {len(self.pages)} open (active #{self.pages.index(self.page) if self.page in self.pages else '?'})"]
        if snap.get("iframes"):
            lines.append("IFRAMES: " + ", ".join(snap["iframes"]))
        lines.append(f"INTERACTIVE ELEMENTS ({len(snap['elements'])} of {snap['total']} shown) - ref | tag | text | href | suggested selector:")
        for e in snap["elements"]:
            extra = f" type={e['type']}" if e["tag"] in ("input", "button") and e["type"] else ""
            tgt = " [opens new tab]" if e["target"] == "_blank" else ""
            lines.append(f"[{e['ref']}] {e['tag']}{extra} \"{e['text']}\" {e['href']}{tgt}  sel=`{e['sel']}`")
        lines.append("PAGE TEXT (truncated): " + snap["text"])
        return "\n".join(lines)

    async def screenshot_b64(self) -> str:
        png = await self.page.screenshot(type="jpeg", quality=55, full_page=False)
        return base64.b64encode(png).decode()

    # ------------------------------------------------------------------ actions
    async def goto(self, url: str) -> str:
        try:
            await self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except PWError as e:
            if "Download is starting" in str(e) or "net::ERR_ABORTED" in str(e):
                await asyncio.sleep(1)
                if self.found:
                    return f"Navigation triggered a download: {self.best_found().describe()}"
            raise StepError(f"goto failed: {e}") from e
        await self._settle(self.page)
        return f"Loaded {self.page.url}"

    async def click(self, selector: str, nth: int = 0, expect: str = "any", timeout: float = 15) -> str:
        page = self.page
        attempts = 3 if expect == "navigation" else 1
        msgs = []
        for attempt in range(attempts):
            loc = page.locator(selector)
            count = await self._present(selector)
            if count == 0:
                raise StepError(f"No element matches selector {selector!r} on {page.url}")
            target = loc.nth(min(nth, count - 1))
            before_url, before_pages, before_found = page.url, list(self.pages), len(self.found)
            try:
                await target.scroll_into_view_if_needed(timeout=5000)
            except Exception:
                pass
            try:
                await target.click(timeout=int(timeout * 1000))
            except PWError as e:
                try:  # overlays often intercept clicks; force it
                    await target.click(timeout=5000, force=True)
                except PWError:
                    raise StepError(f"Click on {selector!r} failed: {e}") from e
            await self._settle(page)
            new_pages = [p for p in self.pages if p not in before_pages]
            navigated = page.url != before_url
            got_found = len(self.found) > before_found
            if got_found:
                msgs.append(f"DOWNLOAD/MEDIA DETECTED: {self.best_found().describe()}")
                break
            if expect == "navigation" and not navigated and new_pages:
                for p in new_pages:  # pop-under ad intercepted the click: close it and retry
                    msgs.append(f"Closed popup ad tab {p.url}")
                    await p.close()
                continue
            if expect == "popup" and new_pages:
                self.page = new_pages[-1]
                await self._settle(self.page)
                msgs.append(f"Switched to new tab {self.page.url}")
                break
            if navigated:
                msgs.append(f"Navigated to {page.url}")
            if new_pages:
                msgs.append("New tab(s) opened: " + ", ".join(f"#{self.pages.index(p)} {p.url}" for p in new_pages if p in self.pages))
            if not navigated and not new_pages:
                msgs.append("Clicked; page URL unchanged (content may have changed).")
            break
        else:
            if expect == "navigation":
                raise StepError(f"Clicking {selector!r} never navigated (only ad popups)")
        return " ".join(msgs)

    async def follow(self, selector: str, nth: int = 0, attr: str = "href") -> str:
        loc = self.page.locator(selector)
        if await self._present(selector) == 0:
            raise StepError(f"No element matches {selector!r}")
        href = await loc.nth(nth).get_attribute(attr)
        if not href or href.startswith("javascript"):
            raise StepError(f"Element {selector!r} has no usable {attr}")
        return await self.goto(up.urljoin(self.page.url, href))

    async def fill(self, selector: str, text: str) -> str:
        loc = self.page.locator(selector)
        if await self._present(selector) == 0:
            raise StepError(f"No element matches {selector!r}")
        await loc.first.fill(text, timeout=10000)
        return f"Filled {selector!r}"

    async def press(self, key: str, selector: str | None = None) -> str:
        before = self.page.url
        if selector:
            await self.page.locator(selector).first.press(key)
        else:
            await self.page.keyboard.press(key)
        await self._settle(self.page)
        return f"Pressed {key}" + (f"; navigated to {self.page.url}" if self.page.url != before else "")

    async def pick(self, selector: str, query: str, prefer: str | None = None, avoid: str | None = None,
                   attr: str = "href") -> str:
        """Choose the element under `selector` whose text best matches the film title, and open it."""
        loc = self.page.locator(selector)
        await self._present(selector, timeout=8)
        items = await loc.evaluate_all(
            "(els, attr) => els.map((e, i) => ({i, text: (e.innerText || e.getAttribute('title') || '').replace(/\\s+/g,' ').trim(), href: e.getAttribute(attr) || (e.closest('a') && e.closest('a').getAttribute('href')) || ''}))",
            attr)
        items = [it for it in items if it["text"]]
        if not items:
            body = await self.page.inner_text("body")
            if NO_RESULTS.search(body[:5000]):
                raise NotFoundOnSite(f"The site's search returned no results for {query!r}")
            raise StepError(f"pick: no candidates match {selector!r} on {self.page.url}")
        if self.pick_bias:  # the user asked for a series / a specific season: overrides the recipe's film bias
            prefer, avoid = self.pick_bias.get("prefer"), self.pick_bias.get("avoid")
        scored = sorted(((match_score(query, it["text"], prefer, avoid), it) for it in items), key=lambda x: -x[0])
        self.last_candidates = [{"score": sc, "text": it["text"], "href": up.urljoin(self.page.url, it["href"]) if it["href"] else ""}
                                for sc, it in scored]
        best_score, best = scored[0]
        top = "; ".join(f"{s:.2f} '{it['text'][:60]}'" for s, it in scored[:5])
        if best_score < 0.6:
            raise NotFoundOnSite(f"No result on {self.page.url} matches {query!r}. Candidates: {top}")
        if best["href"] and not best["href"].startswith("javascript"):
            await self.goto(up.urljoin(self.page.url, best["href"]))
        else:
            await loc.nth(best["i"]).click()
            await self._settle(self.page)
        return f"Picked '{best['text'][:80]}' (score {best_score:.2f}) -> {self.page.url}. Ranking: {top}"

    async def list_episodes(self, selector: str, attr: str = "href") -> list:
        """Every element matching `selector` on a series page, as Episode objects (deduped, in page order)."""
        from .request import Episode, episode_numbers

        loc = self.page.locator(selector)
        items = await loc.evaluate_all(
            "(els, attr) => els.map(e => ({text: (e.innerText || e.getAttribute('title') || '').replace(/\\s+/g,' ').trim(),"
            " href: e.getAttribute(attr) || (e.closest('a') && e.closest('a').getAttribute('href')) || '',"
            " ctx: ((e.closest('section,article,li,tr,p,div') || e).innerText || '').replace(/\\s+/g,' ').trim().slice(0, 120)}))",
            attr)
        eps, seen = [], set()
        for it in items:
            href = it["href"]
            if not href or href.startswith("javascript") or href in seen:
                continue
            seen.add(href)
            absu = up.urljoin(self.page.url, href)
            season, number = episode_numbers(it["text"], up.unquote(absu), it["ctx"])
            eps.append(Episode(index=len(eps), label=it["text"] or f"Episode {len(eps) + 1}", href=absu, season=season,
                               number=number))
        # fall back to page order when the site doesn't label episodes
        if eps and sum(1 for e in eps if e.number) < len(eps) / 2:
            for e in eps:
                e.number = e.index + 1
        nums = [e.number for e in eps]
        if len(set(nums)) != len(nums):  # duplicates (e.g. 480p/720p links per episode): keep the first of each
            uniq, keep = set(), []
            for e in eps:
                if e.number not in uniq:
                    uniq.add(e.number)
                    keep.append(e)
            eps = keep
        return eps

    async def switch_tab(self, url_contains: str | None = None, index: int | None = None) -> str:
        pages = list(self.pages)
        target = None
        if url_contains:
            for p in reversed(pages):
                if url_contains.lower() in p.url.lower():
                    target = p
                    break
        elif index is not None and 0 <= int(index) < len(pages):
            target = pages[int(index)]
        if not target:
            raise StepError(f"No tab matching url_contains={url_contains!r} index={index}; tabs: {[p.url for p in pages]}")
        self.page = target
        await target.bring_to_front()
        await self._settle(target)
        return f"Active tab is now {target.url}"

    async def close_other_tabs(self) -> str:
        n = 0
        for p in list(self.pages):
            if p is not self.page:
                await p.close()
                n += 1
        return f"Closed {n} other tab(s)"

    async def wait_for(self, selector: str, timeout: float = 30) -> str:
        try:
            await self.page.locator(selector).first.wait_for(state="visible", timeout=int(timeout * 1000))
        except PWError as e:
            raise StepError(f"{selector!r} did not appear within {timeout}s") from e
        return f"{selector!r} is visible"

    async def scroll(self, direction: str = "down") -> str:
        await self.page.mouse.wheel(0, 900 if direction != "up" else -900)
        await asyncio.sleep(0.6)
        return f"Scrolled {direction}"

    async def cookie_header(self, url: str) -> str:
        cookies = await self.context.cookies([url])
        return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def now() -> float:
    return time.time()
