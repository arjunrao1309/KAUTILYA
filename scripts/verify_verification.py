"""Verification flow check: identity start/confirm, background check, activation, and audit chain."""
import sys
import traceback
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import settings
from app.db.models import AuditEvent, Citizen, CitizenSession, CitizenVerification
from app.db.session import SessionLocal
from app.main import app
from app.security.audit import verify_chain

AUTH_API = "/api/v1/auth"
VERIF_API = "/api/v1/verification"
ORIGIN = settings.api_allowed_origins[0]
PASSWORD = "Correct-Horse-Battery-9"
FAILURES: list[str] = []


def report(ok: bool, label: str, detail: str = "") -> None:
    if ok:
        print(f"PASS  {label}")
    else:
        print(f"FAIL  {label}" + (f": {detail}" if detail else ""))
        FAILURES.append(label)


def browser() -> TestClient:
    return TestClient(app, base_url="http://testserver", headers={"Origin": ORIGIN})


def scenario(run: str, ids: list[uuid.UUID]) -> None:
    email = f"verif.{run}@portal-selftest.in"
    client = browser()

    # Unauthenticated access rejected
    unauth = TestClient(app, base_url="http://testserver").get(f"{VERIF_API}/status")
    report(unauth.status_code == 401, "unauthenticated verification status returns 401")

    # Register citizen
    reg = client.post(
        f"{AUTH_API}/register",
        json={"email": email, "full_name": "Test Citizen", "password": PASSWORD, "accept_terms": True},
    )
    if reg.status_code != 201:
        report(False, "register citizen for verification check", f"{reg.status_code}: {reg.text[:200]}")
        return
    cid = uuid.UUID(reg.json()["id"])
    ids.append(cid)

    # Background before identity fails with 409
    bg_early = client.post(f"{VERIF_API}/background/run")
    report(bg_early.status_code == 409, "background check before identity verification returns 409")

    # Start identity check with synthetic 12-digit ID ending in 4821
    full_test_id = "541289634821"
    start_resp = client.post(f"{VERIF_API}/identity/start", json={"id_number": full_test_id})
    report(start_resp.status_code == 201, "start identity check returns 201")
    start_data = start_resp.json()
    report(start_data["verification"]["id_last4"] == "4821", "only last 4 digits returned in API response")
    report(full_test_id not in start_resp.text, "full 12-digit ID never appears in API response")

    with SessionLocal() as s:
        vrow = s.get(CitizenVerification, uuid.UUID(start_data["verification"]["id"]))
        report(
            vrow is not None and vrow.id_last4 == "4821" and full_test_id not in str(vrow.details),
            "only last 4 digits stored in citizen_verifications (full ID absent)",
        )

    # Wrong OTP rejected
    bad_otp = client.post(f"{VERIF_API}/identity/confirm", json={"otp": "000000"})
    report(bad_otp.status_code == 400, "wrong verification code returns 400")

    # Confirm valid OTP
    ok_otp = client.post(f"{VERIF_API}/identity/confirm", json={"otp": start_data["mock_otp"]})
    report(ok_otp.status_code == 200 and ok_otp.json()["status"] == "passed", "valid verification code passes identity check")

    # Run background check -> citizen becomes active
    bg_ok = client.post(f"{VERIF_API}/background/run")
    report(
        bg_ok.status_code == 200
        and bg_ok.json()["citizen_status"] == "active"
        and bg_ok.json()["can_submit_reports"] is True,
        "background check passes and activates citizen account",
    )

    # Audit chain check
    with SessionLocal() as s:
        intact, count, bad = verify_chain(s)
        report(intact and count > 0, f"audit chain intact ({count} events)", f"bad seq: {bad}")
        actions = set(s.scalars(select(AuditEvent.action).where(AuditEvent.details["citizen_id"].astext == str(cid))))
        expected = {"citizen.identity_started", "citizen.identity_verified", "citizen.background_completed", "citizen.activated"}
        report(expected <= actions, "verification and activation events recorded in audit log", f"found: {sorted(actions)}")


def main() -> int:
    run = uuid.uuid4().hex[:10]
    ids: list[uuid.UUID] = []
    try:
        scenario(run, ids)
    except Exception as exc:
        traceback.print_exc()
        report(False, "verification check crashed", repr(exc))
    finally:
        with SessionLocal() as s:
            if ids:
                s.execute(delete(CitizenVerification).where(CitizenVerification.citizen_id.in_(ids)))
                s.execute(delete(CitizenSession).where(CitizenSession.citizen_id.in_(ids)))
                s.execute(delete(Citizen).where(Citizen.id.in_(ids)))
                s.commit()
    if FAILURES:
        print(f"VERIFICATION FAILED ({len(FAILURES)} problem(s))")
        return 1
    print("VERIFICATION OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
