"""Live: a film-only recipe meets a series request; the real LLM must learn the episode part.

  python tests/test_live_series.py --provider deepseek --model deepseek-v4-pro --key-file .deepseek_key
"""
import argparse, asyncio, json, os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["MOVIEDL_HOME"] = tempfile.mkdtemp()
from pathlib import Path
from moviedl import jobs as jobs_mod
from moviedl.config import Settings
from moviedl.jobs import JobManager
from moviedl.recipes import Recipe, RecipeStore

ap = argparse.ArgumentParser()
ap.add_argument("--provider", required=True); ap.add_argument("--model", required=True); ap.add_argument("--key-file")
ap.add_argument("--request", default="Sacred Jewel S01E02"); ap.add_argument("--then", default="Sacred Jewel")
a = ap.parse_args()

# the film-only recipe DeepSeek learned in the first live test
RecipeStore().save(Recipe(domain="thenkiri.com", base_url="https://thenkiri.com/", sample_query="Mouse", learned_with="deepseek/deepseek-v4-pro",
    search=[{"action": "goto", "url": "https://thenkiri.com/?s={query_url}"},
            {"action": "pick", "selector": "h2.search-entry-title > a", "query": "{query}", "prefer": "Movie", "avoid": "Korean Drama|TV Series|Anime|Foreign"}],
    download=[{"action": "follow", "selector": 'a:has-text("Download Movie")'}, {"action": "click", "selector": "#downloadbtn"},
              {"action": "follow", "selector": 'a:has-text("Start download")'}, {"action": "expect_download", "timeout": 60}]))

got = []
async def fake_fetch(found, session, dest, title, progress, cancel, log):
    got.append(found.filename); log(f"(test) would save {found.filename}")
    return Path(os.devnull)
jobs_mod.fetch = fake_fetch

key = Path(a.key_file).read_text().strip() if a.key_file else ""
s = Settings(provider=a.provider, model=a.model, api_key=key, vision=False, catalog=["https://thenkiri.com/"])
mgr = JobManager(lambda: s, RecipeStore())
q = asyncio.Queue(); mgr.subscribers.add(q)

async def run(text, answer=None):
    got.clear(); t0 = time.time(); job = mgr.submit(text)
    while True:
        ev = await q.get()
        if ev["type"] == "log" and ev["job_id"] == job.id:
            print(ev["line"][:300], flush=True)
        elif ev["type"] == "job" and ev["job"]["id"] == job.id:
            j = ev["job"]
            if j["status"] == "waiting" and j["question"]:
                qq = j["question"]
                print(f"❓ ASKED: {qq['title']!r} season={qq['season']} episodes={[e['number'] for e in qq['episodes']]} note={qq['note']!r}")
                print(f"↳ answering {answer}"); mgr.answer(job.id, answer)
            elif j["status"] in ("done", "error", "not_found", "cancelled"):
                return j, time.time() - t0, list(got)

async def main():
    j, dt, files = await run(a.request, answer={"episodes": [2]})
    print(f"\n=== RUN 1 ({a.request}): {j['status']} learned={j['learned']} in {dt:.0f}s — {j['message']}\n    files: {files}")
    r = RecipeStore().get("thenkiri.com")
    print(json.dumps({k: getattr(r, k) for k in ("search", "download", "episodes", "episode_download")}, indent=1))
    if a.then:
        j2, dt2, files2 = await run(a.then, answer={"episodes": [5, 6]})
        print(f"\n=== RUN 2 ({a.then}): {j2['status']} learned={j2['learned']} in {dt2:.0f}s — {j2['message']}\n    files: {files2}")
asyncio.run(main())
