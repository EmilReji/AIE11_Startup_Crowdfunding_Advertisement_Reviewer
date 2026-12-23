"""Local, read-only browser for saved evaluation artifacts."""

import json
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from evals.data import RUNS

ASSETS = Path(__file__).parent
app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.middleware("http")
async def private_response(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
def index():
    return FileResponse(ASSETS / "index.html")


@app.get("/assets/{name}")
def asset(name: str):
    if name not in {"viewer.css", "viewer.js"}:
        raise HTTPException(404)
    return FileResponse(ASSETS / name)


def available():
    if not RUNS.is_dir():
        return []
    return sorted(
        path.name
        for path in RUNS.iterdir()
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", path.name)
        and not path.is_symlink()
        and (path / "cases.json").is_file()
        and not (path / "cases.json").is_symlink()
    )


@app.get("/runs")
def runs():
    return available()


def read(path):
    if path.is_symlink():
        raise HTTPException(404)
    try:
        with path.open(encoding="utf-8") as stream:
            if path.suffix == ".jsonl":
                return {
                    row["id"]: row
                    for line in stream
                    if line.strip() and (row := json.loads(line))
                }
            return json.load(stream)
    except FileNotFoundError:
        return {}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise HTTPException(422, f"Cannot read {path.name}") from exc


@app.get("/runs/{name}")
def run(name: str):
    if name not in available():
        raise HTTPException(404)
    folder = RUNS / name
    return {
        Path(file).stem: read(folder / file)
        for file in (
            "manifest.json",
            "cases.json",
            "captures.jsonl",
            "review.json",
            "trace_verification.json",
            "judgments.jsonl",
            "judge.json",
            "report.json",
        )
    }


@app.get("/runs/{name}/trace/{case_id}")
def trace(name: str, case_id: str):
    folder = RUNS / name / "traces"
    if (
        name not in available()
        or not re.fullmatch(r"[SY]\d{2,}", case_id)
        or folder.is_symlink()
    ):
        raise HTTPException(404)
    return read(folder / f"{case_id}.json")
