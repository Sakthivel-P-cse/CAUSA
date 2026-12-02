from __future__ import annotations

import os
from typing import Any

from fastapi import Request

from dashboard.backend.errors import api_error


def trusted_identity_header() -> str | None:
    return os.getenv("CAUSA_TRUSTED_IDENTITY_HEADER", "").strip() or None


def operator_identity(request: Request, claimed: Any = None) -> str:
    header = trusted_identity_header()
    if header:
        value = (request.headers.get(header) or "").strip()
        if not value:
            raise api_error(401, "unauthenticated", f"Missing identity header {header}")
        return value[:200]
    fallback = str(claimed or "operator").strip()[:200] or "operator"
    return f"unauthenticated:{fallback}"
