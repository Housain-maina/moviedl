"""Live test against a real LLM provider. Learns a site from scratch, then replays.

  python tests/test_live.py --provider deepseek --model deepseek-v4-pro --key-file .deepseek_key \
         --site https://thenkiri.com/ --film "Mouse" --film2 "The Cat in the Hat"

The final file transfer is stubbed: it stops once the real download link is resolved.
"""
import argparse, asyncio, os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MOVIEDL_HOME", tempfile.mkdtemp())
from pathlib import Path
from moviedl import jobs as jobs_mod
from moviedl.config import Settings
from moviedl.jobs import JobManager
from moviedl.recipes import RecipeStore

ap = argparse.ArgumentParser()
ap.add_argument("--provider", required=True); ap.add_argument("--model", required=True)
ap.add_argument("--key-file"); ap.add_argument("--site", required=True)
ap.add_argument("--film", required=True); ap.add_argument("--film2")
ap.add_argument("--vision", action="store_true"); ap.add_argument("--tool-mode", default="native")
a = ap.parse_args()

async def fake_fetch(found, session, dest, title, progress, cancel, log):
    log(f"(test) resolved real download, not fetching: {found.describe()}")
    return Path(os.devnull)
jobs_mod.fetch = fake_fetch

key = Path(a.key_file).read_text().strip() if a.key_file else ""
s = Settings(provider=a.provider, model=a.model, api_key=key, vision=a.vision, tool_mode=a.tool_mode,
             catalog=[a.site], max_agent_steps=60)

async def main():
    mgr = JobManager(lambda: s, RecipeStore())
    q = asyncio.Queue(); mgr.subscribers.add(q)
    async def run(text):
        t0 = time.time(); job = mgr.submit(text)
        while True:
            ev = await q.get()
            if ev["type"] == "log":
                print(ev["line"][:400], flush=True)
            elif ev["type"] == "job" and ev["job"]["status"] in ("done", "error", "not_found", "cancelled"):
                return ev["job"], time.time() - t0
    j, dt = await run(a.film)
    print(f"\n=== RUN 1 ({a.film}): {j['status']} learned={j['learned']} in {dt:.0f}s — {j['message']}\n")
    r = RecipeStore().get(a.site)
    if r:
        import json; print(json.dumps({"search": r.search, "download": r.download, "notes": r.notes}, indent=1))
    if a.film2 and j["status"] == "done":
        j2, dt2 = await run(a.film2)
        print(f"\n=== RUN 2 ({a.film2}): {j2['status']} learned={j2['learned']} in {dt2:.0f}s — {j2['message']}")
asyncio.run(main())
