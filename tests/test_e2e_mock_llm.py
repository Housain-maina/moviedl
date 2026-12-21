# Usage: python tests/test_e2e_mock_llm.py [native|json]
# Teaches the agent thenkiri.com with a scripted mock LLM (no API key needed), then
# verifies deterministic replay and not-found handling. Does NOT download any film.
"""End-to-end: mock OpenAI-compatible LLM teaches the agent thenkiri; then replay without LLM."""
import asyncio, json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODE = sys.argv[1] if len(sys.argv) > 1 else "native"  # native | json
os.environ["MOVIEDL_HOME"] = tempfile.mkdtemp()
import uvicorn
from fastapi import FastAPI, Request
from moviedl import jobs as jobs_mod
from moviedl.config import Settings
from moviedl.jobs import JobManager
from moviedl.recipes import RecipeStore

SEARCH = [{"action": "goto", "url": "{base}/?s={query_url}"},
          {"action": "pick", "selector": "h2.entry-title a", "prefer": "Movie", "avoid": "Drama|Series|S\\d{2}"}]
DOWNLOAD = [{"action": "follow", "selector": "a:has-text(\"Download Movie\")"},
            {"action": "click", "selector": "#downloadbtn"},
            {"action": "click", "selector": "a:has-text(\"Start download\")"},
            {"action": "expect_download", "timeout": 20}]
SCRIPT = [
    ("observe", {}),
    ("goto", {"url": "https://thenkiri.com/?s=Mouse"}),
    ("pick", {"selector": "h2.entry-title a", "prefer": "Movie", "avoid": "Drama|Series|S\\d{2}"}),
    ("follow", {"selector": "a:has-text(\"Download Movie\")"}),
    ("click", {"selector": "#downloadbtn"}),
    ("click", {"selector": "a:has-text(\"Start download\")"}),
    ("save_recipe", {"search": SEARCH, "download": [{"action": "click", "selector": "[data-mdl-ref=\"9\"]"}]}),  # must be rejected
    ("save_recipe", {"search": SEARCH, "download": DOWNLOAD, "notes": "WordPress search; downloadwella XFileSharing host"}),
]
calls = {"n": 0}
app = FastAPI()

@app.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    i = calls["n"]; calls["n"] += 1
    last = body["messages"][-1]
    print(f"   [mock LLM] call {i}: last role={last['role']} content[:110]={str(last.get('content'))[:110]!r}", flush=True)
    if MODE == "native":
        assert "tools" in body and len(body["tools"]) > 5
    else:
        assert "tools" not in body and "How to call tools" in body["messages"][0]["content"]
    name, args = SCRIPT[i]
    if MODE == "native":
        msg = {"role": "assistant", "content": f"Step {i}: {name}",
               "tool_calls": [{"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
    else:
        msg = {"role": "assistant", "content": "```json\n" + json.dumps({"thought": f"step {i}", "tool": name, "args": args}) + "\n```"}
    return {"choices": [{"message": msg, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

async def main():
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18999, log_level="warning"))
    st = asyncio.create_task(server.serve())
    while not server.started: await asyncio.sleep(0.05)

    fetched = []
    async def fake_fetch(found, session, dest, title, progress, cancel, log):
        fetched.append(found); log(f"(test) would download {found.describe()}")
        from pathlib import Path; return Path("/dev/null")
    jobs_mod.fetch = fake_fetch

    s = Settings(provider="ollama", model="mock", base_url="http://127.0.0.1:18999/v1", tool_mode=MODE,
                 vision=False, catalog=["https://thenkiri.com/"])
    mgr = JobManager(lambda: s, RecipeStore())
    q = asyncio.Queue(); mgr.subscribers.add(q)

    async def run(text):
        job = mgr.submit(text)
        while True:
            ev = await q.get()
            if ev["type"] == "log": print("  ", ev["line"][:220])
            if ev["type"] == "job" and ev["job"]["id"] == job.id and ev["job"]["status"] in ("done", "error", "not_found", "cancelled"):
                return ev["job"]

    print("=== RUN 1: unknown site -> agent learns ===")
    j1 = await run("Mouse")
    print("RESULT 1:", j1["status"], j1["message"], "learned:", j1["learned"], "LLM calls:", calls["n"])
    assert j1["status"] == "done" and j1["learned"], j1
    n = calls["n"]
    print("=== RUN 2: same site, different film -> deterministic replay ===")
    j2 = await run("The Cat in the Hat")
    print("RESULT 2:", j2["status"], j2["message"], "learned:", j2["learned"], "new LLM calls:", calls["n"] - n)
    assert j2["status"] == "done" and not j2["learned"] and calls["n"] == n
    print("=== RUN 3: film not on the site ===")
    j3 = await run("Zzqx Nonexistent Filmtitle 1987")
    print("RESULT 3:", j3["status"], j3["message"], "new LLM calls:", calls["n"] - n)
    assert j3["status"] == "not_found" and calls["n"] == n
    print("Recipe:", json.dumps(RecipeStore().get("thenkiri.com").to_dict(), indent=1)[:900])
    print("ALL E2E ASSERTIONS PASSED", MODE)
    server.should_exit = True; await st

asyncio.run(main())
