"""Understand what the user asked for: a film, or a series with season/episodes.

    "Mouse"                              → film (or series - we find out on the site)
    "Sacred Jewel S01E03"                → season 1, episode 3
    "Sacred Jewel s1 e2-5"               → season 1, episodes 2..5
    "Sacred Jewel season 2 episodes 1,3,5-7"
    "Sacred Jewel season 1 complete"     → season 1, all episodes
    "Mouse series" / "Mouse k-drama"     → wants the series, not a film of the same name
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_NUMS = r"\d{1,4}(?:\s*(?:-|to|–|,|and|&)\s*(?:e|ep|episode)?\s*\d{1,4})*"


def parse_numbers(spec: str) -> list[int]:
    out: list[int] = []
    spec = re.sub(r"\b(?:e|ep|episodes?)\s*", "", spec, flags=re.I)
    for part in re.split(r"\s*(?:,|and|&)\s*", spec):
        m = re.match(r"^\s*(\d+)\s*(?:-|to|–)\s*(\d+)\s*$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b and b - a < 500:
                out.extend(range(a, b + 1))
        elif part.strip().isdigit():
            out.append(int(part))
    return sorted(set(out))


@dataclass
class Request:
    raw: str
    title: str
    season: int | None = None
    episodes: list[int] | None = None  # None = not specified
    all_episodes: bool = False
    wants_series: bool = False
    year: int | None = None

    @property
    def is_series_request(self) -> bool:
        return self.wants_series or self.season is not None or self.episodes is not None or self.all_episodes

    def describe(self) -> str:
        if not self.is_series_request:
            return repr(self.title)
        bits = [repr(self.title)]
        if self.season is not None:
            bits.append(f"season {self.season}")
        if self.all_episodes:
            bits.append("all episodes")
        elif self.episodes:
            bits.append("episode(s) " + compact(self.episodes))
        elif not self.season:
            bits.append("(series)")
        return " ".join(bits)


def compact(nums: list[int]) -> str:
    """[1,2,3,5] → '1-3, 5'"""
    nums = sorted(set(nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


def parse_request(text: str) -> Request:
    raw = text.strip()
    t = " " + raw + " "
    req = Request(raw=raw, title=raw)

    # S01E03, S01E01-E05, S01E01-05, s1e2
    m = re.search(r"\bS(\d{1,2})\s*E(" + _NUMS + r")\b", t, re.I)
    if m:
        req.season = int(m.group(1))
        req.episodes = parse_numbers(m.group(2))
        t = t[:m.start()] + " " + t[m.end():]

    # season 2 / series 2 / s2
    m = re.search(r"\b(?:season|series)\s*(\d{1,2})\b|\bS(\d{1,2})\b", t, re.I)
    if m:
        req.season = int(m.group(1) or m.group(2))
        t = t[:m.start()] + " " + t[m.end():]

    # episodes 1-4,6 / ep 3 / e2-5
    m = re.search(r"\b(?:episodes?|eps?|e)\s*(" + _NUMS + r")\b", t, re.I)
    if m:
        req.episodes = parse_numbers(m.group(1))
        t = t[:m.start()] + " " + t[m.end():]

    if re.search(r"\b(complete|all episodes|full season|whole season|entire season|all eps)\b", t, re.I):
        req.all_episodes = True
        t = re.sub(r"\b(complete|all episodes|full season|whole season|entire season|all eps)\b", " ", t, flags=re.I)

    if re.search(r"\b(tv series|series|tv show|show|k-?drama|c-?drama|drama|anime)\b", t, re.I):
        req.wants_series = True
        t = re.sub(r"\b(tv series|series|tv show|show|k-?drama|c-?drama|korean drama|chinese drama|drama)\b", " ", t, flags=re.I)

    m = re.search(r"\(?\b(19\d\d|20\d\d)\b\)?", t)
    if m and not req.is_series_request:
        req.year = int(m.group(1))

    title = re.sub(r"[\s\-:|,]+$", "", re.sub(r"^[\s\-:|,]+", "", re.sub(r"\s+", " ", t))).strip()
    req.title = title or raw
    return req


# ------------------------------------------------------------------ episode labels on pages

SE_PAT = re.compile(r"\bS(\d{1,2})[\s._-]*E(\d{1,4})\b", re.I)
EP_PAT = re.compile(r"\b(?:episode|ep|e)[\s._-]*(\d{1,4})\b", re.I)
SEASON_PAT = re.compile(r"\b(?:S|Season\s*)(\d{1,2})\b", re.I)


def episode_numbers(*texts: str) -> tuple[int | None, int | None]:
    """(season, episode) parsed from link text / href / filename."""
    for txt in texts:
        if not txt:
            continue
        m = SE_PAT.search(txt)
        if m:
            return int(m.group(1)), int(m.group(2))
    for txt in texts:
        if not txt:
            continue
        m = EP_PAT.search(txt)
        if m:
            return None, int(m.group(1))
    return None, None


def season_of(text: str) -> int | None:
    m = SEASON_PAT.search(text or "")
    return int(m.group(1)) if m else None


@dataclass
class Episode:
    index: int
    label: str
    href: str
    season: int | None = None
    number: int | None = None

    def to_dict(self) -> dict:
        return {"index": self.index, "label": self.label, "href": self.href, "season": self.season, "number": self.number}


@dataclass
class SeasonOption:
    season: int | None
    label: str
    url: str
    current: bool = False

    def to_dict(self) -> dict:
        return {"season": self.season, "label": self.label, "url": self.url, "current": self.current}


@dataclass
class Selection:
    """What the user picked from an episode question."""
    episodes: list[int] = field(default_factory=list)  # episode *numbers*
    season_url: str | None = None  # switch to another season page and ask again
