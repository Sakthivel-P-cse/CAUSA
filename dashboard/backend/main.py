from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from dashboard.backend.dependencies import dashboard_lifespan
from dashboard.backend.identity import operator_identity, trusted_identity_header
from dashboard.backend.routers import alerts, graphs, incidents, logs, metrics, remediation, stats, traces

app = FastAPI(title="Causa Dashboard", lifespan=dashboard_lifespan)

_cors_origins = [
    origin.strip()
    for origin in os.getenv("CAUSA_CORS_ORIGINS", "").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=bool(_cors_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@app.middleware("http")
async def reject_cross_site_writes(request: Request, call_next):
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if (
        request.method not in _SAFE_METHODS
        and request.url.path.startswith("/api/")
        and content_type != "application/json"
        and not request.headers.get("x-causa-request")
    ):
        return JSONResponse(
            status_code=403,
            content={
                "detail": {
                    "code": "csrf_rejected",
                    "message": "Mutating API requests must send JSON or the X-Causa-Request header",
                }
            },
        )
    return await call_next(request)


app.include_router(metrics.router, prefix="/api/metrics", tags=["metrics"])
app.include_router(logs.router, prefix="/api/logs", tags=["logs"])
app.include_router(traces.router, prefix="/api/traces", tags=["traces"])
app.include_router(incidents.router, prefix="/api/incidents", tags=["incidents"])
app.include_router(stats.router, prefix="/api/stats", tags=["stats"])
app.include_router(graphs.router, prefix="/api/graphs", tags=["graphs"])
app.include_router(alerts.router, prefix="/api/alerts", tags=["alerts"])
app.include_router(remediation.router, prefix="/api/remediation", tags=["remediation"])


@app.get("/health")
def health():
    return {"status": "alive", "service": "causa-dashboard"}


@app.get("/api/whoami")
def whoami(request: Request):
    identity = operator_identity(request)
    return {
        "identity": identity,
        "authenticated": trusted_identity_header() is not None,
    }


@app.get("/api/health")
def api_health(request: Request):
    checks = {}
    store = getattr(request.app.state, "store", None)
    checks["initialized"] = store is not None
    if store is not None and store._use_pg:
        try:
            with store._connect() as conn:
                conn.execute("SELECT 1")
            checks["postgres"] = True
        except Exception:
            checks["postgres"] = False
    else:
        checks["postgres"] = False
    ready = all(checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "service": "causa-dashboard",
            "checks": checks,
        },
    )


_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if _DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str = ""):
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": {"code": "not_found", "message": "Not found"}})
        root = _DIST.resolve()
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(root / "index.html")
