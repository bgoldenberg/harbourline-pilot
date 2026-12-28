"""Vercel entrypoint. Vercel's FastAPI preset looks for a top-level `app` in app.py.

Serves the weeks 1-3 demo from demo.app, behind the DEMO_PASSWORD gate
(demo/gate.py). See docs/deploy.md.
"""

from demo.app import app  # noqa: F401
