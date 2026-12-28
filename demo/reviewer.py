"""Reviewer sign-in: a one-time code sent to a listed person's email (ADR 4).

The shared demo password lets someone look around and practise. Deciding on a real
ticket needs this second sign-in, so an approval names someone who controls that mailbox.

- Neon Auth sends and checks the code (`NEON_AUTH_BASE_URL`). No password is stored.
- Only an active row in `reviewers` can sign in, and it is read again on every
  request, so removing someone takes effect at once.
- Our own cookie holds the email and an expiry, signed with SESSION_SECRET. There is no
  fallback to a key made from the shared password: anyone who knew it could forge a reviewer.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from typing import Any

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from demo import gate
from src.approvals import connect
from src.config import load_approval_config

COOKIE = "hl_reviewer"
MAX_AGE = 12 * 3600
router = APIRouter()


def _key() -> bytes | None:
    secret = os.getenv("SESSION_SECRET", "").strip()
    return hashlib.sha256(f"reviewer:{secret}".encode()).digest() if secret else None


def _auth_url() -> str:
    return os.getenv("NEON_AUTH_BASE_URL", "").strip().rstrip("/")


def available() -> bool:
    return bool(_key() and _auth_url() and load_approval_config().database_url)


def issue(email: str, now: float | None = None) -> str:
    body = f"{base64.urlsafe_b64encode(email.encode()).decode()}.{int((now or time.time()) + MAX_AGE)}"
    return f"{body}.{hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()}"


def _email_from(cookie: str | None) -> str | None:
    key = _key()
    body, _, sig = (cookie or "").rpartition(".")
    if not key or not body or not hmac.compare_digest(sig.encode(), hmac.new(key, body.encode(), hashlib.sha256)
                                                      .hexdigest().encode()):
        return None
    email, _, exp = body.partition(".")
    return base64.urlsafe_b64decode(email).decode() if int(exp) >= time.time() else None


def find(email: str) -> dict[str, Any] | None:
    with connect(load_approval_config().database_url) as c:
        return c.execute("SELECT email, name FROM reviewers WHERE email = %s AND active", (email,)).fetchone()


def current(hl_reviewer: str | None = Cookie(None)) -> dict[str, Any] | None:
    """FastAPI dependency: the signed-in reviewer, or None for a visitor."""
    if not available():
        return None
    email = _email_from(hl_reviewer)
    return find(email) if email else None


def _call(path: str, origin: str, body: dict[str, str]) -> httpx.Response:
    # Neon Auth checks Origin against its trusted domains, so pass on the browser's own.
    try:
        return httpx.post(f"{_auth_url()}{path}", json=body, headers={"Origin": origin}, timeout=15)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "The sign-in service did not answer. Try again.") from exc


class CodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class SignIn(CodeRequest):
    code: str = Field(min_length=4, max_length=12)


def _require_available() -> None:
    if not available():
        raise HTTPException(503, "Reviewer sign-in is not set up on this server.")


@router.get("/api/reviewer")
def whoami(me: dict[str, Any] | None = Depends(current)) -> dict[str, Any]:
    return {"available": available(), "me": me}


@router.post("/api/reviewer/code")
def send_code(req: CodeRequest, request: Request) -> dict[str, str]:
    """Same answer whether or not the address is listed, so it can't be used to find reviewers."""
    _require_available()
    email = req.email.strip().lower()
    if find(email):
        r = _call("/email-otp/send-verification-otp", request.headers.get("origin", ""),
                  {"email": email, "type": "sign-in"})
        if r.status_code >= 400:
            print(f"reviewer sign-in: sending a code failed with HTTP {r.status_code}")
    return {"message": "If that address belongs to a reviewer, a code is on its way."}


@router.post("/api/reviewer/sign-in")
def sign_in(req: SignIn, request: Request, response: Response) -> dict[str, Any]:
    _require_available()
    email = req.email.strip().lower()
    me = find(email)
    r = _call("/sign-in/email-otp", request.headers.get("origin", ""),
              {"email": email, "otp": req.code.strip()}) if me else None
    if r is None or r.status_code != 200 or (r.json().get("user") or {}).get("email", "").lower() != email:
        time.sleep(0.5)
        raise HTTPException(400, "That code did not work. Check it, or ask for a new one.")
    response.set_cookie(COOKIE, issue(email), max_age=MAX_AGE, httponly=True,
                        secure=gate.on_vercel(), samesite="strict")
    return dict(me)


@router.post("/api/reviewer/sign-out")
def sign_out(response: Response) -> dict[str, bool]:
    response.delete_cookie(COOKIE)
    return {"ok": True}
