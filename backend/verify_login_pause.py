"""
Verification for the password sign-in pause (passwords.py §5): 100 consecutive failures pause
PASSWORD SIGN-IN for the submitted name for 12 hours, and touch nothing else.

  A. The pure logic: the backoff sequence is unchanged below the threshold; the 100th failure
     waits LOCKOUT_SECONDS; the pause outlasts the 30-minute decay window; afterwards the count
     starts again.
  B. Over HTTP: the 100th failure leaves `disabled_at` empty, and the person's session and
     agent keep working. The right password is refused with a 429 during the pause and accepted
     after it. One `lockout_engaged` event. A name with no account answers exactly the same.
  C. `atlas-admin user unlock` ends the pause and is audited; `user show` and
     `user reset-password` say a pause is running.
  D. An operator's `user disable` is as before: it stops the session and the agent, `unlock`
     does not undo it, `user enable` does. Failures never move an existing `disabled_at`.

The SSO half is in verify_linked_password_fallback.py, which has an identity provider.

Run (from a venv with the backend requirements installed):
    python verify_login_pause.py
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testdb  # noqa: E402

try:
    DB = testdb.start()
except testdb.TestDatabaseUnavailable as e:
    print(f"FATAL: {e}")
    sys.exit(1)
os.environ["ATLAS_DB_URL"] = DB.url
os.environ["ATLAS_RESEED"] = "1"
os.environ.setdefault(
    "ATLAS_FRONTEND_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"),
)
os.environ.setdefault("ATLAS_PASSWORD_PEPPER", base64.b64encode(os.urandom(32)).decode())
os.environ.setdefault("ATLAS_TOKEN_PEPPER", base64.b64encode(os.urandom(32)).decode())
os.environ.setdefault("ATLAS_BREACH_CHECK", "bundled")
os.environ.setdefault("ATLAS_LOGIN_ORIGINS", "https://testserver")

from sqlalchemy import select  # noqa: E402

import admin  # noqa: E402
import app  # noqa: E402
import auth  # noqa: E402
import passwords  # noqa: E402
from models_auth import AuthEvent, AuthLoginThrottle, AuthUser  # noqa: E402

ORIGIN = "https://testserver"
PW = "Correct-Horse-Battery-Pause-9!"
OWNER, BOT, NOBODY = "verify-pause-owner", "verify-pause-bot", "verify-pause-nobody"
LIMIT = passwords.LOCKOUT_THRESHOLD
failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(label)


def client(**kw):
    from fastapi.testclient import TestClient
    return TestClient(app.app, base_url=ORIGIN, **kw)


def login(name: str, password: str):
    """One sign-in attempt from a fresh browser, with the per-address limiter out of the way."""
    auth._IP_LIMITER.reset(auth._login_key("testclient"))
    c = client()
    token = c.get("/auth/login").text.split('name="csrf_token" value="')[1].split('"')[0]
    r = c.post("/auth/login", data={"username": name, "password": password, "csrf_token": token},
               headers={"Origin": ORIGIN}, follow_redirects=False)
    return c, r


def signed_in(r) -> bool:
    return r.status_code == 303 and "error" not in r.headers.get("location", "")


def set_failures(name: str, count: int, *, ago: timedelta, retry_after=None) -> None:
    """The throttle row as `count` failures leave it, the last one `ago` in the past."""
    last = datetime.now(timezone.utc) - ago
    with app.session() as s:
        s.merge(AuthLoginThrottle(key_hash=passwords.throttle_key(name), failed_count=count,
                                  first_failed_at=last, last_failed_at=last,
                                  retry_after=retry_after or last))
        s.commit()


def age(name: str, by: timedelta) -> None:
    """Move the row into the past, as if `by` had gone by."""
    with app.session() as s:
        row = s.get(AuthLoginThrottle, passwords.throttle_key(name))
        for column in ("first_failed_at", "last_failed_at", "retry_after"):
            setattr(row, column, getattr(row, column) - by)
        s.commit()


def throttle_row(name: str):
    with app.session() as s:
        return s.get(AuthLoginThrottle, passwords.throttle_key(name))


def disabled_at(name: str):
    with app.session() as s:
        return s.scalar(select(AuthUser.disabled_at).where(AuthUser.subject == name))


def events(name: str) -> list:
    with app.session() as s:
        return [(e.user_id, e.reason, e.detail) for e in
                s.scalars(select(AuthEvent).where(AuthEvent.event == name).order_by(AuthEvent.id))]


def run_admin(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = admin.main(list(argv)) or 0
    return rc, out.getvalue()


def section_a() -> None:
    print("\n-- A. the pure logic --")
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    state, now, waits = None, t0, []
    for _ in range(LIMIT):
        state, decision = passwords.record_throttle_failure(state, now)
        waits.append(decision.retry_after_seconds)
        now = state.retry_after
    check("below the threshold the backoff is 0, 1, 2, 4, … capped at 300 s",
          waits[:5] == [0, 1, 2, 4, 8] and set(waits[12:-1]) == {passwords.MAX_BACKOFF_SECONDS}, str(waits[:12]))
    check("the 100th failure starts the long pause", decision.lockout and LIMIT <= 100
          and waits[-1] == passwords.LOCKOUT_SECONDS, str(waits[-1]))
    start = state.last_failed_at
    for after in (timedelta(minutes=1), timedelta(minutes=31), timedelta(seconds=passwords.LOCKOUT_SECONDS - 1)):
        check(f"still paused after {after}", not passwords.evaluate_throttle(state, start + after).allowed)
    end = start + timedelta(seconds=passwords.LOCKOUT_SECONDS)
    check("allowed when the pause ends", passwords.evaluate_throttle(state, end).allowed)
    fresh, decision = passwords.record_throttle_failure(state, end)
    check("a failure after the pause counts from one again",
          fresh.failed_count == 1 and not decision.lockout, str(fresh.failed_count))


def section_b(session, bot: dict) -> None:
    print("\n-- B. over HTTP --")
    answers = {}
    for name in (OWNER, NOBODY):
        set_failures(name, LIMIT - 1, ago=timedelta(minutes=6))
        _c, first = login(name, "not the password")
        _c, second = login(name, PW)
        wait = int(second.headers.get("retry-after", "0"))
        check(f"{name}: attempt {LIMIT} gets the ordinary failure, the next one a 429 for the whole pause",
              first.status_code == 303 and second.status_code == 429
              and passwords.LOCKOUT_SECONDS - 60 <= wait <= passwords.LOCKOUT_SECONDS,
              f"{first.status_code}, {second.status_code}, Retry-After {wait}")
        answers[name] = (first.headers.get("location"), first.text, second.text, sorted(second.headers))
    check("a name with no account answers exactly like one with", answers[OWNER] == answers[NOBODY])
    check("the account is NOT disabled", disabled_at(OWNER) is None)
    check("the person's live session still works", session.get("/api/me").status_code == 200)
    check("the person's agent still works", client(headers=bot).get("/api/me").status_code == 200)
    engaged = events("lockout_engaged")
    check("one lockout_engaged event per name, naming the account where there is one",
          [e[0] for e in engaged] == ["u-pause-owner", None]
          and all(e[1] == "password_sign_in_paused" for e in engaged), str(engaged))
    check("a refused attempt during the pause says so in the audit log",
          events("throttle_engaged")[-1][1] == "password_sign_in_paused")
    age(OWNER, timedelta(minutes=31))
    check("still paused after the 30-minute decay window", login(OWNER, PW)[1].status_code == 429)
    age(OWNER, timedelta(seconds=passwords.LOCKOUT_SECONDS))
    check("when the pause is over the right password signs in, and the counter is gone",
          signed_in(login(OWNER, PW)[1]) and throttle_row(OWNER) is None)


def pause(name: str) -> None:
    set_failures(name, LIMIT, ago=timedelta(minutes=1),
                 retry_after=datetime.now(timezone.utc) + timedelta(hours=11))


def section_c() -> None:
    print("\n-- C. atlas-admin --")
    pause(OWNER)
    rc, out = run_admin("user", "show", OWNER, "--json")
    check("user show prints when the pause ends",
          rc == 0 and json.loads(out)["password_sign_in_paused_until"] is not None, out[-200:])
    rc, out = run_admin("--actor", "verify", "user", "unlock", OWNER)
    released = events("lockout_released")
    check("user unlock clears it, audited", rc == 0 and throttle_row(OWNER) is None
          and len(released) == 1 and released[0][0] == "u-pause-owner", f"{out} {released}")
    check("the right password signs in at once", signed_in(login(OWNER, PW)[1]))
    rc, out = run_admin("user", "unlock", OWNER)
    check("unlock with nothing to clear says so and writes no event",
          rc == 0 and "no failed sign-in attempts" in out and len(events("lockout_released")) == 1, out)
    rc, out = run_admin("user", "show", OWNER, "--json")
    check("user show: no pause", json.loads(out)["password_sign_in_paused_until"] is None)


def section_d(bot: dict) -> None:
    print("\n-- D. an operator's disable --")
    session, _r = login(OWNER, PW)
    pause(OWNER)
    rc, _out = run_admin("user", "disable", OWNER, "--force")
    stamped = disabled_at(OWNER)
    check("user disable stops the session and the agent", rc == 0 and stamped is not None
          and session.get("/api/me").status_code == 401
          and client(headers=bot).get("/api/me").status_code == 401)
    rc, out = run_admin("user", "unlock", OWNER)
    check("unlock does not enable the account, and says so",
          rc == 0 and disabled_at(OWNER) == stamped and "user enable" in out, out)
    set_failures(OWNER, LIMIT - 1, ago=timedelta(minutes=6))
    login(OWNER, "not the password")
    check("further failures leave its disabled_at alone", disabled_at(OWNER) == stamped)
    rc, out = run_admin("user", "enable", OWNER)
    check("user enable brings it back", rc == 0 and disabled_at(OWNER) is None, out)
    rc, out = run_admin("user", "reset-password", OWNER)
    check("user reset-password points at a running pause", rc == 0 and "user unlock" in out
          and throttle_row(OWNER) is not None)


def main() -> None:
    section_a()
    app.startup()
    with app.session() as s:
        s.add(AuthUser(id="u-pause-owner", subject=OWNER, name=OWNER, role="owner", is_service=False,
                       must_change_password=False, password_hash=passwords.hash_password(PW)))
        agent = AuthUser(id=str(uuid.uuid4()), subject=BOT, name=BOT, role="member", is_service=True,
                         must_change_password=False, person_user_id="u-pause-owner")
        s.add(agent)
        s.flush()
        token, _row = auth.mint_service_token(s, owner=agent, scopes=("read",))
        s.commit()
    bot = {"Authorization": "Bearer " + token}
    session, r = login(OWNER, PW)
    check("setup: the owner is signed in and the agent answers",
          signed_in(r) and client(headers=bot).get("/api/me").status_code == 200)
    section_b(session, bot)
    section_c()
    section_d(bot)
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("verify_login_pause: all checks passed")


if __name__ == "__main__":
    main()
