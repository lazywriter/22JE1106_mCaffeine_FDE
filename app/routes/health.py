from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db import ping_database
from app.extraction.ocr import ocr_available
from app.storage import get_storage

log = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    """200 only when the app is up AND the database answers. 503 otherwise (hosts use this to alert/restart)."""
    settings = get_settings()
    body = {
        "status": "ok",
        "database": "ok",
        "storage_backend": settings.storage_backend,
        "ocr": "available" if ocr_available() else "unavailable",
        "version": os.getenv("RENDER_GIT_COMMIT", "dev")[:7],
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # Storage is reported but does not turn /health red: the app can still list and approve POs
    # without it, and a host restarting the app would not fix a storage misconfiguration.
    body["storage"] = get_storage().check()
    try:
        ping_database()
    except Exception as exc:
        log.error("health check: database unreachable: %s", exc.__class__.__name__ + ": " + str(exc)[:300])
        body.update(status="error", database="unreachable")
        return JSONResponse(status_code=503, content=body)
    return body
