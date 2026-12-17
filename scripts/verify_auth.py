"""Authentication verification: runs the real API in-process.

Safe to re-run: it removes the citizens and sessions it creates. Audit events it writes
stay in the append-only audit log by design (the chain remains valid).
"""
import hashlib
import sys
import traceback
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import settings
from app.db.models import AuditEvent, Citizen, CitizenSession
from app.db.session import SessionLocal
from app.main import app
from app.security.audit import verify_chain

API = "/api/v1/auth"
ORIGIN = settings.api_allowed_origins[0]
PASSWORD = "Correct-Horse-Battery-9"
FAILURES: list[str] = []


def report(ok: bool, label: str, detail: str = "") -> bool:
    if ok:
        print(f"PASS  {label}")
    else:
        print(f"FAIL  {label}" + (f": {detail}" if detail else ""))
        FAILURES.append(label)
    return ok


def browser(origin: str | None = ORIGIN) -> TestClient:
    headers = {"Origin": origin} if origin else {}
    return TestClient(app, base_url="http://testserver", headers=headers)


def field_messages(resp, field: str) -> list[str]:
    detail = resp.json().get("detail", [])
    if not isinstance(detail, list):
        return []
    return [e["msg"] for e in detail if isinstance(e, dict) and field in e.get("loc", [])]


def login(client: TestClient, email: str, password: str):
    return client.post(f"{API}/login", json={"email": email, "password": password})


def register(client: TestClient, email: str, **over):
    payload = {"email": email, "full_name": "Self Test", "password": PASSWORD, "accept_terms": True}
    payload.update(over)
    return client.post(f"{API}/register", json=payload)


def set_session_fields(citizen_id: uuid.UUID, **fields) -> None:
    with SessionLocal() as s:
        for row in s.scalars(select(CitizenSession).where(CitizenSession.citizen_id == citizen_id)):
            for key, value in fields.items():
                setattr(row, key, value)
        s.commit()


def set_citizen_fields(citizen_id: uuid.UUID, **fields) -> None:
    with SessionLocal() as s:
        row = s.get(Citizen, citizen_id)
        for key, value in fields.items():
            setattr(row, key, value)
        s.commit()


def scenario(run: str, ids: list[uuid.UUID]) -> None:
    mixed = f"SelfTest.{run}@Portal-SelfTest.IN"
    email = mixed.lower()
    email2 = f"selftest2.{run}@portal-selftest.in"
    cookie_name = settings.session_cookie_name

    # ---- registration ----------------------------------------------------
    a = browser()
    r = register(a, mixed, full_name="  Self   Test ", phone="+91 98765-43210")
    if not report(r.status_code == 201, "register returns 201", f"{r.status_code}: {r.text[:200]}"):
        return
    body = r.json()
    cid = uuid.UUID(body["id"])
    ids.append(cid)
    report(body["email"] == email, "email stored in lower case")
    report(body["full_name"] == "Self Test" and body["phone"] == "+919876543210", "name and phone normalised")
    report(body["status"] == "pending_verification", "new account is pending verification")
    report(set(body) == {"id", "email", "full_name", "phone", "status", "created_at"},
           "response exposes no sensitive fields", str(sorted(body)))
    cookie_header = r.headers.get("set-cookie", "").lower()
    report("httponly" in cookie_header and "samesite=lax" in cookie_header,
           "session cookie is HttpOnly and SameSite=Lax")
    token = a.cookies.get(cookie_name)
    with SessionLocal() as s:
        citizen = s.get(Citizen, cid)
        sess = s.scalar(select(CitizenSession).where(CitizenSession.citizen_id == cid))
        report(citizen.password_hash.startswith("$argon2id$"), "password stored as an Argon2id hash")
        report(
            bool(token) and sess is not None
            and sess.token_hash == hashlib.sha256(token.encode()).hexdigest()
            and sess.token_hash != token,
            "only a hash of the session token is stored",
        )
        report(citizen.consent_version is not None and citizen.consented_at is not None,
               "consent version and time recorded")

    me = a.get(f"{API}/me")
    report(me.status_code == 200 and me.json()["id"] == str(cid), "/me works with the session cookie")
    report(browser().get(f"{API}/me").status_code == 401, "/me without a session is refused (401)")

    # ---- registration rules ----------------------------------------------
    report(register(browser(), email).status_code == 409, "duplicate email is refused (409)")
    policy_email = f"policy.{run}@portal-selftest.in"
    for label, pw in (
        ("a too-short password", "Ab1!"),
        ("a common password", "password123"),
        ("a password containing the email name", f"policy.{run}-Zq9!xx"),
    ):
        resp = register(browser(), policy_email, password=pw)
        report(resp.status_code == 422 and bool(field_messages(resp, "password")), f"registration rejects {label}")
    report(register(browser(), policy_email, accept_terms=False).status_code == 422,
           "registration requires accepting the terms")
    report(register(browser(), "not-an-email").status_code == 422, "registration rejects an invalid email")
    long_pw = "x" * 300
    resp = register(browser(), policy_email, password=long_pw)
    report(resp.status_code == 422 and "xxxxxxxxxx" not in resp.text, "validation errors never echo the password")

    # ---- origin protection -----------------------------------------------
    evil = browser("https://evil.example")
    report(login(evil, email, PASSWORD).status_code == 403, "POST from an unknown origin is refused (403)")

    # ---- logout / login --------------------------------------------------
    report(a.post(f"{API}/logout").status_code == 204, "logout returns 204")
    report(a.get(f"{API}/me").status_code == 401, "session no longer works after logout")
    with SessionLocal() as s:
        rows = s.scalars(select(CitizenSession).where(CitizenSession.citizen_id == cid)).all()
        report(bool(rows) and all(x.revoked_at is not None for x in rows), "session is revoked in the database")

    wrong = login(a, email, "Wrong-Password-1")
    unknown = login(a, f"nobody.{run}@portal-selftest.in", "Wrong-Password-1")
    report(wrong.status_code == 401 and unknown.status_code == 401 and wrong.json() == unknown.json(),
           "wrong password and unknown email give the same answer")
    ok = login(a, email, PASSWORD)
    report(ok.status_code == 200 and a.get(f"{API}/me").status_code == 200, "login works with the right password")

    # ---- session expiry --------------------------------------------------
    now = datetime.now(timezone.utc)
    set_session_fields(cid, last_seen_at=now - timedelta(hours=2))
    report(a.get(f"{API}/me").status_code == 401, "idle session expires")
    report(login(a, email, PASSWORD).status_code == 200, "login works again after idle expiry")
    set_session_fields(cid, expires_at=now - timedelta(minutes=1))
    report(a.get(f"{API}/me").status_code == 401, "session past its absolute lifetime is refused")
    report(login(a, email, PASSWORD).status_code == 200, "login works again after absolute expiry")

    # ---- lockout (second citizen) ----------------------------------------
    b = browser()
    r2 = register(b, email2)
    if report(r2.status_code == 201, "second account registers"):
        cid2 = uuid.UUID(r2.json()["id"])
        ids.append(cid2)
        b.post(f"{API}/logout")
        codes = [login(b, email2, "Wrong-Password-1").status_code for _ in range(settings.login_max_failures)]
        report(codes == [401] * settings.login_max_failures, f"{settings.login_max_failures} wrong passwords are each refused")
        locked = login(b, email2, PASSWORD)
        report(locked.status_code == 429, "account is locked even for the right password (429)")
        with SessionLocal() as s:
            report(s.get(Citizen, cid2).locked_until > datetime.now(timezone.utc), "lock time recorded in the database")
        set_citizen_fields(cid2, locked_until=datetime.now(timezone.utc) - timedelta(minutes=1))
        unlocked = login(b, email2, PASSWORD)
        with SessionLocal() as s:
            row = s.get(Citizen, cid2)
            report(unlocked.status_code == 200 and row.failed_logins == 0 and row.locked_until is None,
                   "login works after the lock expires and counters reset")

    # ---- suspended account -----------------------------------------------
    set_citizen_fields(cid, status="suspended")
    report(a.get(f"{API}/me").status_code == 401, "suspended account loses its session")
    report(login(browser(), email, PASSWORD).status_code == 403, "suspended account cannot log in (403)")

    # ---- audit log -------------------------------------------------------
    with SessionLocal() as s:
        intact, count, bad = verify_chain(s)
        report(intact and count > 0, f"audit chain intact ({count} events)", f"first bad event: {bad}")
        acts1 = set(s.scalars(select(AuditEvent.action).where(AuditEvent.target_id == str(cid))))
        want1 = {"citizen.registered", "citizen.login", "citizen.login_failed", "citizen.logout", "citizen.login_blocked"}
        report(want1 <= acts1, "register, login, failed login, logout and blocked login are audited",
               f"missing: {sorted(want1 - acts1)}")
        acts2 = set(s.scalars(select(AuditEvent.action).where(AuditEvent.target_id == str(ids[-1]))))
        report({"citizen.locked", "citizen.login_blocked"} <= acts2, "lockout events are audited",
               f"found: {sorted(acts2)}")


def main() -> int:
    run = uuid.uuid4().hex[:10]
    ids: list[uuid.UUID] = []
    try:
        scenario(run, ids)
    except Exception as exc:
        traceback.print_exc()
        report(False, "verification crashed", repr(exc))
    finally:
        with SessionLocal() as s:
            if ids:
                s.execute(delete(CitizenSession).where(CitizenSession.citizen_id.in_(ids)))
                s.execute(delete(Citizen).where(Citizen.id.in_(ids)))
                s.commit()
            left = s.scalar(select(Citizen.id).where(Citizen.id.in_(ids))) if ids else None
        report(left is None, "test citizens and sessions removed")
    if FAILURES:
        print(f"AUTH FAILED ({len(FAILURES)} problem(s))")
        return 1
    print("AUTH OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
