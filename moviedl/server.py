"""HTTP API + web UI. Used by the browser (web mode) and the desktop window."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import PROVIDER_PRESETS, load_settings, save_settings, update_settings
from .jobs import JobManager
from .recipes import Recipe, RecipeStore, domain_of, validate_recipe_parts

STATIC = Path(__file__).parent / "static"


def create_app(token: str | None = None) -> FastAPI:
    state = {"settings": load_settings()}
    store = RecipeStore()
    manager = JobManager(lambda: state["settings"], store)
    token = token or os.environ.get("MOVIEDL_TOKEN") or None

    @asynccontextmanager
    async def lifespan(app):
        yield
        for jid in list(manager.tasks):
            manager.cancel(jid)

    app = FastAPI(title="MovieDL", lifespan=lifespan)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if token and request.url.path.startswith("/api/"):
            given = request.headers.get("x-token") or request.query_params.get("token") or ""
            if not secrets.compare_digest(given, token):
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    # ---------------------------------------------------------------- settings
    @app.get("/api/settings")
    def get_settings():
        return {"settings": state["settings"].public(), "presets": PROVIDER_PRESETS}

    @app.put("/api/settings")
    def put_settings(patch: dict = Body(...)):
        state["settings"] = update_settings(state["settings"], patch)
        save_settings(state["settings"])
        return {"settings": state["settings"].public()}

    # ---------------------------------------------------------------- catalog
    @app.get("/api/catalog")
    def get_catalog():
        recipes = {r.domain: r for r in store.all()}
        return [{"url": u, "domain": domain_of(u), "learned": domain_of(u) in recipes,
                 "version": recipes[domain_of(u)].version if domain_of(u) in recipes else 0}
                for u in state["settings"].catalog]

    @app.post("/api/catalog")
    def add_site(body: dict = Body(...)):
        url = (body.get("url") or "").strip()
        if not url:
            raise HTTPException(400, "url required")
        if "://" not in url:
            url = "https://" + url
        s = state["settings"]
        if domain_of(url) not in [domain_of(u) for u in s.catalog]:
            s.catalog.append(url)
            save_settings(s)
        return get_catalog()

    @app.delete("/api/catalog/{domain}")
    def remove_site(domain: str):
        s = state["settings"]
        s.catalog = [u for u in s.catalog if domain_of(u) != domain]
        save_settings(s)
        return get_catalog()

    @app.post("/api/catalog/move")
    def move_site(body: dict = Body(...)):
        s = state["settings"]
        doms = [domain_of(u) for u in s.catalog]
        d, delta = body.get("domain"), int(body.get("delta", 0))
        if d in doms:
            i = doms.index(d)
            j = max(0, min(len(doms) - 1, i + delta))
            s.catalog.insert(j, s.catalog.pop(i))
            save_settings(s)
        return get_catalog()

    # ---------------------------------------------------------------- recipes
    @app.get("/api/recipes")
    def list_recipes():
        return [r.to_dict() for r in store.all()]

    @app.put("/api/recipes/{domain}")
    def put_recipe(domain: str, body: dict = Body(...)):
        errs = validate_recipe_parts(body)
        if errs:
            raise HTTPException(400, "; ".join(errs))
        r = Recipe.from_dict({**body, "domain": domain})
        return store.save(r).to_dict()

    @app.delete("/api/recipes/{domain}")
    def delete_recipe(domain: str):
        return {"deleted": store.delete(domain)}

    # ---------------------------------------------------------------- jobs
    @app.get("/api/jobs")
    def list_jobs():
        return [j.public() for j in sorted(manager.jobs.values(), key=lambda j: -j.created)]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        j = manager.jobs.get(job_id)
        if not j:
            raise HTTPException(404)
        return j.public(with_log=True)

    @app.post("/api/jobs")
    async def create_job(body: dict = Body(...)):
        text = (body.get("input") or "").strip()
        if not text:
            raise HTTPException(400, "Enter a film name or URL")
        return manager.submit(text, body.get("site") or None).public()

    @app.post("/api/jobs/{job_id}/answer")
    def answer_job(job_id: str, body: dict = Body(...)):
        if not manager.answer(job_id, body):
            raise HTTPException(409, "This job isn't waiting for an answer (or the answer was empty)")
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        return {"ok": manager.cancel(job_id)}

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: str):
        manager.remove(job_id)
        return {"ok": True}

    @app.websocket("/api/events")
    async def events(ws: WebSocket):
        if token and ws.query_params.get("token") != token:
            await ws.close(code=4401)
            return
        await ws.accept()
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        manager.subscribers.add(q)

        async def pump():
            while True:
                await ws.send_text(json.dumps(await q.get()))

        async def watch():  # notice disconnects even when no events are flowing
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass

        tasks = [asyncio.create_task(pump()), asyncio.create_task(watch())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            for t in tasks:
                t.cancel()
            manager.subscribers.discard(q)

    # ---------------------------------------------------------------- UI
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    return app
