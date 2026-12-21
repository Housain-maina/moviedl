"""The learning agent: an LLM drives a real browser to work out how a site
delivers films (and series episodes), then writes a recipe that is verified by
replaying it in a fresh browser before it is saved."""
from __future__ import annotations

import asyncio
import json
import re
import urllib.parse as up
from typing import Callable

from .browser import BrowserSession, NotFoundOnSite, StepError
from .config import Settings
from .llm import LLMError, ToolCall, ToolResult, ToolSpec, make_conversation
from .recipes import (ACTIONS, Recipe, RecipeStore, domain_of, download_episode, download_title, open_title,
                      page_is_series, run_steps, template_vars, validate_recipe_parts)
from .request import Request, parse_request


class AgentFailed(Exception):
    pass


SYSTEM_PROMPT = """You are the site-learning module of MovieDL, a personal film & series downloader.
You control a real Chromium browser through tools. Your job: work out how THIS website delivers files,
then write a reusable, deterministic RECIPE so that next time no AI is needed.

How it works
- Each action tool returns what happened (navigation, new tabs, detected downloads). Call `observe`
  to see the current page: a numbered list of interactive elements with a suggested CSS/Playwright
  selector for each, plus page text. You can act on an element by `ref` (its number) while exploring.
- The browser automatically detects when a file download starts or a large video / HLS (.m3u8) stream
  loads. When a tool result says "DOWNLOAD/MEDIA DETECTED", exploration is finished: call `save_recipe`.
- `save_recipe` replays your recipe in a FRESH browser. If the replay fails you get the log back; fix the
  recipe and call it again.

Recipe parts
- search: from nothing to the title's own page. Prefer `goto` with a search URL template, then `pick`
  with a selector matching ALL result title links - pick chooses the one best matching the title.
  Use `prefer`/`avoid` regexes to favour films over TV series (the app overrides them when the user
  asks for a series).
- download: FILM page → the download starts.
- episodes + episode_download: for SERIES pages (a season page listing several episodes).
  `episodes` is {"selector": "..."} matching one link per episode on a season page (e.g.
  `a:has-text("Download Episode")`); its href must lead to that episode. `episode_download` is the list
  of steps to run AFTER opening ONE episode's link, ending when that episode's download starts.
  Use `list_episodes` to test your episode selector. Do NOT download several episodes: the app will
  ask the user which episodes they want and run episode_download for each of them.
- If a site has both films and series, a recipe may have all four parts.

Writing a good recipe (most important)
- The recipe must work for ANY title on the site, not just this one. Never put title-specific URLs, slugs
  or names in selectors. Use the site's structure: search URL templates like "https://site/?s={query_url}",
  result selectors like "h2.entry-title a", and button texts like `a:has-text("Download")` or `#downloadbtn`.
- Recipe selectors are Playwright selectors: CSS, `tag:has-text("text")`, `text="exact"`, `>> nth=0`.
  Never use `[data-mdl-ref=...]` (refs only exist during exploration).
- Prefer `follow` (opens the link's href in the same tab) over `click` for plain links - it sidesteps
  pop-up ads. Use `click` with expect="navigation" for buttons that ad scripts intercept, `wait` for
  countdown timers, and `expect_download` as the last step when the download starts after a delay.
- Template variables: {query} {query_url} {query_slug} {film_url} {base}.
- Allowed step actions and their args:
{actions}

Rules
- Ignore and close ads, pop-ups, "allow notifications", fake "play" buttons and anything that wants
  software installed. Never enter personal data, sign up, log in, or pay.
- If you meet a CAPTCHA you cannot pass, or the site requires an account/payment, call `give_up`.
- Pick the {quality} version when there are choices; prefer a single complete file per film/episode.
- Be efficient: don't re-observe unnecessarily. Think briefly, act.
"""


def _actions_doc() -> str:
    return "\n".join(f"  - {a}: required {sorted(r) or '-'}, optional {sorted(o) or '-'}" for a, (r, o) in ACTIONS.items())


def find_hardcoded(steps: list[dict], specifics: list[str | None]) -> list[str]:
    """Find step values that contain this particular title's name or URL (raw, before templating)."""
    needles = set()
    for sp in specifics:
        if not sp or len(sp.strip()) < 3:
            continue
        sp = sp.strip().lower()
        needles.add(sp)
        if sp.startswith("http"):
            path = up.urlparse(sp).path.strip("/")
            if len(path) > 3:
                needles.add(path)  # the title page slug
        else:
            needles.add(up.quote_plus(sp))
            for joiner in ("-", "."):
                slug = re.sub(r"[^a-z0-9]+", joiner, sp).strip(joiner)
                if len(slug) > 3 and joiner in slug:
                    needles.add(slug)
    out = []
    for i, st in enumerate(steps):
        for k, v in st.items():
            if k in ("action", "note") or not isinstance(v, str):
                continue
            low = v.lower()
            for n in needles:
                # whole-word match so a title like "Mouse" doesn't flag "mousedown"
                if re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", low):
                    out.append(f"step {i + 1} ({st.get('action')}): {k}={v!r} contains {n!r}")
                    break
    return out


def _p(**props) -> dict:
    req = [k for k, v in props.items() if not v.pop("optional", False)]
    return {"type": "object", "properties": props, "required": req}


SEL = {"type": "string", "description": "Playwright/CSS selector", "optional": True}
REF = {"type": "integer", "description": "element ref number from the latest observation", "optional": True}
STEP_LIST = {"type": "array", "items": {"type": "object"}, "description": "list of step objects {action, ...args}"}


def tool_specs(vision: bool) -> list[ToolSpec]:
    t = [
        ToolSpec("observe", "Describe the current page: URL, interactive elements with refs and suggested selectors, page text.", _p()),
        ToolSpec("goto", "Navigate the current tab to a URL.", _p(url={"type": "string"})),
        ToolSpec("click", "Click an element (by ref or selector). expect='navigation' auto-closes ad pop-ups that hijack the click and retries; expect='popup' switches to the tab it opens.",
                 _p(ref=dict(REF), selector=dict(SEL), expect={"type": "string", "enum": ["any", "navigation", "popup"], "optional": True})),
        ToolSpec("follow", "Open an element's href in the current tab (by ref or selector). Avoids pop-up ads.", _p(ref=dict(REF), selector=dict(SEL))),
        ToolSpec("fill", "Type text into an input.", _p(ref=dict(REF), selector=dict(SEL), text={"type": "string"})),
        ToolSpec("press", "Press a key, e.g. Enter.", _p(key={"type": "string"}, ref=dict(REF), selector=dict(SEL))),
        ToolSpec("pick", "From all elements matching selector (e.g. every search-result title link), open the one best matching the title.",
                 _p(selector={"type": "string"}, query={"type": "string", "optional": True},
                    prefer={"type": "string", "description": "regex boosting matches", "optional": True},
                    avoid={"type": "string", "description": "regex penalising matches", "optional": True})),
        ToolSpec("list_episodes", "On a series/season page: list the episodes that an episode-link selector finds (as the app would see them).",
                 _p(selector={"type": "string"})),
        ToolSpec("switch_tab", "Make another tab active, by index or URL substring.", _p(index={"type": "integer", "optional": True}, url_contains={"type": "string", "optional": True})),
        ToolSpec("close_other_tabs", "Close every tab except the active one.", _p()),
        ToolSpec("wait", "Wait (e.g. for a countdown). Max 60s.", _p(seconds={"type": "number"})),
        ToolSpec("scroll", "Scroll the page.", _p(direction={"type": "string", "enum": ["down", "up"], "optional": True})),
        ToolSpec("save_recipe", "Save the finished recipe (only the parts you learned; others are kept). It is verified by a replay in a fresh browser before being stored.",
                 _p(search=dict(STEP_LIST, optional=True), download=dict(STEP_LIST, optional=True),
                    episodes={"type": "object", "description": '{"selector": "..."} - one link per episode on a season page', "optional": True},
                    episode_download=dict(STEP_LIST, optional=True),
                    sample_query={"type": "string", "description": "the title used to test the search part", "optional": True},
                    notes={"type": "string", "description": "short notes on how the site works", "optional": True})),
        ToolSpec("give_up", "Stop: the site cannot be automated (CAPTCHA, login, paywall, no download option).", _p(reason={"type": "string"})),
    ]
    if vision:
        t.insert(1, ToolSpec("screenshot", "Take a screenshot of the visible page (for when the element list is not enough).", _p()))
    return t


class LearningAgent:
    def __init__(self, settings: Settings, store: RecipeStore, log: Callable[[str], None],
                 cancel: asyncio.Event | None = None):
        self.s = settings
        self.store = store
        self.log = log
        self.cancel = cancel or asyncio.Event()
        self.session: BrowserSession | None = None
        self.result: Recipe | None = None
        self.save_attempts = 0
        self.usage = {"calls": 0, "in": 0, "out": 0}

    async def learn(self, site_url: str, req: Request | None = None, film_url: str | None = None,
                    title_url: str | None = None, existing: Recipe | None = None, failure: str | None = None) -> Recipe:
        """Learn whatever the site's recipe is missing. Returns the verified, saved recipe.

        site_url  - the site's base URL
        req       - what the user asked for (searching by name)
        film_url  - the user pasted a title page URL
        title_url - we already reached the title's page (search works); only the download/episode part is missing
        """
        self.base_url = site_url if "://" in site_url else "https://" + site_url
        self.domain = domain_of(film_url or title_url or site_url)
        self.existing = existing
        self.req = req
        self.query = req.title if req else None
        self.film_url = film_url
        self.title_url = film_url or title_url
        self.need_search = not self.title_url

        system = SYSTEM_PROMPT.replace("{actions}", _actions_doc()).replace("{quality}", self.s.quality_preference)
        conv = make_conversation(self.s, system, tool_specs(self.s.vision))
        self.session = BrowserSession(headless=self.s.headless, channel=self.s.browser_channel, log=self.log)
        await self.session.start()
        try:
            await self.session.goto(self.title_url or self.base_url)
            obs = await self.session.observe_text()
            task = [f"Site: {self.base_url} (domain {self.domain})"]
            want = req.describe() if req else "the title at this URL"
            if self.need_search:
                task.append(f"The user wants {want}. The browser is on the home page. Learn the SEARCH part (→ the title's "
                            "page) and then, depending on what that page is, the DOWNLOAD part (film) or the EPISODES + "
                            "EPISODE_DOWNLOAD parts (series season page).")
            else:
                task.append(f"The user wants {want}. The browser is already on the title's page: {self.title_url} . "
                            "Search is NOT needed. Learn the DOWNLOAD part if this is a film page, or the EPISODES + "
                            "EPISODE_DOWNLOAD parts if it is a series/season page listing episodes.")
            if req and req.is_series_request:
                task.append("The user asked for a SERIES. Do not download every episode - learn how to list episodes "
                            "and how to download ONE episode; the app asks the user which episodes to fetch.")
            if existing and (existing.search or existing.download or existing.episodes):
                parts = {k: getattr(existing, k) for k in ("search", "download", "episodes", "episode_download") if getattr(existing, k)}
                task.append("Existing recipe for this site (keep what works; only fix/add what is needed):\n" + json.dumps(parts)
                            + (f"\nIt failed with: {failure}" if failure else ""))
            task.append("Current page:\n" + obs)
            self.log(f"🧠 Learning {self.domain} with {self.s.provider}/{self.s.model}")
            turn = await conv.send(user_text="\n\n".join(task))
            self._count(turn)
            nudges = 0
            for _ in range(self.s.max_agent_steps):
                if self.cancel.is_set():
                    raise asyncio.CancelledError()
                if turn.text.strip():
                    self.log(f"🤖 {turn.text.strip()[:400]}")
                if turn.stop == "refusal":
                    raise AgentFailed(f"The model declined to continue: {turn.text[-300:]}")
                if not turn.tool_calls:
                    nudges += 1
                    if nudges > 3:
                        raise AgentFailed("The model stopped calling tools without saving a recipe.")
                    turn = await conv.send(user_text="Continue by calling a tool. When a download has been detected call "
                                                     "save_recipe; if the site cannot be automated call give_up.")
                    self._count(turn)
                    continue
                nudges = 0
                results = []
                for call in turn.tool_calls:
                    results.append(await self._exec(call))
                    if self.result:
                        self.log(f"📊 LLM usage: {self.usage['calls']} calls, {self.usage['in']:,} input / "
                                 f"{self.usage['out']:,} output tokens")
                        return self.result
                turn = await conv.send(tool_results=results)
                self._count(turn)
            raise AgentFailed(f"Gave up after {self.s.max_agent_steps} steps without a working recipe.")
        except LLMError as e:
            raise AgentFailed(str(e)) from e
        finally:
            await conv.aclose()
            await self.session.close()

    def _count(self, t):
        self.usage["calls"] += 1
        self.usage["in"] += t.usage.get("in") or 0
        self.usage["out"] += t.usage.get("out") or 0

    # ------------------------------------------------------------------ tools
    async def _exec(self, call: ToolCall) -> ToolResult:
        a, args = call.name, call.args or {}
        brief = json.dumps({k: v for k, v in args.items() if k not in ("search", "download", "episode_download")})[:200]
        self.log(f"🔧 {a} {brief}")
        sess = self.session
        try:
            if "__invalid_json__" in args:
                raise StepError("Your tool arguments were not valid JSON.")
            sel = None
            if a in ("click", "follow", "fill", "press") and (args.get("ref") is not None or args.get("selector")):
                sel = sess.resolve_selector(args.get("selector"), args.get("ref"))
            image = None
            changes_page = True
            if a == "observe":
                return ToolResult(call.id, a, await sess.observe_text())
            elif a == "screenshot":
                image = await sess.screenshot_b64()
                out = "Screenshot attached."
                changes_page = False
            elif a == "goto":
                out = await sess.goto(args["url"])
            elif a == "click":
                if not sel:
                    raise StepError("click needs ref or selector")
                out = await sess.click(sel, expect=args.get("expect", "any"))
            elif a == "follow":
                if not sel:
                    raise StepError("follow needs ref or selector")
                out = await sess.follow(sel)
            elif a == "fill":
                out = await sess.fill(sel, args.get("text", ""))
                changes_page = False
            elif a == "press":
                out = await sess.press(args.get("key", "Enter"), sel)
            elif a == "pick":
                out = await sess.pick(args["selector"], args.get("query") or self.query or "", args.get("prefer"), args.get("avoid"))
            elif a == "list_episodes":
                eps = await sess.list_episodes(args["selector"])
                out = (f"{len(eps)} episode link(s) found:\n" + "\n".join(
                    f"  #{e.number} (season {e.season or '?'}) '{e.label[:50]}' -> {e.href[:140]}" for e in eps[:60])
                       if eps else "No episode links match that selector.")
                changes_page = False
            elif a == "switch_tab":
                out = await sess.switch_tab(args.get("url_contains"), args.get("index"))
            elif a == "close_other_tabs":
                out = await sess.close_other_tabs()
                changes_page = False
            elif a == "wait":
                secs = min(float(args.get("seconds", 3)), 60)
                f = await sess.wait_for_found(secs)
                out = f"Waited {secs}s." + (f" DOWNLOAD/MEDIA DETECTED: {f.describe()}" if f else "")
            elif a == "scroll":
                out = await sess.scroll(args.get("direction", "down"))
            elif a == "save_recipe":
                return await self._save_recipe(call, args)
            elif a == "give_up":
                raise AgentFailed(f"Agent gave up: {args.get('reason', '')}")
            else:
                return ToolResult(call.id, a, f"Unknown tool {a}", is_error=True)

            if sess.found:
                out += ("\n\n✅ A download/stream has been detected: " + sess.best_found().describe() +
                        "\nNow call save_recipe with the generalised steps that led here.")
            elif changes_page:
                out += "\n\n" + await sess.observe_text()
            return ToolResult(call.id, a, out, image_b64=image)
        except (StepError, NotFoundOnSite, KeyError, ValueError) as e:
            return ToolResult(call.id, a, f"ERROR: {e}", is_error=True)
        except AgentFailed:
            raise
        except Exception as e:  # playwright error, timeouts...
            return ToolResult(call.id, a, f"ERROR: {type(e).__name__}: {str(e)[:400]}", is_error=True)

    async def _save_recipe(self, call: ToolCall, args: dict) -> ToolResult:
        def err(msg: str) -> ToolResult:
            return ToolResult(call.id, "save_recipe", msg, is_error=True)

        self.save_attempts += 1
        base = self.existing or Recipe(domain=self.domain, base_url=self.base_url)
        parts = {k: args.get(k) or getattr(base, k) for k in ("search", "download", "episodes", "episode_download")}
        errs = validate_recipe_parts(parts)
        if self.need_search and not parts["search"]:
            errs.append("search steps are required (the app must find titles by name on this site)")
        if not parts["download"] and not parts["episodes"]:
            errs.append("provide download steps (films) and/or episodes + episode_download (series)")
        if errs:
            return err("Recipe invalid:\n" + "\n".join(errs))
        all_steps = parts["search"] + parts["download"] + parts["episode_download"] + ([parts["episodes"]] if parts["episodes"] else [])
        if any("data-mdl-ref" in json.dumps(s) for s in all_steps):
            return err("Recipe uses [data-mdl-ref] selectors, which only exist while exploring. Use real CSS/text selectors.")
        leaks = find_hardcoded(all_steps, [self.query, args.get("sample_query"), self.title_url])
        if leaks:
            return err("Recipe hard-codes this specific title, so it would not work for other titles:\n" + "\n".join(leaks)
                       + "\nUse {query}, {query_url}, {query_slug} or {film_url} instead.")
        sample = args.get("sample_query") or self.query or base.sample_query
        candidate = Recipe.from_dict({**base.to_dict(), **parts, "notes": args.get("notes") or base.notes,
                                      "sample_query": sample or "", "learned_with": f"{self.s.provider}/{self.s.model}"})

        # Verify in a fresh browser - this is what makes the recipe trustworthy.
        logs: list[str] = []

        def vlog(m: str):
            logs.append(m)
            self.log("   [verify] " + m)

        self.log("🧪 Verifying recipe in a fresh browser…")
        try:
            async with BrowserSession(headless=self.s.headless, channel=self.s.browser_channel, log=vlog) as vs:
                if self.need_search:
                    await open_title(vs, candidate, vlog, self.req or parse_request(sample or ""))
                else:
                    await vs.goto(self.title_url)
                is_series, eps = await page_is_series(vs, candidate, self.req)
                if is_series:
                    if not candidate.episodes:
                        raise StepError("The title's page is a SERIES page. Provide `episodes` (selector for one link per "
                                        "episode) and `episode_download` (steps after opening one episode's link).")
                    if not eps:
                        raise StepError(f"episodes selector {candidate.episodes['selector']!r} found no episode links on {vs.page.url}")
                    vlog(f"series page with {len(eps)} episode(s); testing episode {eps[0].number}")
                    found = await download_episode(vs, candidate, eps[0], vlog, vs.page.url)
                else:
                    found = await download_title(vs, candidate, vlog, self.query or "")
                vlog(f"✅ {found.describe()}")
            if self.film_url and parts["search"] and sample and parts["search"] != (self.existing.search if self.existing else None):
                async with BrowserSession(headless=self.s.headless, channel=self.s.browser_channel, log=vlog) as ss:
                    try:
                        await run_steps(ss, parts["search"], template_vars(candidate.base_url, sample), vlog, stop_on_found=False)
                        vlog(f"search part OK → {ss.page.url}")
                    except Exception as e:
                        vlog(f"search part failed ({e}); not saving it")
                        candidate.search = self.existing.search if self.existing else []
        except Exception as e:
            msg = f"Verification replay FAILED ({type(e).__name__}): {e}\nReplay log:\n" + "\n".join(logs[-25:])
            if self.save_attempts >= 4:
                raise AgentFailed("Could not produce a recipe that survives replay.\n" + msg)
            return err(msg + "\nFix the recipe (or explore more) and call save_recipe again.")

        self.store.save(candidate)
        self.log(f"💾 Recipe for {candidate.domain} saved (v{candidate.version}).")
        self.result = candidate
        return ToolResult(call.id, "save_recipe", "Recipe verified and saved.")
