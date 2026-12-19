"""FastAPI server for the GWT Attention Auction: REST control endpoints, the
SSE event stream, and the static dashboard.

Run with:  uv run uvicorn server:app --reload
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

import providers
from engine import Engine, EngineBusy, RunEnded, TickCancelled, TickFailed

STATIC_DIR = Path(__file__).parent / "static"
# Runs are saved here so they survive a restart or --reload. Two servers must
# not share one file: give a second instance its own with GWT_SESSION_FILE.
SESSION_FILE = Path(os.environ.get("GWT_SESSION_FILE") or Path(__file__).parent / "data" / "session.json")
KEEPALIVE_SECONDS = 15

engine = Engine(store=SESSION_FILE, report_on_end=True)
shutting_down = asyncio.Event()


def _end_streams_on_exit() -> None:
    """uvicorn waits for open connections before it exits or reloads, and an
    event stream never closes by itself. Chain onto uvicorn's signal handlers
    so every stream ends the moment shutdown begins."""
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        previous = signal.getsignal(sig)

        def handler(signum, frame, previous=previous):
            loop.call_soon_threadsafe(shutting_down.set)
            if callable(previous):
                previous(signum, frame)

        try:
            signal.signal(sig, handler)
        except ValueError:  # not the main thread, e.g. under a test client
            return


@asynccontextmanager
async def lifespan(app: FastAPI):
    _end_streams_on_exit()
    if not engine.load():
        # A first start: use models that can answer with the keys on this machine.
        defaults = providers.pick_defaults(await providers.list_models())
        engine.configure(global_model=defaults["module"], synth_model=defaults["synth"],
                         world_model=defaults["world"])
    yield
    await engine.stop()


app = FastAPI(title="GWT Attention Auction", lifespan=lifespan)


class ConfigIn(BaseModel):
    policy: Literal["naive", "habituation", "novelty", "vickrey"] | None = None
    models: dict[str, str] | None = None  # per-module overrides
    global_model: str | None = None  # applied to all five modules first
    synth_model: str | None = None
    synth_enabled: bool | None = None
    synth_feedback: bool | None = None
    scenario: str | None = None  # only before a run's first tick
    world_enabled: bool | None = None  # whether a world model answers each broadcast
    world_model: str | None = None


class AutorunIn(BaseModel):
    ticks: int = Field(default=12, ge=1, le=100)
    auto_shocks: bool = False  # inject the pre-baked shocks at ticks 3, 6, 9
    pause_ms: int = Field(default=0, ge=0, le=10_000)  # reading time between ticks
    end_run: bool = True  # end the run after the last tick and write its report


class DebriefIn(BaseModel):
    run_id: int | None = None  # an archived run; default is the live one


class ShockIn(BaseModel):
    kind: Literal["epistemic", "social", "lateral"] | None = None
    text: str | None = Field(default=None, max_length=500)


@app.get("/")
async def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/models")
async def get_models() -> dict:
    return await providers.list_models()


@app.get("/api/state")
async def get_state() -> dict:
    return engine.state()


@app.post("/api/config")
async def post_config(body: ConfigIn) -> dict:
    try:
        return engine.configure(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/step")
async def post_step() -> dict:
    try:
        return await engine.step()
    except (EngineBusy, RunEnded) as exc:
        raise HTTPException(409, str(exc)) from exc
    except TickCancelled as exc:
        raise HTTPException(409, str(exc)) from exc
    except TickFailed as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/autorun")
async def post_autorun(body: AutorunIn) -> dict:
    try:
        return {"started": True,
                **engine.start_autorun(body.ticks, body.auto_shocks, body.pause_ms, body.end_run)}
    except (EngineBusy, RunEnded) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/stop")
async def post_stop() -> dict:
    return {"stopped": await engine.stop(), "tick": engine.tick}


@app.post("/api/shock")
async def post_shock(body: ShockIn) -> dict:
    try:
        shock = engine.queue_shock(kind=body.kind, text=body.text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RunEnded as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"queued": shock, "for_tick": engine.tick + 1, "pending_shocks": engine.pending_shocks}


@app.post("/api/synthesize")
async def post_synthesize() -> dict:
    """Run the Executive Synthesizer now, whether or not the toggle is on."""
    return await engine.synthesize()


@app.post("/api/end")
async def post_end() -> dict:
    """End the live run. It takes no more ticks, and its report is written."""
    try:
        return await engine.end(report=True)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/debrief")
async def post_debrief(body: DebriefIn | None = None) -> dict:
    """Have the analyst write the story of a run and what it implies."""
    try:
        return await engine.write_debrief(body.run_id if body else None)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except EngineBusy as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/reset")
async def post_reset() -> dict:
    """Start a new run. The old one is archived, with its report, if it had any ticks."""
    return await engine.reset(report=True)


@app.get("/api/runs")
async def get_runs() -> dict:
    return {"runs": engine.runs()}


@app.delete("/api/runs/{run_id}")
async def delete_run(run_id: int) -> dict:
    if not engine.delete_run(run_id):
        raise HTTPException(404, f"there is no archived run {run_id}")
    return {"deleted": run_id}


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


@app.get("/api/stream")
async def stream(request: Request) -> StreamingResponse:
    """Server-sent events: hello (full state), status, proposal, tick, shock,
    plan, debrief, run_ended, config, reset, engine_error."""

    async def events():
        queue = engine.subscribe()
        closing = asyncio.ensure_future(shutting_down.wait())
        try:
            yield _sse("hello", engine.state())
            while not shutting_down.is_set() and not await request.is_disconnected():
                next_event = asyncio.ensure_future(queue.get())
                done, _ = await asyncio.wait(
                    {next_event, closing}, timeout=KEEPALIVE_SECONDS, return_when=asyncio.FIRST_COMPLETED
                )
                if next_event in done:
                    yield _sse(*next_event.result())
                    continue
                next_event.cancel()
                if not done:
                    yield ": keepalive\n\n"
        finally:
            closing.cancel()
            engine.unsubscribe(queue)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
