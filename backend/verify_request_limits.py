"""
Verification for the request size limits: backend/body_limit.py (every route) and
`auth._read_form` (the sign-in forms).

  A. BodyLimit on its own: a body of exactly the limit passes; a larger `Content-Length` is a
     413 before anything is read; a chunked body stops being read at the limit and is a 413 even
     where FastAPI would answer a failed read with a 400; a long streamed response is untouched.
  B. auth._read_form: a larger `Content-Length` reads nothing, a chunked body stops at the limit,
     a normal form still parses.
  C. The real app: BodyLimit is installed once, inside AuthGate. A caller the gate refuses gets
     its 401 without a byte of the body read; an admitted caller gets the 413; a document larger
     than anything the MCP can send still reaches its route.
  D. Every shipped Caddyfile limits request bodies on every door that proxies API or MCP calls,
     at or above the app's own limit, so the front never refuses what the app accepts.

Run (from a venv with the backend requirements installed):
    python verify_request_limits.py
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testdb  # noqa: E402

try:
    DB = testdb.start()
except testdb.TestDatabaseUnavailable as e:
    print(f"FATAL: {e}")
    sys.exit(1)
ROOT = Path(__file__).resolve().parent.parent
os.environ["ATLAS_DB_URL"] = DB.url
os.environ["ATLAS_RESEED"] = "1"
os.environ.setdefault("ATLAS_FRONTEND_DIR", str(ROOT / "frontend"))
os.environ.setdefault("ATLAS_PASSWORD_PEPPER", base64.b64encode(os.urandom(32)).decode())
os.environ.setdefault("ATLAS_TOKEN_PEPPER", base64.b64encode(os.urandom(32)).decode())
os.environ.setdefault("ATLAS_BREACH_CHECK", "bundled")
os.environ.setdefault("ATLAS_LOGIN_ORIGINS", "https://testserver")

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import StreamingResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import app  # noqa: E402
import auth  # noqa: E402
from body_limit import MAX_BODY_BYTES, BodyLimit  # noqa: E402
from models_auth import AuthUser  # noqa: E402

failures: list[str] = []
MIB = 1024 * 1024
FORM = "application/x-www-form-urlencoded"


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(label)


def http_scope(method: str, path: str, headers: dict) -> dict:
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
            "scheme": "https", "path": path, "raw_path": path.encode(), "query_string": b"",
            "root_path": "", "client": ("192.0.2.7", 40000), "server": ("testserver", 443),
            "headers": [(k.lower().encode(), v.encode())
                        for k, v in {"host": "testserver", **headers}.items()]}


class Body:
    """An ASGI `receive` that hands out chunks and counts the bytes somebody asked for."""

    def __init__(self, chunks) -> None:
        self.chunks, self.read = list(chunks), 0

    async def __call__(self) -> dict:
        if not self.chunks:
            await asyncio.sleep(5)  # a client that stays connected while it waits for the answer
            return {"type": "http.disconnect"}
        chunk = self.chunks.pop(0)
        self.read += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": bool(self.chunks)}


def call(asgi, method: str, path: str, headers: dict, chunks) -> tuple[int, bytes, int]:
    """One request straight into an ASGI app: (status, response body, request bytes read)."""
    body, sent = Body(chunks), []

    async def send(message) -> None:
        sent.append(message)

    asyncio.run(asgi(http_scope(method, path, headers), body, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body"), body.read


def is_413(status: int, body: bytes) -> bool:
    return status == 413 and json.loads(body).get("error") == "too_large"


class Doc(BaseModel):
    text: str


def section_a() -> None:
    print("\n-- A. BodyLimit --")
    small = FastAPI()

    @small.post("/doc")
    def doc(body: Doc) -> dict:
        return {"n": len(body.text)}

    @small.get("/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(iter([b"x" * 600] * 10))

    limited = BodyLimit(small, max_bytes=1000)
    js = {"content-type": "application/json"}
    exact = json.dumps({"text": "a" * (1000 - len('{"text": ""}'))}).encode()
    status, body, _ = call(limited, "POST", "/doc", {**js, "content-length": "1000"}, [exact])
    check("a body of exactly the limit passes", len(exact) == 1000 and status == 200, f"{status} {body[:80]!r}")
    status, body, read = call(limited, "POST", "/doc", {**js, "content-length": "1001"}, [exact + b" "])
    check("a larger Content-Length is a 413 with nothing read", is_413(status, body) and read == 0,
          f"{status}, {read} bytes read")
    status, body, read = call(limited, "POST", "/doc", js, [b'{"text": "'] + [b"a" * 100] * 1000)
    check("a chunked body is a 413 (not FastAPI's 400), read no further than the limit",
          is_413(status, body) and read <= 1100, f"{status}, {read} bytes read")
    status, body, _ = call(limited, "POST", "/doc", js, [exact[:500], exact[500:]])
    check("a chunked body within the limit passes", status == 200, str(status))
    status, body, _ = call(limited, "GET", "/stream", {}, [b""])
    check("a streamed response longer than the limit is untouched", status == 200 and len(body) == 6000,
          f"{status}, {len(body)} bytes")


def section_b() -> None:
    print("\n-- B. the sign-in form body --")

    def read_form(headers: dict, chunks) -> tuple[dict, int]:
        body = Body(chunks)
        form = asyncio.run(auth._read_form(Request(
            http_scope("POST", "/auth/login", {"content-type": FORM, **headers}), body)))
        return form, body.read

    form, _ = read_form({"content-length": "23"}, [b"username=a&", b"password=b+c"])
    check("a normal form parses", form == {"username": "a", "password": "b c"}, str(form))
    big = str(auth.MAX_FORM_BYTES + 1)
    form, read = read_form({"content-length": big}, [b"username=a&password=b"])
    check("a larger Content-Length is discarded with nothing read", form == {} and read == 0, f"{read} bytes read")
    form, read = read_form({}, [b"username=a&password="] + [b"x" * 16384] * 200)
    check("a chunked form stops being read at the limit",
          form == {} and read <= auth.MAX_FORM_BYTES + 16384, f"{read} bytes read")


def section_c() -> None:
    print("\n-- C. the real app --")
    app.startup()
    with app.session() as s:
        bot = AuthUser(id=str(uuid.uuid4()), subject="verify-limits-bot", name="verify-limits-bot",
                       role="member", is_service=True, must_change_password=False)
        s.add(bot)
        s.flush()
        token, _row = auth.mint_service_token(s, owner=bot, scopes=("read", "write"))
        s.commit()
    kinds = [m.cls for m in app.app.user_middleware]
    check("BodyLimit is installed exactly once, inside AuthGate",
          kinds.count(BodyLimit) == 1 and kinds.index(auth.AuthGate) < kinds.index(BodyLimit), str(kinds))

    path = "/api/node/verify-limits-no-such-node/doc"
    js = {"content-type": "application/json"}
    signed_in = {**js, "authorization": "Bearer " + token}
    over = [b"x" * MIB] * (MAX_BODY_BYTES // MIB + 8)
    declared = {"content-length": str(MAX_BODY_BYTES + 1)}
    for label, extra in (("chunked", {}), ("with a Content-Length", declared)):
        status, _b, read = call(app.app, "PUT", path, {**js, **extra}, over)
        check(f"signed out, a large body {label}: the gate's 401, nothing read",
              status == 401 and read == 0, f"{status}, {read} bytes read")
    status, body, read = call(app.app, "PUT", path, {**signed_in, **declared}, over)
    check("signed in, a larger Content-Length: 413, nothing read", is_413(status, body) and read == 0,
          f"{status}, {read} bytes read")
    status, body, read = call(app.app, "PUT", path, signed_in, over)
    check("signed in, a chunked body over the limit: 413, read no further",
          is_413(status, body) and read <= MAX_BODY_BYTES + MIB, f"{status}, {read} bytes read")
    doc = json.dumps({"path": "docs/nodes/x.md", "content": "a" * (8 * MIB)}).encode()
    status, body, read = call(app.app, "PUT", path, signed_in, [doc])
    check("signed in, an 8 MiB document reaches its route (404: no such node)",
          status == 404 and read == len(doc), f"{status} {body[:120]!r}")
    status, _b, read = call(app.app, "POST", "/auth/login", {"content-type": FORM},
                            [b"username=a&password="] + [b"x" * 65536] * 100)
    check("the public sign-in route stops reading at the form limit",
          status == 403 and read <= auth.MAX_FORM_BYTES + 65536, f"{status}, {read} bytes read")


SITE = re.compile(r"^(\S[^\n]*) \{\n(.*?)^\}", re.M | re.S)
UNITS = {"MB": 1000 ** 2, "MiB": MIB}


def section_d() -> None:
    print("\n-- D. the shipped Caddyfiles --")
    for rel in ("deploy/caddy/Caddyfile", "deploy/caddy/Caddyfile.mcp", "deploy/oss/caddy/Caddyfile",
                "deploy/openshift/base/caddy/Caddyfile"):
        blocks = dict(SITE.findall((ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")))
        snippet = blocks.get("(body_limit)", "")
        doors = 0
        for site, block in blocks.items():
            # A snippet is not a door; a door that only answers /healthz takes no body.
            paths = set(re.findall(r"^\thandle (/\S+)", block, re.M))
            if site.startswith("(") or "reverse_proxy" not in block or (
                    paths and all(p.startswith("/healthz") for p in paths)):
                continue
            doors += 1
            text = block + (snippet if "\timport body_limit\n" in block else "")
            m = re.search(r"request_body \{\s*max_size (\d+)(MB|MiB)\s*\}", text)
            size = int(m.group(1)) * UNITS[m.group(2)] if m else 0
            check(f"{rel}: {site} limits request bodies, at or above the app's limit",
                  size >= MAX_BODY_BYTES, f"{size} bytes")
        check(f"{rel}: its doors were found", doors > 0, str(doors))


if __name__ == "__main__":
    section_a()
    section_b()
    section_c()
    section_d()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("verify_request_limits: all checks passed")
