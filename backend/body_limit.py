"""The largest request body Atlas reads, in ONE place: over it the answer is a 413.

WHY A MIDDLEWARE. Every JSON route reads its whole body into memory before pydantic sees it, and
no route bounds that itself. The limit is enforced here and not only in the TLS front because an
install may run another front, or none. The sign-in forms have their own, much smaller limit
(`auth.MAX_FORM_BYTES`, through `declared_length` below).

THE NUMBER. The largest thing a client legitimately sends is a node document
(`PUT /api/node/{id}/doc`), which has no size rule of its own. Through the MCP the ceiling is
already 4 MiB: the MCP SDK refuses a larger message. Atlas's own longest documents are around
0.1 MB. 16 MiB is four times the MCP's ceiling. It is a constant, not a setting: nothing
legitimate is near it. The shipped Caddyfiles carry the same number, and
`verify_request_limits.py` fails when one of them is lower than this.

HOW. A larger `Content-Length` is refused before anything is read. A body without one (chunked)
is counted as it arrives: at the limit the route's read raises, and whatever the route answers to
that (FastAPI turns a failed body read into a 400) is replaced by the 413. No route can act on a
partial body, because its read never returns.

WHERE IT SITS. Inside the gate, beside `NulGuard`. The gate decides on the headers alone, so a
caller it refuses gets the same 401 / 302 as ever without a byte of the body being read.
"""
from __future__ import annotations

import json

MAX_BODY_BYTES = 16 * 1024 * 1024


class BodyTooLarge(Exception):
    """Raised into the route's own body read when the body passes the limit."""


def declared_length(scope: dict) -> int | None:
    """The request's `Content-Length`; None when absent or not a number."""
    for name, value in scope.get("headers") or ():
        if name.lower() == b"content-length":
            return int(value) if value.isdigit() else None
    return None


class BodyLimit:
    """Pure ASGI: counts what the route reads, and buffers nothing."""

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = declared_length(scope)
        if declared is not None and declared > self.max_bytes:
            await self._refuse(send)
            return

        seen = 0
        exceeded = started = False

        async def counted():
            nonlocal seen, exceeded
            if exceeded:
                raise BodyTooLarge()
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    exceeded = True
                    raise BodyTooLarge()
            return message

        async def guarded(message):
            nonlocal started
            if exceeded and not started:
                return  # the route's answer to the failed read; the 413 below replaces it
            started = True
            await send(message)

        try:
            await self.app(scope, counted, guarded)
        except Exception:
            if not exceeded or started:
                raise
        if exceeded and not started:
            await self._refuse(send)

    async def _refuse(self, send) -> None:
        body = json.dumps({"error": "too_large",
                           "detail": "The request body is larger than %d bytes." % self.max_bytes}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
