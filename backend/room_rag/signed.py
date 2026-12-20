"""The short-lived token that Vercel signs for each request. It proves to the Worker that this is the live server."""

from __future__ import annotations

import os
from contextvars import ContextVar

# Set for each request in main.py, and only ever sent to the Worker.
signed_by_vercel: ContextVar[str] = ContextVar("signed_by_vercel", default="")


def token() -> str:
    return signed_by_vercel.get() or os.getenv("VERCEL_OIDC_TOKEN") or "none"
