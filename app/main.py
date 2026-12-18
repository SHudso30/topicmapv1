"""TopicMap web app: FastAPI backend with background jobs, progress polling, rate limiting and caching."""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import data, engine

WORKERS = int(os.getenv("WORKERS", "2"))
RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_HOUR", "10"))
CACHE_HOURS = float(os.getenv("CACHE_HOURS", "24"))
MAX_PAGES = int(os.getenv("MAX_PAGES", "120"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20"))
MAX_FILES = 5

app = FastAPI(title="TopicMap", docs_url=None, redoc_url=None)

# Let a separate frontend (e.g. a Lovable site) call this API.
# ALLOWED_ORIGINS: comma-separated, e.g. "https://topicmap.lovable.app,https://topicmap.com"
_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
_origin_regex = os.getenv("ALLOWED_ORIGIN_REGEX", r"https://.*\.lovable\.app|https://.*\.lovableproject\.com")
app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_origin_regex=_origin_regex or None,
                   allow_methods=["GET", "POST"], allow_headers=["*"], max_age=3600)
STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")

pool = ThreadPoolExecutor(WORKERS)
jobs: dict[str, dict] = {}
cache: dict[tuple, tuple[float, str]] = {}
hits: dict[str, deque] = defaultdict(deque)
lock = threading.Lock()


class AnalyzeIn(BaseModel):
    url: str = Field(..., max_length=300)
    keyword: str = Field(..., min_length=2, max_length=80)
    country: str = Field("us", pattern=r"^[a-zA-Z]{2}$")
    language: str = Field("en", pattern=r"^[a-zA-Z]{2}$")
    extra_keywords: str = Field("", max_length=5000)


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
        for k in [k for k, (t, _) in cache.items() if now - t > CACHE_HOURS * 3600]:
            cache.pop(k, None)


def _finish(job: dict, result: dict):
    job["inputs"] = {"pages": result.pop("_pages"), "pop": result.pop("_pop")}
    job["result"] = result
    job["status"] = "done"


def _run(jid: str, body: AnalyzeIn, site: str, key: tuple | None, base: dict | None = None, perf: dict | None = None):
    job = jobs[jid]

    def progress(msg):
        job["steps"].append(msg)

    try:
        reuse = base["inputs"] if base else {}
        _finish(job, engine.analyze(site, body.keyword, country=body.country.lower(), lang=body.language.lower(),
                                    extra=body.extra_keywords, max_pages=MAX_PAGES, progress=progress,
                                    pages=reuse.get("pages"), pop=reuse.get("pop"), perf=perf))
        if key:  # only plain (non-upload) reports are shared through the cache
            with lock:
                cache[key] = (time.time(), jid)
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
def analyze(body: AnalyzeIn, req: Request):
    _cleanup()
    try:
        site = engine.check_url(body.url)
    except engine.UnsafeURL as e:
        raise HTTPException(400, str(e))
    key = (engine._host(site), body.keyword.strip().lower(), body.country.lower(), body.language.lower(),
           body.extra_keywords.strip())
    with lock:
        hit = cache.get(key)
    if hit and hit[1] in jobs and jobs[hit[1]]["status"] == "done":
        return {"job_id": hit[1], "cached": True}
    if not _rate_ok(_client_ip(req)):
        raise HTTPException(429, f"Limit reached ({RATE_LIMIT} analyses per hour). Please try again later.")
    jid = uuid.uuid4().hex
    jobs[jid] = {"status": "running", "steps": [], "result": None, "error": None, "created": time.time(),
                 "request": body, "site": site}
    pool.submit(_run, jid, body, site, key)
    return {"job_id": jid, "cached": False}


@app.post("/api/jobs/{jid}/sharpen")
async def sharpen(jid: str, req: Request, files: list[UploadFile] = File(...)):
    """Re-run a finished report with the user's own keyword data. Files are read in memory, never saved."""
    base = _job(jid)
    if base["status"] != "done":
        raise HTTPException(409, "Run the analysis first.")
    if not files or len(files) > MAX_FILES:
        raise HTTPException(400, f"Upload 1 to {MAX_FILES} files.")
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
    if not _rate_ok(_client_ip(req)):
        raise HTTPException(429, f"Limit reached ({RATE_LIMIT} analyses per hour). Please try again later.")
    nid = uuid.uuid4().hex
    jobs[nid] = {"status": "running", "steps": [], "result": None, "error": None, "created": time.time(),
                 "request": base["request"], "site": base["site"]}
    pool.submit(_run, nid, base["request"], base["site"], None, base, perf)
    return {"job_id": nid, "summary": perf["summary"]}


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
