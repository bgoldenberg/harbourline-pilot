"""The week 2 access test must still pass in week 3 (Mandatory M2).

Uses the real handbook index and the local embedder (no API calls).
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from scripts.access_test import run  # noqa: E402


def test_week2_access_test_still_passes():
    result = run()
    assert result["retrieval"]["pass"], result["retrieval"]
    assert result["retrieval"]["owners"] in ([], ["policy"])
    assert result["records"]["pass"], result["records"]
    assert result["pass"]
