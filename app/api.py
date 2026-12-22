"""FastAPI interface for the crowdfunding advertisement reviewer."""

import asyncio
import json
import logging
import os
from contextlib import ExitStack, asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config
from .agent import answer_question, open_agent
from .limits import ReviewLimits
from .memory import SESSION_SECONDS, SessionBusy, Sessions, checkpoint_id
from .schemas import AskRequest, AskResponse
from .tracing import trace_mode
from .vector_store import CorpusMismatch, CorpusStatus

logger = logging.getLogger(__name__)


async def expire_sessions(sessions):
    while True:
        await asyncio.sleep(60)
        sessions.expire()


@asynccontextmanager
async def lifespan(app: FastAPI):
    with ExitStack() as stack:
        app.state.limits = ReviewLimits(config.hosted())
        app.state.corpus = CorpusStatus()
        app.state.agent = None
        app.state.error = None
        if not os.getenv("OPENAI_API_KEY"):
            app.state.error = "Set OPENAI_API_KEY in .env and restart the app."
        elif not (config.PROCESSED / "sections.json").is_file():
            app.state.error = (
                "Run uv run python -m app.ingestion --prepare-only and restart the app."
            )
        else:
            try:
                app.state.agent = stack.enter_context(open_agent(app.state.corpus))
            except CorpusMismatch as exc:
                app.state.error = str(exc)
            except Exception as exc:  # noqa: BLE001 - keep the setup page available
                logger.warning("Agent initialization failed (%s)", type(exc).__name__)
                app.state.error = "Check Qdrant, the indexed collection and embedding model, then restart the app."
        if app.state.agent is None:
            yield
            return
        app.state.sessions = Sessions(app.state.agent.checkpointer)
        worker = asyncio.create_task(expire_sessions(app.state.sessions))
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


app = FastAPI(title="Regulation Crowdfunding Research", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.trusted_hosts())


@app.get("/", include_in_schema=False)
def frontend():
    # Deliver the same state as /health without a second request on page load.
    notice = {
        "full": (
            "<strong>Full LangSmith tracing is on.</strong> LangSmith receives your "
            "text, recent reviews, search results and answers. Clearing the "
            "conversation does not delete saved traces."
        ),
        "sanitized": (
            "<strong>LangSmith records a sanitized summary of each review.</strong> "
            "It includes details like which sources the app found and how long "
            "the review took. Your text and the app’s answers are left out."
        ),
        "off": "LangSmith isn’t recording reviews right now.",
    }[trace_mode()]
    status = ""
    if app.state.agent is None:
        status = (
            '<span class="error">The review service is temporarily unavailable. '
            "Please try again later.</span>"
        )
    elif not app.state.limits.enabled:
        status = "Reviews are paused."
    page = (config.ROOT / "frontend/index.html").read_text(encoding="utf-8")
    page = page.replace("<!-- tracing-notice -->", notice)
    page = page.replace("<!-- service-status -->", status)
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


@app.get("/health")
def health():
    mode = trace_mode()
    return {
        "status": "ok",
        "reviews_enabled": app.state.limits.enabled,
        "live_search_configured": bool(os.getenv("TAVILY_API_KEY")),
        "tracing_configured": mode != "off",
        "trace_mode": mode,
        "corpus_ready": app.state.corpus.ready,
        "expected_points": app.state.corpus.expected_points,
        "indexed_points": app.state.corpus.indexed_points,
        "agent_ready": app.state.agent is not None,
        "detail": app.state.error,
    }


@app.get("/ready")
def ready():
    # A deliberate pause must not trigger a restart or prevent the pause deploy.
    if app.state.agent is None or not app.state.corpus.ready:
        raise HTTPException(503, "Review service is not ready.")
    return {"status": "ready"}


@app.get("/sections")
def sections():
    try:
        parents = json.loads(
            (config.PROCESSED / "sections.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as exc:
        raise HTTPException(
            503, "Prepare the local sections to view the library."
        ) from exc
    return [
        {key: s[key] for key in ("citation", "heading", "source_url")}
        for s in parents.values()
    ]


@app.exception_handler(SessionBusy)
async def busy(request, exc):
    return JSONResponse(
        {"detail": "Session busy. Please try again shortly."}, status_code=429
    )


@app.delete("/session", status_code=204)
def reset_session(request: Request, response: Response):
    if app.state.agent is not None:
        app.state.sessions.reset(request.cookies.get("review"))
    response.delete_cookie("review")


@app.post("/ask")
def ask(request: AskRequest, http: Request, response: Response) -> AskResponse:
    if app.state.agent is None:
        raise HTTPException(503, app.state.error)
    try:
        previous = http.cookies.get("review")
        with app.state.sessions.acquire(previous) as key:
            if previous != key and http.headers.get("X-Review-Continuation") == "true":
                raise HTTPException(
                    409, "Your session ended. Please include the original draft again."
                )
            with app.state.limits.admit(key, request.k):
                result = answer_question(request, app.state.agent, checkpoint_id(key))
            response.set_cookie(
                "review",
                key,
                max_age=SESSION_SECONDS,
                secure=config.hosted() or http.url.scheme == "https",
                httponly=True,
                samesite="strict",
            )
            response.headers["Cache-Control"] = "no-store"
            return result
    except (HTTPException, SessionBusy):
        raise
    except (
        Exception
    ) as exc:  # noqa: BLE001 - avoid sending provider errors to the browser
        logger.warning("Question failed (%s)", type(exc).__name__)
        raise HTTPException(
            502, "Could not answer. Check OpenAI access and Qdrant connectivity."
        ) from None
