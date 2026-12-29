"""Local FastAPI demo for the Harbourline pilot, weeks 1 to 3.

Week 1 (this file): the intake loop. Weeks 2 and 3: demo/weeks.py (retrieval
stand-in and access test; the gated agent with live trace and approval card).
The page lets you pick the week and adapts its tabs and fields.

OUTSIDE WEEK-1 SCOPE. BUILD_SPEC section 11 lists "no web UI or API server" as
a non-goal; this lives in demo/ so the graded pipeline (src/, scripts/, runs/week-1/)
is unchanged. The demo calls the same run_traced() as scripts/run_samples.py:
there is still one loop.

- Nothing is sent to customers. Results are kept in memory only; the demo
  never writes to runs/week-1/ (that folder is the graded output).
- Every "Run" is a real model call and costs tokens.

    pip install -r demo/requirements.txt
    uvicorn demo.app:app --reload          # http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import pathlib
import sys
from collections import deque
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import anthropic  # noqa: E402
import time  # noqa: E402

from fastapi import Depends, FastAPI, Form, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from src.config import Config, ConfigError, load_config  # noqa: E402
from src.deliverables import EMAILS_DIR, EXPECTED, build, check_expectations  # noqa: E402
from src.deliverables_w23 import build_week2, build_week3  # noqa: E402
from demo import ask  # noqa: E402
from demo import gate  # noqa: E402
from demo import reviewer  # noqa: E402
from demo.week4 import router as week4_router  # noqa: E402
from demo.week5 import router as week5_router  # noqa: E402
from demo.weeks import router as weeks_router  # noqa: E402
from src.intake import RunResult, run_traced  # noqa: E402

PAGE = pathlib.Path(__file__).resolve().parent / "index.html"
SNAPSHOT = pathlib.Path(__file__).resolve().parent / "deliverables_snapshot.json"
PROMPTS_DIR = ROOT / "prompts"

app = FastAPI(
    title="Harbourline pilot demo",
    description="Local demo of weeks 1-3: intake loop, retrieval + access test, gated agent. "
                "Nothing is sent and nothing is written to runs/.",
)
app.include_router(weeks_router)
app.include_router(week4_router)
app.include_router(week5_router)
app.include_router(reviewer.router)
app.include_router(ask.router)


# ---------------------------------------------------------------- access gate (hosted)

@app.middleware("http")
async def require_login(request: Request, call_next):
    """With DEMO_PASSWORD set, everything except /login, /health and /ask needs the
    signed session cookie. Week 1 and week 3 runs spend API credit. /ask is open, with a daily limit."""
    path = request.url.path
    if gate.on_vercel() and not gate.enabled() and path != "/health":
        # Fail closed: a hosted deployment without a password would expose paid runs.
        return JSONResponse({"detail": "DEMO_PASSWORD is not set for this deployment"}, status_code=503)
    if not gate.enabled() or path in gate.OPEN_PATHS or gate.valid(request.cookies.get(gate.COOKIE)):
        return await call_next(request)
    if path.startswith("/api/") or request.method != "GET" or path in ("/docs", "/openapi.json"):
        return JSONResponse({"detail": "login required"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


@app.get("/login", include_in_schema=False)
def login_page(error: str = "") -> HTMLResponse:
    return HTMLResponse(gate.login_html(bool(error)))


@app.post("/login", include_in_schema=False)
def login(password: str = Form(...)):
    if not gate.check_password(password):
        time.sleep(1.0)                  # slow down guessing
        return RedirectResponse("/login?error=1", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(gate.COOKIE, gate.issue(), max_age=gate.MAX_AGE, httponly=True,
                    secure=gate.on_vercel(), samesite="lax")
    return resp


@app.post("/logout", include_in_schema=False)
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(gate.COOKIE)
    resp.delete_cookie(reviewer.COOKIE)
    return resp


@app.get("/health", include_in_schema=False)
def health():
    """Liveness plus WHICH prompt is live. Reads one small file; never calls a model or the network,
    so a platform health check costs no tokens. 503 if the active prompt file cannot be read."""
    from fastapi.responses import JSONResponse
    from src.config import load_agent_config, prompt_fingerprint
    cfg = load_agent_config()
    try:
        return {"ok": True, "prompt_file": cfg.agent_prompt_file,
                "prompt_sha": prompt_fingerprint(cfg.agent_prompt_file), "agent_model": cfg.agent_model or None}
    except OSError:
        return JSONResponse({"ok": False, "error": "active prompt file unreadable",
                             "prompt_file": cfg.agent_prompt_file}, status_code=503)


@app.get("/metrics")
def metrics() -> dict[str, Any]:
    """The last SHIPPED eval run (runs/last_run.jsonl) and the judge calibration, as JSON the next
    owner can scrape. Behind the password gate like every page except /health."""
    from src.evalrun import summarize
    last = ROOT / "runs" / "last_run.jsonl"
    cal = ROOT / "evals" / "calibration.json"
    out: dict[str, Any] = {"available": last.exists()}
    if last.exists():
        rows = [json.loads(l) for l in last.read_text().splitlines() if l.strip()]
        s = summarize(rows)
        out.update({"run_id": rows[0].get("run_id"), "ran_at": rows[0].get("ran_at"),
                    "prompt_file": rows[0].get("prompt_file"), "prompt_sha": rows[0].get("prompt_sha"),
                    "agent_model": rows[0].get("agent_model"), "overall": s["overall"], "by_tag": s["by_tag"]})
    if cal.exists():
        c = json.loads(cal.read_text())
        out["judge"] = {k: c.get(k) for k in ("judge_model", "n", "human_good", "human_bad", "tpr", "tnr",
                                              "agreement", "used_alone", "calibrated_at")}
    return out


@app.get("/api/info")
def info() -> dict[str, Any]:
    """What this server is: local or hosted, gated or not."""
    return {"hosted": gate.on_vercel(), "gated": gate.enabled(),
            "deliverables_snapshot": gate.on_vercel() and SNAPSHOT.exists()}

HISTORY: deque[dict[str, Any]] = deque(maxlen=25)


# ---------------------------------------------------------------- dependencies

def get_config() -> Config:
    try:
        return load_config()
    except ConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@lru_cache(maxsize=1)
def _client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


def get_client(config: Config = Depends(get_config)) -> Any:
    return _client(config.api_key)


def prompt_choices() -> list[str]:
    return sorted(f"prompts/{p.name}" for p in PROMPTS_DIR.glob("intake_v*.md"))


# ---------------------------------------------------------------- API

class IntakeRequest(BaseModel):
    email: str = Field(min_length=1, max_length=20_000,
                       description="The raw email, headers included.")
    prompt_file: str | None = Field(None, description="e.g. prompts/intake_v1.md; "
                                    "defaults to PROMPT_FILE from the environment.")
    sample: str | None = Field(None, description="Sample file name, to compare with "
                               "data/expected.json.")


def _trace(res: RunResult, email: str, sample: str | None) -> dict[str, Any]:
    out = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "email": email,
        "sample": sample,
        "intake": res.intake.model_dump() if res.intake else None,
        "log": res.log_record(sample or "demo"),
        "raw_last_response": res.raw_last_response,
        "check": None,
    }
    if sample:
        expected = json.loads(EXPECTED.read_text(encoding="utf-8")).get(sample)
        if expected is not None:
            out["expected"] = expected
            out["check"] = check_expectations(res.intake, expected) or "PASS"
    return out


@app.post("/api/intake")
def api_intake(req: IntakeRequest, config: Config = Depends(get_config),
               client: Any = Depends(get_client)) -> dict[str, Any]:
    """Run one email through the intake loop (real model call)."""
    if req.prompt_file:
        if req.prompt_file not in prompt_choices():
            raise HTTPException(400, f"prompt_file must be one of {prompt_choices()}")
        config = replace(config, prompt_file=req.prompt_file)
    res = run_traced(req.email, email_id=req.sample or "demo", client=client, config=config)
    trace = _trace(res, req.email, req.sample)
    HISTORY.appendleft(trace)
    return trace


@app.get("/api/samples")
def api_samples() -> list[dict[str, str]]:
    return [{"name": p.name, "text": p.read_text(encoding="utf-8")}
            for p in sorted(EMAILS_DIR.glob("*.txt"))]


@app.get("/api/prompts")
def api_prompts() -> dict[str, Any]:
    try:
        default = load_config().prompt_file
    except ConfigError:
        default = None
    return {"choices": prompt_choices(), "default": default}


@app.get("/api/history")
def api_history() -> list[dict[str, Any]]:
    """Runs made through this server since it started (in memory only)."""
    return list(HISTORY)


@app.get("/api/deliverables")
def api_deliverables(tests: bool = False, week: int = 1) -> dict[str, Any]:
    """Checklist for one week, computed from runs/, docs/, config, tests and git. No model calls.

    The hosted copy has no git history and no tests, so there it serves the
    snapshot that scripts/snapshot_deliverables.py computed (tests included)
    right before the deploy."""
    if gate.on_vercel() and SNAPSHOT.exists():
        snap = json.loads(SNAPSHOT.read_text())
        return {**snap["weeks"][str(week)], "snapshot": {k: v for k, v in snap.items() if k != "weeks"}}
    if week == 2:
        return build_week2(run_tests=tests)
    if week == 3:
        return build_week3(run_tests=tests)
    return build(run_tests=tests)


# ---------------------------------------------------------------- pages

@app.get("/", include_in_schema=False)
@app.get("/deliverables", include_in_schema=False)
@app.get("/history", include_in_schema=False)
@app.get("/w/{week}", include_in_schema=False)
@app.get("/w/{week}/{tab}", include_in_schema=False)
def page() -> FileResponse:
    # no-cache: a browser must check for a newer page after a deploy (the ETag keeps that cheap)
    return FileResponse(PAGE, media_type="text/html", headers={"Cache-Control": "no-cache"})
