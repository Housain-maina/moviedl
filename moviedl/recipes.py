"""Recipes: what the agent learned about a site, stored as a small JSON program
that is replayed deterministically - no LLM involved.

A recipe has these parts (all optional except what the site needs):
  search            - from nothing to the title's page (film or series season), given {query}
  download          - film page → the moment a download / video stream starts
  episodes          - {"selector": ...} on a series page: one element per episode (its href = that episode)
  episode_download  - steps run after opening one episode's link → its download starts

Step actions (each is a dict with "action" + args):
  goto         url                       navigate (templated)
  click        selector, nth?, expect?   expect: any|navigation|popup
  follow       selector, nth?, attr?     navigate to the element's href (avoids popups)
  fill         selector, text
  press        key, selector?
  pick         selector, query?, prefer?, avoid?   open the best-matching result for the film title
  wait         seconds
  wait_for     selector, timeout?
  switch_tab   url_contains | index
  close_other_tabs
  scroll       direction
  expect_download  timeout?              wait for the download / stream to start

Template variables usable in any string: {query} {query_url} {query_slug} {film_url} {base}
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse as up
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .browser import BrowserSession, Found, NotFoundOnSite, SearchStepError, StepError
from .config import RECIPES_DIR

ACTIONS: dict[str, tuple[set[str], set[str]]] = {  # action -> (required args, optional args)
    "goto": ({"url"}, set()),
    "click": ({"selector"}, {"nth", "expect", "timeout"}),
    "follow": ({"selector"}, {"nth", "attr"}),
    "fill": ({"selector", "text"}, set()),
    "press": ({"key"}, {"selector"}),
    "pick": ({"selector"}, {"query", "prefer", "avoid", "attr"}),
    "wait": ({"seconds"}, set()),
    "wait_for": ({"selector"}, {"timeout"}),
    "switch_tab": (set(), {"url_contains", "index"}),
    "close_other_tabs": (set(), set()),
    "scroll": (set(), {"direction"}),
    "expect_download": (set(), {"timeout"}),
}


def validate_episodes(ep) -> list[str]:
    if not ep:
        return []
    if not isinstance(ep, dict) or not isinstance(ep.get("selector"), str) or not ep["selector"].strip():
        return ['episodes must be an object like {"selector": "a:has-text(\\"Download Episode\\")"}']
    extra = set(ep) - {"selector", "attr", "note"}
    return [f"episodes: unknown fields {', '.join(sorted(extra))}"] if extra else []


def validate_recipe_parts(d: dict) -> list[str]:
    return (validate_steps(d.get("search", [])) + validate_steps(d.get("download", []))
            + validate_episodes(d.get("episodes")) + validate_steps(d.get("episode_download", [])))


def domain_of(url: str) -> str:
    if "://" not in url:
        url = "https://" + url
    host = (up.urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def validate_steps(steps: list) -> list[str]:
    errs = []
    if not isinstance(steps, list):
        return ["steps must be a list"]
    for i, s in enumerate(steps):
        if not isinstance(s, dict) or "action" not in s:
            errs.append(f"step {i + 1}: must be an object with 'action'")
            continue
        a = s["action"]
        if a not in ACTIONS:
            errs.append(f"step {i + 1}: unknown action {a!r} (allowed: {', '.join(ACTIONS)})")
            continue
        req, opt = ACTIONS[a]
        missing = req - s.keys()
        if missing:
            errs.append(f"step {i + 1} ({a}): missing {', '.join(sorted(missing))}")
        extra = set(s.keys()) - req - opt - {"action", "note"}
        if extra:
            errs.append(f"step {i + 1} ({a}): unknown fields {', '.join(sorted(extra))}")
    return errs


@dataclass
class Recipe:
    domain: str
    base_url: str
    search: list[dict] = field(default_factory=list)
    download: list[dict] = field(default_factory=list)
    episodes: dict = field(default_factory=dict)
    episode_download: list[dict] = field(default_factory=list)
    notes: str = ""
    aliases: list[str] = field(default_factory=list)
    sample_query: str = ""
    version: int = 0
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    learned_with: str = ""
    stats: dict = field(default_factory=lambda: {"success": 0, "fail": 0})

    @classmethod
    def from_dict(cls, d: dict) -> "Recipe":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def to_dict(self) -> dict:
        return asdict(self)


class RecipeStore:
    def __init__(self, root: Path = RECIPES_DIR):
        self.root = root
        (root / "history").mkdir(parents=True, exist_ok=True)

    def _path(self, domain: str) -> Path:
        return self.root / f"{re.sub(r'[^a-z0-9.-]', '_', domain)}.json"

    def all(self) -> list[Recipe]:
        out = []
        for p in sorted(self.root.glob("*.json")):
            try:
                out.append(Recipe.from_dict(json.loads(p.read_text("utf-8"))))
            except (OSError, ValueError, TypeError):
                continue
        return out

    def get(self, domain_or_url: str) -> Recipe | None:
        d = domain_of(domain_or_url)
        p = self._path(d)
        if p.exists():
            return Recipe.from_dict(json.loads(p.read_text("utf-8")))
        for r in self.all():
            if d in r.aliases:
                return r
        return None

    def save(self, r: Recipe, bump: bool = True) -> Recipe:
        if bump:
            r.version += 1
            r.updated = time.time()
        text = json.dumps(r.to_dict(), indent=2, ensure_ascii=False)
        self._path(r.domain).write_text(text, "utf-8")
        if bump:
            (self.root / "history" / f"{r.domain}.v{r.version}.json").write_text(text, "utf-8")
        return r

    def delete(self, domain: str) -> bool:
        p = self._path(domain_of(domain))
        if p.exists():
            p.unlink()
            return True
        return False

    def record(self, r: Recipe, ok: bool):
        r.stats["success" if ok else "fail"] = r.stats.get("success" if ok else "fail", 0) + 1
        self.save(r, bump=False)


# --------------------------------------------------------------------------- replay

def template_vars(base_url: str, query: str | None = None, film_url: str | None = None) -> dict:
    q = query or ""
    return {
        "query": q,
        "query_url": up.quote_plus(q),
        "query_slug": re.sub(r"[^a-z0-9]+", "-", q.lower()).strip("-"),
        "film_url": film_url or "",
        "base": base_url.rstrip("/"),
    }


def render(step: dict, vars: dict) -> dict:
    out = {}
    for k, v in step.items():
        if isinstance(v, str):
            for name, val in vars.items():
                v = v.replace("{" + name + "}", val)
        out[k] = v
    return out


async def run_step(session: BrowserSession, s: dict, vars: dict) -> str:
    a = s["action"]
    if a == "goto":
        return await session.goto(s["url"])
    if a == "click":
        return await session.click(s["selector"], int(s.get("nth", 0)), s.get("expect", "any"), float(s.get("timeout", 15)))
    if a == "follow":
        return await session.follow(s["selector"], int(s.get("nth", 0)), s.get("attr", "href"))
    if a == "fill":
        return await session.fill(s["selector"], s["text"])
    if a == "press":
        return await session.press(s["key"], s.get("selector"))
    if a == "pick":
        return await session.pick(s["selector"], s.get("query") or vars["query"], s.get("prefer"), s.get("avoid"), s.get("attr", "href"))
    if a == "wait":
        import asyncio
        await asyncio.sleep(min(float(s["seconds"]), 120))
        return f"Waited {s['seconds']}s"
    if a == "wait_for":
        return await session.wait_for(s["selector"], float(s.get("timeout", 30)))
    if a == "switch_tab":
        return await session.switch_tab(s.get("url_contains"), s.get("index"))
    if a == "close_other_tabs":
        return await session.close_other_tabs()
    if a == "scroll":
        return await session.scroll(s.get("direction", "down"))
    if a == "expect_download":
        f = await session.wait_for_found(float(s.get("timeout", 30)))
        if not f:
            raise StepError("expected a download to start but none did")
        return f"Download detected: {f.describe()}"
    raise StepError(f"unknown action {a}")


async def run_steps(session: BrowserSession, steps: list[dict], vars: dict, log: Callable[[str], None],
                    stop_on_found: bool = True) -> Found | None:
    for i, step in enumerate(steps):
        s = render(step, vars)
        args = ", ".join(f"{k}={v!r}" for k, v in s.items() if k not in ("action", "note"))
        log(f"  step {i + 1}/{len(steps)}: {s['action']}({args})")
        try:
            msg = await run_step(session, s, vars)
        except (StepError, NotFoundOnSite):
            raise
        except Exception as e:  # playwright errors etc.
            raise StepError(f"step {i + 1} ({s['action']}) crashed: {e}") from e
        log(f"    → {msg[:300]}")
        if stop_on_found and session.found:
            return session.best_found()
    return session.best_found()


def bias_for(req) -> dict | None:
    """When the user clearly wants a series / season, steer `pick` towards it (overriding a film bias)."""
    if req is None or not req.is_series_request:
        return None
    if req.season is not None:
        n = req.season
        return {"prefer": rf"\bS0*{n}\b|Season\s*0*{n}\b",
                "avoid": rf"\bS(?!0*{n}\b)\d{{1,2}}\b|Season\s*(?!0*{n}\b)\d+|\bMovie\b"}
    return {"prefer": r"\bS\d{1,2}\b|Season|Episode|Series|Drama|Complete", "avoid": r"\bMovie\b"}


SERIES_HINT = re.compile(r"\bS\d{1,2}\b|\bSeason\s*\d|\bEpisodes?\b|\bTV Series\b|\b(K|C)-?Drama\b|Korean Drama|Chinese Drama", re.I)


async def open_title(session: BrowserSession, recipe: Recipe, log: Callable[[str], None],
                     req=None, film_url: str | None = None) -> str:
    """Get to the title's own page (film or series season). Returns its URL.
    Raises NotFoundOnSite, or SearchStepError if the search recipe looks broken."""
    if film_url:
        await session.goto(film_url)
        return session.page.url
    if not recipe.search:
        raise SearchStepError("recipe has no search steps")
    vars = template_vars(recipe.base_url, req.title)
    session.pick_bias = bias_for(req)
    log(f"Searching {recipe.domain} for {req.describe()}")
    try:
        await run_steps(session, recipe.search, vars, log, stop_on_found=False)
    except NotFoundOnSite:
        raise
    except StepError as e:
        raise SearchStepError(str(e)) from e
    finally:
        session.pick_bias = None
    return session.page.url


async def page_is_series(session: BrowserSession, recipe: Recipe, req=None) -> tuple[bool, list]:
    """(is_series, episodes). Uses the recipe's episode selector when it has one."""
    eps = []
    if recipe.episodes:
        try:
            eps = await session.list_episodes(recipe.episodes["selector"], recipe.episodes.get("attr", "href"))
        except Exception:
            eps = []
        if len(eps) >= 2 or (eps and req is not None and req.is_series_request):
            return True, eps
        if eps and len(eps) == 1 and SERIES_HINT.search(await session.page.title()):
            return True, eps
        return False, []
    title = await session.page.title()
    return bool(SERIES_HINT.search(title)) or bool(req is not None and req.is_series_request), []


async def download_title(session: BrowserSession, recipe: Recipe, log: Callable[[str], None], query: str = "") -> Found:
    if not recipe.download:
        raise StepError("recipe has no download steps")
    vars = template_vars(recipe.base_url, query, session.page.url)
    log(f"Running download steps on {session.page.url}")
    found = await run_steps(session, recipe.download, vars, log)
    if not found:
        found = await session.wait_for_found(20)
    if not found:
        raise StepError("download steps finished but no download or video stream started")
    return found


async def download_episode(session: BrowserSession, recipe: Recipe, ep, log: Callable[[str], None],
                           series_url: str = "") -> Found:
    """Open one episode's link and run the episode_download steps until its file starts."""
    session.found.clear()
    vars = template_vars(recipe.base_url, "", series_url)
    log(f"Episode {ep.number}: {ep.href[:150]}")
    await session.goto(ep.href)
    found = session.best_found()
    if not found and recipe.episode_download:
        found = await run_steps(session, recipe.episode_download, vars, log)
    if not found:
        found = await session.wait_for_found(20)
    if not found:
        raise StepError(f"episode {ep.number}: no download started")
    return found


async def replay(session: BrowserSession, recipe: Recipe, log: Callable[[str], None],
                 query: str | None = None, film_url: str | None = None) -> Found:
    """Film path: search (or open the URL) then download."""
    from .request import parse_request

    await open_title(session, recipe, log, parse_request(query) if query else None, film_url)
    return await download_title(session, recipe, log, query or "")


async def search_is_healthy(recipe: Recipe, headless: bool, channel: str, log: Callable[[str], None]) -> bool:
    """Re-run the search part with the title it was verified with. If that still works,
    the recipe is fine and a failed search just means the film isn't on the site."""
    if not recipe.sample_query or not recipe.search:
        return False
    log(f"🩺 Health-checking the search recipe with its known-good title {recipe.sample_query!r}")
    async with BrowserSession(headless=headless, channel=channel, log=log) as s:
        try:
            await run_steps(s, recipe.search, template_vars(recipe.base_url, recipe.sample_query), lambda m: None,
                            stop_on_found=False)
            return True
        except Exception:
            return False
