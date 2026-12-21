"""Application entry point. Run with: uvicorn app.main:app"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from app.desk import router as desk_router

from app.database import create_tables
from app.eval_hook import router as eval_hook_router
from app.worker import start_worker_thread

logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # On startup: make sure tables exist, then start the background worker.
    create_tables()
    stop_worker = start_worker_thread()
    yield
    # On shutdown: ask the worker to stop after its current job.
    stop_worker()


app = FastAPI(title="Starr Health Claims Copilot", lifespan=lifespan)
app.include_router(eval_hook_router)
app.include_router(desk_router)
app.mount(
    "/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static"
)


@app.middleware("http")
async def protect_evidence(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
