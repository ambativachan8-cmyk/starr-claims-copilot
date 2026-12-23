"""Application entry point. Run with: uvicorn app.main:app"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from starlette.exceptions import HTTPException
from app import config
from app.desk import router as desk_router, templates

from app.database import create_tables
from app.files import MAX_BATCH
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


# FastAPI reads a whole body before it checks the login, so anyone could fill the memory or
# the disk. The extra megabyte is for the form around the files. The API has its own limit.
app = FastAPI(
    title="Starr Health Claims Copilot",
    lifespan=lifespan,
    max_body_size=MAX_BATCH + 1024 * 1024,
)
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
    if config.PUBLIC_BASE_URL.startswith("https://"):
        # The officer's password must never travel over plain HTTP.
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.exception_handler(HTTPException)
@app.exception_handler(RequestValidationError)
async def explain_error(request, error):
    """An officer who mistypes an amount gets a page, not raw JSON. The API keeps JSON."""
    invalid = isinstance(error, RequestValidationError)
    status = 422 if invalid else error.status_code
    signed_in = hasattr(request.state, "officer") and status not in (401, 403)
    # A cancelled login or a wrong address is also a page, but only in a browser.
    browser = status in (401, 404) and "text/html" in request.headers.get("accept", "")
    if request.url.path.startswith("/api/") or not (signed_in or browser):
        handler = (
            request_validation_exception_handler if invalid else http_exception_handler
        )
        return await handler(request, error)
    message = (
        error.detail
        if not invalid
        else (
            "Check the form. IDs use letters, digits and . _ / - only, "
            "and the amount is in whole rupees"
        )
    )
    return templates.TemplateResponse(
        request,
        "error.html",
        dict(message=message, login=status == 401),
        status_code=status,
        headers=getattr(error, "headers", None),
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
