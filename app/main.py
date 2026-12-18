"""TopicMap web app: one upload form, background jobs with progress polling, rate limiting.

Uploaded files are parsed in memory and never written to disk or cached between users.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import data, engine

WORKERS = int(os.getenv("WORKERS", "2"))
RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_HOUR", "10"))
MAX_PAGES = int(os.getenv("MAX_PAGES", "120"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20"))
MAX_FILES = 5

app = FastAPI(title="TopicMap", docs_url=None, redoc_url=None)
STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")

pool = ThreadPoolExecutor(WORKERS)
jobs: dict[str, dict] = {}
hits: dict[str, deque] = defaultdict(deque)
lock = threading.Lock()


def _client_ip(req: Request) -> str:
    fwd = req.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (req.client.host if req.client else "unknown")


def _rate_ok(ip: str) -> bool:
    now = time.time()
    with lock:
        q = hits[ip]
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            return False
        q.append(now)
        return True


def _cleanup():
    now = time.time()
    with lock:
        for jid in [j for j, v in jobs.items() if now - v["created"] > 6 * 3600]:
            jobs.pop(jid, None)


def _run(jid: str, site: str, keyword: str, perf: dict):
    job = jobs[jid]
    try:
        result = engine.analyze(site, keyword, country="us", lang="en",  # US-only tool
                                max_pages=MAX_PAGES, progress=job["steps"].append, perf=perf)
        result.pop("_pages", None)
        result.pop("_pop", None)
        job["result"], job["status"] = result, "done"
    except (ValueError, engine.UnsafeURL) as e:
        job["status"], job["error"] = "error", str(e)
    except Exception:
        job["status"], job["error"] = "error", "Something went wrong analyzing that site. Please try again."


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/api/analyze")
async def analyze(req: Request, url: str = Form(..., max_length=300), keyword: str = Form("", max_length=80),
                  files: list[UploadFile] = File(...)):
    _cleanup()
    try:
        site = engine.check_url(url)
    except engine.UnsafeURL as e:
        raise HTTPException(400, str(e))
    if not files or len(files) > MAX_FILES:
        raise HTTPException(400, f"Upload 1 to {MAX_FILES} keyword files.")
    blobs = []
    for f in files:
        b = await f.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
        if len(b) > MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(413, f"{f.filename} is larger than {MAX_UPLOAD_MB} MB.")
        blobs.append((f.filename or "upload.csv", b))
    try:
        perf = data.parse_files(blobs)
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        del blobs
    if not perf["rows"]:
        raise HTTPException(400, "These files have pages but no keywords. Upload a file with a keyword or query column.")
    if not _rate_ok(_client_ip(req)):
        raise HTTPException(429, f"Limit reached ({RATE_LIMIT} analyses per hour). Please try again later.")
    jid = uuid.uuid4().hex
    jobs[jid] = {"status": "running", "steps": [], "result": None, "error": None, "created": time.time()}
    pool.submit(_run, jid, site, keyword.strip(), perf)
    return {"job_id": jid, "summary": perf["summary"]}


def _job(jid: str) -> dict:
    job = jobs.get(jid)
    if not job:
        raise HTTPException(404, "This report has expired. Run the analysis again.")
    return job


@app.get("/api/jobs/{jid}")
def job_status(jid: str):
    job = _job(jid)
    return {"status": job["status"], "steps": job["steps"], "error": job["error"],
            "result": job["result"] if job["status"] == "done" else None}


@app.get("/api/jobs/{jid}/plan.csv")
def job_csv(jid: str):
    job = _job(jid)
    if job["status"] != "done":
        raise HTTPException(409, "Not ready yet.")
    return PlainTextResponse(engine.to_csv(job["result"]), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="content-plan.csv"'})


@app.get("/api/jobs/{jid}/plan.md")
def job_md(jid: str):
    job = _job(jid)
    if job["status"] != "done":
        raise HTTPException(409, "Not ready yet.")
    return PlainTextResponse(engine.to_markdown(job["result"]), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="content-plan.md"'})
