"""Job orchestration: recipe replay first, AI learning only for the missing/broken part.

Films:   search → title page → download steps → fetch
Series:  search → season page → list episodes → ASK the user which ones (unless they said)
         → for each chosen episode: episode_download steps → fetch
"""
from __future__ import annotations

import asyncio
import re
import time
import traceback
import urllib.parse as up
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from .agent import AgentFailed, LearningAgent
from .browser import BrowserSession, Found, NotFoundOnSite, SearchStepError, StepError
from .config import Settings
from .downloader import Cancelled, NotAFile, download_ytdlp, fetch, safe_name, ytdlp_supports
from .recipes import (Recipe, RecipeStore, domain_of, download_episode, download_title, open_title, page_is_series,
                      search_is_healthy)
from .request import Episode, Request, SeasonOption, Selection, compact, parse_request, season_of

ANSWER_TIMEOUT = 3600  # seconds to wait for the user to pick episodes


class NeedsLearning(Exception):
    def __init__(self, reason: str, title_url: str | None = None, broken: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.title_url = title_url  # we reached the title page; only the download/episode part is missing
        self.broken = broken  # an existing part failed (vs. simply missing)


@dataclass
class Job:
    input: str
    site: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "queued"  # queued|resolving|learning|waiting|downloading|done|not_found|error|cancelled
    message: str = ""
    done_bytes: int = 0
    total_bytes: int | None = None
    speed: float = 0
    file: str | None = None
    files: list[str] = field(default_factory=list)
    source: str | None = None
    learned: bool = False
    question: dict | None = None  # set while status == "waiting"
    selection: list[int] | None = None  # remembered episode choice (survives a re-learn)
    created: float = field(default_factory=time.time)
    log: list[str] = field(default_factory=list)

    def public(self, with_log: bool = False) -> dict:
        d = asdict(self)
        d["log"] = self.log[-300:] if with_log else []
        return d


def is_url(text: str) -> bool:
    return bool(re.match(r"^https?://\S+$", text.strip(), re.I))


def site_base(url: str) -> str:
    u = up.urlparse(url if "://" in url else "https://" + url)
    return f"{u.scheme}://{u.netloc}/"


def season_options(candidates: list[dict], current_url: str) -> list[SeasonOption]:
    """Other seasons of the same show among the search results (score ≥ 0.6 = same title)."""
    opts, seen = [], set()
    for c in candidates:
        if c["score"] < 0.6 or not c["href"] or c["href"] in seen:
            continue
        seen.add(c["href"])
        opts.append(SeasonOption(season_of(c["text"]), c["text"][:100], c["href"], current=c["href"].rstrip("/") == current_url.rstrip("/")))
    opts = [o for o in opts if o.season is not None]  # films / unrelated results aren't seasons
    if len(opts) < 2 or not any(o.current for o in opts):
        return []
    return sorted(opts, key=lambda o: o.season)


def clean_title(t: str) -> str:
    t = re.sub(r"^\s*(download|watch)\s+", "", t or "", flags=re.I)
    t = re.split(r"\s+[-|–]\s+(?=[^-|–]*$)", t)[0] if " - " in t and t.lower().count("download") else t
    return t.strip()[:120]


def show_name(site_title: str, fallback: str = "") -> str:
    """Folder name for a series: the show's title without season/episode/status decorations.
    'Sacred Jewel S01 (Episode 6 Added) | Korean Drama' → 'Sacred Jewel'"""
    t = clean_title(site_title or "")
    t = re.split(r"\s+[|–]\s+|\s+-\s+(?=[^-]*$)", t)[0]          # drop "| Korean Drama", "- SiteName"
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)                    # (Episode 6 Added), (2023), [Complete]
    t = re.sub(r"\bS\d{1,2}(\s*E\d{1,4})?\b|\bSeason\s*\d+\b|\bEpisodes?\s*\d+([-–]\d+)?\b"
               r"|\b(complete|completed|added|tv series|k-?drama|c-?drama)\b", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" -_.:|,")
    if not t:
        t = fallback.strip()
        if t and t == t.lower():
            t = t.title()  # user typed 'sacred jewel' → 'Sacred Jewel'
    return t or "Series"


class JobManager:
    def __init__(self, get_settings: Callable[[], Settings], store: RecipeStore):
        self.get_settings = get_settings
        self.store = store
        self.jobs: dict[str, Job] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.cancels: dict[str, asyncio.Event] = {}
        self.answers: dict[str, asyncio.Future] = {}
        self.subscribers: set[asyncio.Queue] = set()
        self._sem: asyncio.Semaphore | None = None

    # ------------------------------------------------------------------ events
    def emit(self, event: dict):
        for q in list(self.subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def _update(self, job: Job, **kw):
        for k, v in kw.items():
            setattr(job, k, v)
        self.emit({"type": "job", "job": job.public()})

    def _logger(self, job: Job) -> Callable[[str], None]:
        def log(msg: str):
            line = time.strftime("%H:%M:%S ") + msg
            job.log.append(line)
            if len(job.log) > 2000:
                del job.log[:500]
            self.emit({"type": "log", "job_id": job.id, "line": line})
        return log

    # ------------------------------------------------------------------ api
    def submit(self, text: str, site: str | None = None) -> Job:
        job = Job(input=text.strip(), site=(site or None))
        self.jobs[job.id] = job
        self.cancels[job.id] = asyncio.Event()
        self.tasks[job.id] = asyncio.create_task(self._guarded(job))
        self.emit({"type": "job", "job": job.public()})
        return job

    def answer(self, job_id: str, data: dict) -> bool:
        """The user's reply to an episode question: {"episodes": [1,2]} | {"all": true} | {"season_url": "..."}"""
        fut = self.answers.get(job_id)
        job = self.jobs.get(job_id)
        if not fut or fut.done() or not job or not job.question:
            return False
        if data.get("season_url"):
            sel = Selection(season_url=str(data["season_url"]))
        elif data.get("all"):
            sel = Selection(episodes=[e["number"] for e in job.question["episodes"]])
        else:
            nums = data.get("episodes") or []
            if isinstance(nums, str):
                from .request import parse_numbers
                nums = parse_numbers(nums)
            sel = Selection(episodes=sorted({int(n) for n in nums}))
            if not sel.episodes:
                return False
        fut.set_result(sel)
        return True

    def cancel(self, job_id: str) -> bool:
        if job_id in self.cancels:
            self.cancels[job_id].set()
            t = self.tasks.get(job_id)
            if t and not t.done():
                t.cancel()
            return True
        return False

    def remove(self, job_id: str):
        self.cancel(job_id)
        self.jobs.pop(job_id, None)
        self.emit({"type": "removed", "job_id": job_id})

    async def _guarded(self, job: Job):
        if self._sem is None:
            self._sem = asyncio.Semaphore(max(1, self.get_settings().max_parallel_jobs))
        log = self._logger(job)
        async with self._sem:
            try:
                await self._run(job, log)
            except (asyncio.CancelledError, Cancelled):
                self._update(job, status="cancelled", message="Cancelled", question=None)
            except Exception as e:
                log("💥 " + "".join(traceback.format_exception_only(type(e), e)).strip())
                self._update(job, status="error", message=str(e)[:300], question=None)

    # ------------------------------------------------------------------ core
    async def _run(self, job: Job, log: Callable[[str], None]):
        s = self.get_settings()
        cancel = self.cancels[job.id]
        dest = Path(s.download_dir).expanduser()
        text = job.input

        if is_url(text) and ytdlp_supports(text):
            self._update(job, status="downloading", message="Supported by yt-dlp", source=domain_of(text))
            path = await download_ytdlp(text, dest, self._progress(job), cancel)
            self._update(job, status="done", file=str(path), files=[str(path)], message=f"Saved {path.name}")
            return

        if is_url(text):
            attempts = [(site_base(text), None, text)]
        else:
            req = parse_request(text)
            if req.is_series_request:
                log(f"📺 Understood: {req.describe()}")
            sites = [job.site] if job.site else list(s.catalog)
            if not sites:
                raise RuntimeError("Your catalogue is empty - add a site, or paste a film URL.")
            attempts = [(site, req, None) for site in sites]

        errors = []
        for site, req, film_url in attempts:
            if cancel.is_set():
                raise Cancelled()
            dom = domain_of(film_url or site)
            self._update(job, status="resolving", message=f"Looking on {dom}", source=dom)
            try:
                await self._do_site(job, s, site, req, film_url, dest, log, cancel)
                return
            except NotFoundOnSite as e:
                log(f"🔍 Not on {dom}: {e}")
                errors.append(f"{dom}: {str(e)[:160] if 'episode' in str(e).lower() or 'season' in str(e).lower() else 'not found'}")
            except (AgentFailed, StepError) as e:
                log(f"❌ {dom}: {e}")
                errors.append(f"{dom}: {str(e)[:160]}")

        all_missing = errors and all("not found" in e or "not available" in e for e in errors)
        self._update(job, status="not_found" if all_missing else "error",
                     message="; ".join(errors) or "No site could provide this title")

    async def _do_site(self, job: Job, s: Settings, site: str, req: Request | None, film_url: str | None,
                       dest: Path, log, cancel):
        recipe = self.store.get(film_url or site)
        for attempt in range(3):
            try:
                if recipe is None:
                    raise NeedsLearning("no recipe yet")
                await self._attempt(job, s, recipe, req, film_url, dest, log, cancel)
                self.store.record(recipe, True)
                return
            except NeedsLearning as nl:
                if attempt == 2:
                    raise AgentFailed(f"Still failing after re-learning: {nl.reason}")
                problem = s.llm_problem()
                if problem:
                    raise AgentFailed(f"{nl.reason}. Learning this needs an AI model, but {problem} - set one up in Settings.")
                if recipe and nl.broken:
                    self.store.record(recipe, False)
                dom = domain_of(film_url or site)
                if recipe is None:
                    log(f"🆕 No recipe for {dom} yet - learning the site with AI")
                else:
                    log(f"🧩 {nl.reason} - learning that part of {dom} with AI")
                self._update(job, status="learning", message=f"AI is learning {dom}", learned=True)
                agent = LearningAgent(s, self.store, log, cancel)
                recipe = await agent.learn(site_url=recipe.base_url if recipe else site_base(film_url or site), req=req,
                                           film_url=film_url, title_url=nl.title_url, existing=recipe, failure=nl.reason)
                log("🔁 Recipe learned - now running it deterministically")

    async def _attempt(self, job: Job, s: Settings, recipe: Recipe, req: Request | None, film_url: str | None,
                       dest: Path, log, cancel):
        log(f"📜 Using recipe v{recipe.version} for {recipe.domain}")
        session = BrowserSession(headless=s.headless, channel=s.browser_channel, log=log)
        await session.start()
        try:
            try:
                await open_title(session, recipe, log, req, film_url)
            except SearchStepError as e:
                if recipe.search and await search_is_healthy(recipe, s.headless, s.browser_channel, log):
                    raise NotFoundOnSite(f"search found nothing matching {req.title if req else ''!r}") from e
                raise NeedsLearning(f"search failed ({str(e)[:160]})" if recipe.search else "recipe has no search part",
                                    broken=bool(recipe.search))
            title_url = session.page.url
            candidates = list(session.last_candidates)
            is_series, eps = await page_is_series(session, recipe, req)
            title = req.title if req else ""

            if not is_series:
                if not recipe.download:
                    raise NeedsLearning("this title is a film but the recipe has no film download steps", title_url)
                async def film_once():
                    if session.page.url != title_url:
                        await session.goto(title_url)
                    return await download_title(session, recipe, log, title)
                try:
                    found = await self._with_retry(film_once, log)
                except StepError as e:
                    raise NeedsLearning(f"film download failed ({str(e)[:160]})", title_url, broken=True)
                log(f"🎯 Resolved: {found.describe()}")
                path = await self._fetch(job, s, session, found, dest, title or "film", log, cancel,
                                         redo=lambda ss: self._redo_film(ss, recipe, req, film_url, log))
                job.files.append(str(path))
                log(f"🎉 Saved to {path}")
                self._update(job, status="done", file=str(path), message=f"Saved {path.name}")
                return

            # ---------------- series
            if not recipe.episodes:
                raise NeedsLearning("this title is a series but the recipe doesn't know how to list episodes", title_url)
            if not eps:
                raise NeedsLearning("the episode selector found no episodes on the series page", title_url, broken=True)
            chosen, missing, series_url, show, page_season = await self._choose_episodes(
                job, session, recipe, req, eps, candidates, log)
            show_dir = dest / safe_name(show, "Series")  # each series gets its own folder; films stay together
            total = len(chosen)
            failures = []
            for i, ep in enumerate(chosen):
                if cancel.is_set():
                    raise Cancelled()
                label = f"S{ep.season:02d}E{ep.number:02d}" if ep.season and ep.number else f"Episode {ep.number}"
                self._update(job, status="downloading", message=f"{label} ({i + 1} of {total})", done_bytes=0, total_bytes=None)
                try:
                    found = await self._with_retry(lambda: download_episode(session, recipe, ep, log, series_url), log)
                except StepError as e:
                    if i == 0 and not job.files:
                        raise NeedsLearning(f"episode download failed ({str(e)[:160]})", series_url, broken=True)
                    log(f"⚠️  {label}: {e}")
                    failures.append(label)
                    continue
                name = f"{show} {label}"
                season = ep.season or page_season
                ep_dir = show_dir / f"Season {season:02d}" if season else show_dir
                path = await self._fetch(job, s, session, found, ep_dir, name, log, cancel,
                                         redo=lambda ss, ep=ep: download_episode(ss, recipe, ep, log, series_url))
                job.files.append(str(path))
                log(f"🎉 {label} saved to {path}")
            msg = f"Saved {len(job.files)} episode(s) to {show_dir}"
            if missing:
                msg += f" · not on site: episode {compact(missing)}"
            if failures:
                msg += f" · failed: {', '.join(failures)}"
            self._update(job, status="done" if job.files else "error", message=msg,
                         file=job.files[-1] if job.files else None)
        finally:
            await session.close()

    @staticmethod
    async def _with_retry(attempt: Callable[[], Awaitable[Found]], log) -> Found:
        """Sites and file hosts are flaky (slow pages, busy servers). Try twice before
        concluding that the recipe is broken - re-learning costs AI calls."""
        try:
            return await attempt()
        except StepError as e:
            log(f"↻ {str(e)[:150]} - retrying once")
            await asyncio.sleep(3)
            return await attempt()

    # ------------------------------------------------------------------ series helpers
    async def _choose_episodes(self, job: Job, session: BrowserSession, recipe: Recipe, req: Request | None,
                               eps: list[Episode], candidates: list[dict], log
                               ) -> tuple[list[Episode], list[int], str, str, int | None]:
        """Returns (chosen episodes, missing numbers, series page URL, show name, season of the page)."""
        note = ""
        while True:
            series_url = session.page.url
            page_title = await session.page.title()
            page_season = season_of(page_title) or next((e.season for e in eps if e.season), None)
            avail = {e.number: e for e in eps if e.number is not None}
            seasons = season_options(candidates, series_url)
            picked = next((c["text"] for c in candidates if c["href"].rstrip("/") == series_url.rstrip("/")), page_title)

            wrong_season = bool(req and req.season and page_season and page_season != req.season)
            if wrong_season and not note:
                have = ", ".join(str(o.season) for o in seasons if o.season) or str(page_season)
                note = f"Season {req.season} isn't on this site (found season {have}). Pick another season or episodes below."

            nums: list[int] | None = None
            if job.selection is not None:
                nums = job.selection  # answered before (e.g. we re-learned in between)
            elif req and not wrong_season and not note:
                if req.episodes:
                    nums = req.episodes
                elif req.all_episodes:
                    nums = sorted(avail)
            if nums is None:
                q = {"title": clean_title(picked) or (req.title if req else ""),
                     "season": page_season, "url": series_url, "note": note,
                     "episodes": [e.to_dict() for e in eps],
                     "seasons": [o.to_dict() for o in seasons],
                     "requested": compact(req.episodes) if req and req.episodes else ""}
                log(f"❓ Found {len(eps)} episode(s){f' in season {page_season}' if page_season else ''} - waiting for you to choose")
                sel = await self._ask(job, q)
                if sel.season_url:
                    log(f"↪️  Switching to {sel.season_url}")
                    await session.goto(sel.season_url)
                    eps = await session.list_episodes(recipe.episodes["selector"], recipe.episodes.get("attr", "href"))
                    if not eps:
                        raise NeedsLearning("the episode selector found no episodes on the other season's page",
                                            session.page.url, broken=True)
                    note = ""
                    req = None if req is None else Request(raw=req.raw, title=req.title, wants_series=True)
                    continue
                nums = sel.episodes
            chosen = [avail[n] for n in nums if n in avail]
            missing = [n for n in nums if n not in avail]
            if missing:
                log(f"⚠️  Episode(s) {compact(missing)} not on this page (available: {compact(sorted(avail))})")
            if not chosen:
                raise NotFoundOnSite(f"episode(s) {compact(missing)} not available - the site has {compact(sorted(avail))}")
            job.selection = nums
            log(f"📺 Downloading episode(s) {compact([e.number for e in chosen])}")
            return chosen, missing, series_url, show_name(picked, req.title if req else ""), page_season

    async def _ask(self, job: Job, question: dict) -> Selection:
        fut = asyncio.get_running_loop().create_future()
        self.answers[job.id] = fut
        self._update(job, status="waiting", question=question, message="Choose which episodes to download")
        try:
            return await asyncio.wait_for(fut, ANSWER_TIMEOUT)
        except asyncio.TimeoutError:
            raise Cancelled()
        finally:
            self.answers.pop(job.id, None)
            self._update(job, question=None, status="resolving", message="Got it")

    # ------------------------------------------------------------------ fetching
    def _progress(self, job: Job):
        def progress(done, total, speed):
            job.done_bytes, job.total_bytes, job.speed = done, total, speed
            self.emit({"type": "progress", "job_id": job.id, "done": done, "total": total, "speed": speed})
        return progress

    async def _redo_film(self, session: BrowserSession, recipe: Recipe, req, film_url, log) -> Found:
        await open_title(session, recipe, log, req, film_url)
        return await download_title(session, recipe, log, req.title if req else "")

    async def _fetch(self, job: Job, s: Settings, session: BrowserSession, found: Found, dest: Path, name: str,
                     log, cancel, redo: Callable[[BrowserSession], Awaitable[Found]]) -> Path:
        if job.status != "downloading":
            self._update(job, status="downloading", message=f"Downloading from {job.source}")
        try:
            return await fetch(found, session, dest, name, self._progress(job), cancel, log)
        except NotAFile as e:
            log(f"↩️  Direct fetch failed ({e}); letting the browser download it instead")
            async with BrowserSession(headless=s.headless, channel=s.browser_channel, log=log, keep_downloads=True) as bs:
                found = await redo(bs)
                return await fetch(found, bs, dest, name, self._progress(job), cancel, log)
