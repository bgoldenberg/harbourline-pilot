"""Password gate for the hosted demo (same design as Filings Copilot's src/gate.py).

Off when DEMO_PASSWORD is empty (local use). On Vercel it must be set: week 1
and week 3 runs are paid model calls, so an open URL is an open tab on the API
bill. The app fails closed if a hosted deployment has no password.

The session is a cookie "<expiry>.<hmac>" signed with SESSION_SECRET (or, if
that is unset, a key derived from the password, so changing the password logs
everyone out). Comparisons are constant-time.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time

COOKIE = "hl_session"
MAX_AGE = 7 * 24 * 3600
OPEN_PATHS = {"/login", "/logout", "/health", "/favicon.ico", "/ask"}   # /ask has a daily limit instead (demo/ask.py)
_LOCAL_KEY = secrets.token_bytes(32)       # local runs without a password: per-process key


def on_vercel() -> bool:
    return bool(os.getenv("VERCEL"))


def password() -> str:
    return os.getenv("DEMO_PASSWORD", "")


def enabled() -> bool:
    return bool(password())


def _key() -> bytes:
    secret = os.getenv("SESSION_SECRET", "") or (f"hl-session:{password()}" if enabled() else "")
    return hashlib.sha256(secret.encode()).digest() if secret else _LOCAL_KEY


def _mac(msg: bytes) -> str:
    return hmac.new(_key(), msg, hashlib.sha256).hexdigest()


def issue(now: float | None = None) -> str:
    expiry = int((now or time.time()) + MAX_AGE)
    return f"{expiry}.{_mac(f'v1.{expiry}'.encode())}"


def valid(cookie: str | None, now: float | None = None) -> bool:
    if not cookie or "." not in cookie:
        return False
    expiry_s, sig = cookie.split(".", 1)
    if not expiry_s.isdigit() or int(expiry_s) < (now or time.time()):
        return False
    return hmac.compare_digest(sig, _mac(f"v1.{expiry_s}".encode()))


def check_password(candidate: str) -> bool:
    return enabled() and hmac.compare_digest(candidate.encode(), password().encode())


def login_html(error: bool) -> str:
    msg = '<p class="err">Wrong password.</p>' if error else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Harbourline pilot · sign in</title>
<style>
 :root {{ --bg:#f6f7f9; --panel:#fff; --ink:#1b2330; --muted:#5d6878; --line:#dde2e9; --accent:#1f5fbf; --bad:#b3261e; }}
 @media (prefers-color-scheme: dark) {{ :root {{ --bg:#12161c; --panel:#1a2029; --ink:#e6eaf0; --muted:#9aa5b5;
   --line:#2c3542; --accent:#6aa3ff; --bad:#ff8a80; }} }}
 body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:var(--bg); color:var(--ink);
        font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; }}
 form {{ background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:24px; width:min(360px,90vw); }}
 h1 {{ font-size:18px; margin:0 0 4px; }} p {{ color:var(--muted); font-size:13px; margin:0 0 16px; }}
 input {{ width:100%; box-sizing:border-box; font:inherit; padding:9px; border:1px solid var(--line); border-radius:8px;
         background:var(--bg); color:var(--ink); margin-bottom:12px; }}
 button {{ width:100%; background:var(--accent); color:#fff; border:0; border-radius:8px; padding:10px; font:inherit;
          font-weight:600; cursor:pointer; }} .err {{ color:var(--bad); }}
</style></head><body>
<form method="post" action="/login">
  <h1>Harbourline pilot</h1>
  <p>Weeks 1 to 3 demo. Runs are paid model calls, so the demo is password protected.</p>
  {msg}
  <label for="pw" style="font-size:13px;color:var(--muted)">Password</label>
  <input id="pw" name="password" type="password" autocomplete="current-password" autofocus required>
  <button type="submit">Sign in</button>
</form></body></html>"""
