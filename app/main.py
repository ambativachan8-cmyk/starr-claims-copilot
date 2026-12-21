"""Application entry point. Run with: uvicorn app.main:app"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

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


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
