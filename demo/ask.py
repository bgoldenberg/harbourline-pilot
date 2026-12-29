"""POST /ask: one question in, one draft reply out. For graders and classmates.

It is open: no password and no key. A daily limit, shared by all callers, caps what it can cost. The
question runs through the same agent as every ticket, on a throwaway ticket. The draft is returned and
then forgotten: it is not saved, not queued for approval and not sent.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, time, timedelta, timezone
from typing import Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from demo import gate, weeks
from src.agent import start
from src.ask_limit import DailyLimit, MemoryLimit, PostgresLimit
from src.config import AgentConfig, ConfigError, load_approval_config, load_ask_daily_limit
from src.evalchecks import cited_ids

_POLICY = re.compile(r"\bHM-[\d-]*\d", re.I)
_MEMORY_LIMIT = MemoryLimit()
log = logging.getLogger(__name__)
router = APIRouter()


def get_per_day() -> int:
    try:
        per_day = load_ask_daily_limit()
    except ConfigError as exc:
        raise HTTPException(503, str(exc)) from exc
    if per_day == 0:
        raise HTTPException(503, "/ask is switched off")
    return per_day


def get_limit() -> DailyLimit:
    try:
        url = load_approval_config().database_url
    except ConfigError as exc:
        raise HTTPException(503, str(exc)) from exc
    if url:
        return PostgresLimit(url)
    if gate.on_vercel():        # fail closed: a count in memory would not hold across instances
        raise HTTPException(503, "DATABASE_URL is not set, so the daily limit cannot be kept")
    return _MEMORY_LIMIT


class Question(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=4000, examples=[
        "My policy is HM-20418. My GP referred me to a dermatologist. Is the visit covered?"])


class Answer(BaseModel):
    answer: str = Field(description="The draft reply, or why there is none.")
    status: str = Field(description="draft_for_review, escalated or no_draft")
    clauses: list[str] = Field(description="Handbook clauses the draft cites.")
    internal_note: str | None = Field(description="The note a support agent would see beside the draft.")
    steps: int = Field(description="Model calls used.")
    remaining_today: int = Field(description="Questions left before the daily limit, which resets at 00:00 UTC.")


def _seconds_to_reset() -> int:
    now = datetime.now(timezone.utc)
    midnight = datetime.combine(now.date() + timedelta(days=1), time(), timezone.utc)
    return int((midnight - now).total_seconds()) + 1


@router.post("/ask")
def ask(q: Question, cfg: AgentConfig = Depends(weeks.get_agent_config), model: Any = Depends(weeks.get_agent_model),
        search_fn: Any = Depends(weeks.get_search_fn), limit: DailyLimit = Depends(get_limit),
        per_day: int = Depends(get_per_day)) -> Answer:
    """Draft a reply to one customer question. Nothing is saved or sent."""
    try:
        left = limit.take(per_day)
    except psycopg.Error as exc:        # no count, no paid run
        log.error("ask: the daily limit could not be checked (%s)", type(exc).__name__)
        raise HTTPException(503, "the daily limit could not be checked, so nothing was run") from exc
    if left is None:
        raise HTTPException(429, f"the daily limit of {per_day} questions is reached; it resets at 00:00 UTC",
                            headers={"Retry-After": str(_seconds_to_reset())})

    policy = _POLICY.search(q.question)
    ticket = weeks.CustomTicket(subject="Customer question", body=q.question,
                                policy_number=policy.group(0).upper()[:40] if policy else "")
    run = weeks._prepare(weeks.StartRequest(custom=ticket), cfg, model, search_fn)
    run["status"] = "running"
    weeks._settle(run, lambda: start(run["app"], run["deps"], run["ticket_id"], thread_id=run["run_id"]))
    if run["status"] == "error":        # the detail can name internals, so it goes to the log only
        log.error("ask: run %s failed: %s", run["run_id"], run["error"])
        raise HTTPException(502, "the assistant could not finish this question; try again")

    view = weeks._view(run)
    if run["status"] == "awaiting_approval":
        draft = view["payload"]["draft"]["changes"]
        return Answer(answer=draft.get("reply", ""), status="draft_for_review", clauses=cited_ids(draft.get("reply", "")),
                      internal_note=draft.get("internal_note"), steps=view["steps"], remaining_today=left)
    return Answer(answer=view["final_text"] or "", status="escalated" if view["outcome"] == "escalated" else "no_draft",
                  clauses=[], internal_note=None, steps=view["steps"], remaining_today=left)
