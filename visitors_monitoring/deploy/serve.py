"""Production ASGI entry point for the public hackathon deployment.

    uvicorn deploy.serve:app --host 0.0.0.0 --port "$PORT"

One process serves both halves of the product on one HTTPS origin:

* `/api/v1/...`, `/health`, `/ready` - the unchanged FastAPI application
  (`delever_visitors.api.app.create_app`), configured from the environment.
* `/local-media/<file>` - only the approved, derived video excerpts and posters
  in `deploy/media/` (git-ignored, uploaded with the deployment; see
  make-upload-dir.sh). Range requests are supported. Without that folder the
  route answers 404 and the UI shows the recordings as unavailable.
* everything else - the production React build (`frontend/dist`). The app uses
  hash routes (`/#/staff`), so no client-side route fallback is needed. Paths
  that are not files answer 404.

There are no accounts (hackathon scope). The public API is therefore narrowed
to what the browser uses: reads, plus the two shared-staff writes (open a
replay session, record a claim or completion). Run registration and event
ingestion answer 403 here; data is loaded with `deploy/seed.py`, which talks
to the database directly.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from delever_visitors.api.app import create_app
from delever_visitors.core.settings import load_settings

PROJECT_DIR = Path(__file__).resolve().parents[1]
DIST_DIR = Path(os.environ.get("RYM_FRONTEND_DIST", PROJECT_DIR / "frontend" / "dist"))
MEDIA_DIR = Path(os.environ.get("RYM_PUBLIC_MEDIA", PROJECT_DIR / "deploy" / "media"))

# Writes the frontend performs (see frontend/src/data/api/staff.ts and DemoProvider).
_PUBLIC_WRITES = (
    re.compile(r"^/api/v1/runs/[^/]+/replay-sessions$"),
    re.compile(r"^/api/v1/runs/[^/]+/incidents/[^/]+/actions$"),
)
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_MAX_BODY_BYTES = 16 * 1024


class PublicSurface:
    """Restrict writes to the browser's own calls and set cache headers."""

    def __init__(self, inner: ASGIApp) -> None:
        self.inner = inner

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.inner(scope, receive, send)
            return
        method: str = scope["method"]
        path: str = scope["path"]
        if method not in _READ_METHODS:
            if not any(p.match(path) for p in _PUBLIC_WRITES):
                await _json(send, 403, "This public deployment is read-only for this endpoint.")
                return
            length = dict(scope["headers"]).get(b"content-length")
            if length is None or not length.isdigit() or int(length) > _MAX_BODY_BYTES:
                await _json(send, 413, "Request body missing or too large.")
                return

        cache = None
        if path.startswith("/assets/"):
            cache = b"public, max-age=31536000, immutable"  # content-hashed file names
        elif path.startswith("/local-media/"):
            cache = b"public, max-age=604800"  # fixed excerpts; a new excerpt gets a new name
        elif not path.startswith("/api/"):
            cache = b"no-cache"

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                if cache is not None:
                    headers.append((b"cache-control", cache))
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"referrer-policy", b"same-origin"))
                message["headers"] = headers
            await send(message)

        await self.inner(scope, receive, send_with_headers)


async def _json(send: Send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def build() -> ASGIApp:
    api = create_app(load_settings())  # environment only; no .env file in production
    if not (DIST_DIR / "index.html").is_file():
        raise RuntimeError(f"frontend build not found at {DIST_DIR}")
    # Standalone business analytics page (illustrative branch data, no API calls).
    analytics_page = DIST_DIR / "analytics.html"
    if analytics_page.is_file():

        @api.get("/analytics", include_in_schema=False)
        async def analytics() -> FileResponse:
            return FileResponse(analytics_page, media_type="text/html")

    if MEDIA_DIR.is_dir():
        api.mount("/local-media", StaticFiles(directory=MEDIA_DIR), name="media")
    # Mounted last, so every API route above takes precedence.
    api.mount("/", StaticFiles(directory=DIST_DIR, html=True), name="frontend")
    return PublicSurface(api)


app = build()
