"""Series handling against thenkiri.com with a hand-written recipe (no LLM). File transfers are stubbed.

  python tests/test_series.py
"""
import asyncio, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["MOVIEDL_HOME"] = tempfile.mkdtemp()
from pathlib import Path
from moviedl import jobs as jobs_mod
from moviedl.config import Settings
from moviedl.jobs import JobManager
from moviedl.recipes import Recipe, RecipeStore

RecipeStore().save(Recipe(domain="thenkiri.com", base_url="https://thenkiri.com/", sample_query="Mouse",
    search=[{"action": "goto", "url": "{base}/?s={query_url}"},
            {"action": "pick", "selector": "h2.search-entry-title > a", "prefer": "Movie", "avoid": "Korean Drama|TV Series"}],
    download=[{"action": "follow", "selector": 'a:has-text("Download Movie")'}, {"action": "click", "selector": "#downloadbtn"},
              {"action": "follow", "selector": 'a:has-text("Start download")'}],
    episodes={"selector": 'a:has-text("Download Episode")'},
    episode_download=[{"action": "click", "selector": "#downloadbtn"}, {"action": "follow", "selector": 'a:has-text("Start download")'}]))

fetched, folders = [], []
async def fake_fetch(found, session, dest, title, progress, cancel, log):
    fetched.append(found.filename); folders.append(Path(dest)); log(f"(test) would save {found.filename} into {dest}")
    return Path(os.devnull)
DL = Path(Settings().download_dir).expanduser()
jobs_mod.fetch = fake_fetch

s = Settings(provider="ollama", model="", catalog=["https://thenkiri.com/"])  # no usable model: must never need the AI
mgr = JobManager(lambda: s, RecipeStore())
q = asyncio.Queue(); mgr.subscribers.add(q)

async def run(text, answers=()):
    answers = list(answers); asked = []
    fetched.clear(); folders.clear(); job = mgr.submit(text)
    while True:
        ev = await q.get()
        if ev["type"] == "log" and ev["job_id"] == job.id:
            print("   ", ev["line"][9:200])
        elif ev["type"] == "job" and ev["job"]["id"] == job.id:
            j = ev["job"]
            if j["status"] == "waiting" and j["question"]:
                qq = j["question"]; asked.append(qq)
                print(f"   ❓ ASKED: title={qq['title']!r} season={qq['season']} episodes={[e['number'] for e in qq['episodes']]} "
                      f"seasons={[o['season'] for o in qq['seasons']]} note={qq['note']!r}")
                a = answers.pop(0); print(f"   ↳ answering {a}"); mgr.answer(job.id, a)
            elif j["status"] in ("done", "error", "not_found", "cancelled"):
                return j, asked, list(fetched), list(folders)

async def main():
    print("== 1. explicit episodes: 'Sacred Jewel S01E02-03' ==")
    j, asked, got, dirs = await run("Sacred Jewel S01E02-03")
    print("RESULT:", j["status"], j["message"], got); assert j["status"] == "done" and not asked and len(got) == 2 and "S01E02" in got[0] and "S01E03" in got[1]
    print("FOLDERS:", dirs); assert dirs == [DL / "Sacred Jewel" / "Season 01"] * 2, dirs

    print("== 2. name only: 'Sacred Jewel' -> must ASK ==")
    j, asked, got, dirs = await run("Sacred Jewel", answers=[{"episodes": [1, 4]}])
    print("RESULT:", j["status"], j["message"], got); assert asked and j["status"] == "done" and [("S01E01" in got[0]), ("S01E04" in got[1])] == [True, True]

    print("== 3. season the site doesn't have: 'Sacred Jewel season 5 episode 1' -> asks with a note ==")
    j, asked, got, dirs = await run("Sacred Jewel season 5 episode 1", answers=[{"episodes": [6]}])
    print("RESULT:", j["status"], j["message"], got); assert asked and "isn't on this site" in asked[0]["note"] and "S01E06" in got[0]

    print("== 4. episodes beyond what's out: 'Sacred Jewel S01E05-09' -> gets 5-6, reports the rest ==")
    j, asked, got, dirs = await run("Sacred Jewel S01E05-09")
    print("RESULT:", j["status"], j["message"], got); assert j["status"] == "done" and len(got) == 2 and "not on site" in j["message"]

    print("== 5. a film still behaves like a film: 'Mouse' ==")
    j, asked, got, dirs = await run("Mouse")
    print("RESULT:", j["status"], j["message"], got); assert j["status"] == "done" and not asked and "S01" not in got[0]
    print("FOLDERS:", dirs); assert dirs == [DL], "films must stay together in the download folder"

    print("== 6. 'Mouse series' -> the K-drama, not the film ==")
    j, asked, got, dirs = await run("Mouse series", answers=[{"episodes": [1]}])
    print("RESULT:", j["status"], j["message"], got); assert asked and j["status"] == "done" and "E01" in got[0]
    assert all(o["season"] is not None for o in asked[0]["seasons"]), "a film was offered as a season"
    print("FOLDERS:", dirs); assert dirs == [DL / "Mouse"], dirs  # no season number on that page → show folder only
    print("\nALL SERIES ASSERTIONS PASSED")

asyncio.run(main())
