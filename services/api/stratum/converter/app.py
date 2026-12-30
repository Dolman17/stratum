"""HTTP wrapper for the network-isolated converter container."""

import re
import tempfile
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, Response

from .core import ConversionError
from .runner import run_local

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
LIMIT = 500 * 1024 * 1024


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/{action}")
async def convert(action: str, request: Request) -> Response:
    if action not in ("extract", "pdf", "unpack") and not re.fullmatch(r"ocr:\d{1,4}(,\d{1,4}){0,19}|page:[1-9]\d{0,4}", action):
        return PlainTextResponse("Unknown action", 404)
    with tempfile.TemporaryDirectory() as tmp:
        path, size = Path(tmp) / "in", 0
        with path.open("wb") as fh:
            async for block in request.stream():
                size += len(block)
                if size > LIMIT:
                    return PlainTextResponse("The file is too large", 422)
                fh.write(block)
        try:
            out = await run_in_threadpool(run_local, action, path, request.headers.get("x-mime", ""))
        except ConversionError as exc:
            return PlainTextResponse(str(exc), 422)
        return Response(out, media_type="application/octet-stream")
