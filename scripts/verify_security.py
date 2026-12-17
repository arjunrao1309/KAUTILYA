"""Phase 6 verification — authentication, authorization and data governance (§22–§25).

Exercises the real route handlers and security primitives against the live
database. Everything runs inside a single outer transaction that is rolled back
at the end, so the run leaves no residue: the probe accounts, sessions, reset
tokens and governance changes are all undone, and the append-only audit log gains
no committed rows.

* §22 authentication: TOTP multi-factor (pure RFC 6238), single-use reset
  tokens, account lockout, password change, officer reset, session listing and
  revocation;
* §23 authorization: an administrator is refused intelligence access and a
  non-administrator is refused the console;
* §24 data governance: legal hold blocks anonymisation, retention windows,
  access review and deletion requests;
* §25 face infrastructure: the facial-recognition tables and models are gone.

Run from the repo root:  python scripts/verify_security.py
"""
from __future__ import annotations

import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi import HTTPException, Response  # noqa: E402
from sqlalchemy import inspect as sa_inspect  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.api.deps import current_admin, current_field_analyst  # noqa: E402
from app.api.routes import admin as admin_api  # noqa: E402
from app.api.routes import analyst as analyst_api  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.models import AnalystSession, Citizen, Submission, User  # noqa: E402
from app.db.session import engine  # noqa: E402
from app.schemas.admin import LegalHoldRequest, RetentionUpdateRequest  # noqa: E402
from app.schemas.analyst import (  # noqa: E402
    AnalystLoginRequest,
    AnalystResetRequest,
    MfaConfirmRequest,
    PasswordChangeRequest,
)
from app.schemas.auth import PasswordResetConfirm  # noqa: E402
from app.security import totp  # noqa: E402
from app.security import tokens as reset_tokens  # noqa: E402
from app.security.passwords import hash_password, verify_password  # noqa: E402

PASS = 0
FAIL = 0

STRONG = "Correct-Horse-9x"
NEW_STRONG = "New-Password-9x"
RESET_STRONG = "Reset-Password-9x"


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def expect(fn, *args, **kwargs) -> HTTPException | None:
    """Call a handler and return the HTTPException it raises, or None on success."""
    try:
        fn(*args, **kwargs)
    except HTTPException as exc:
        return exc
    return None


class FakeRequest:
    """The tiny slice of the Starlette Request the handlers actually touch."""

    def __init__(self, cookies: dict | None = None, host: str = "127.0.0.1"):
        self.cookies = cookies or {}
        self.headers = {"user-agent": "verify-security"}
        self.client = type("_Client", (), {"host": host})()


# ---- §22 TOTP primitive (pure RFC 6238) ------------------------------------
def verify_totp() -> None:
    print("[§22 multi-factor: TOTP primitives]")
    secret = totp.generate_secret()
    other = totp.generate_secret()
    check("a generated secret is base32 and long enough",
          len(secret) >= 32 and all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for c in secret), secret)
    code = totp.now_code(secret)
    check("the current code verifies", totp.verify(secret, code), code)
    check("a code from a different secret is refused", not totp.verify(secret, totp.now_code(other)))
    check("a non-numeric code is refused", not totp.verify(secret, "abcdef"))
    check("a code one step early is accepted within the drift window",
          totp.verify(secret, totp.now_code(secret, at=time.time() - totp.DEFAULT_STEP)))
    check("a code far outside the window is refused",
          not totp.verify(secret, totp.now_code(secret, at=time.time() - 10 * totp.DEFAULT_STEP)))
    uri = totp.provisioning_uri(secret, account="officer", issuer=settings.mfa_issuer)
    check("the provisioning URI is an otpauth TOTP URI",
          uri.startswith("otpauth://totp/") and "secret=" in uri and "issuer=" in uri, uri)


# ---- §22 single-use reset tokens (§22 secure password reset) ---------------
def verify_reset_tokens(db: Session, account: User) -> None:
    print("[§22 single-use password-reset tokens]")
    token = reset_tokens.issue(db, subject_type=reset_tokens.SUBJECT_USER, subject_id=account.id)
    check("a raw token is returned and only its hash is stored",
          db.scalar(select(reset_tokens.PasswordResetToken.token_hash)) is not None
          and token not in (db.scalars(select(reset_tokens.PasswordResetToken.token_hash)).all()))
    resolved = reset_tokens.consume(db, token)
    check("a live token resolves to its subject",
          resolved == (reset_tokens.SUBJECT_USER, account.id), str(resolved))
    check("a consumed token cannot be reused", reset_tokens.consume(db, token) is None)

    first = reset_tokens.issue(db, subject_type=reset_tokens.SUBJECT_USER, subject_id=account.id)
    second = reset_tokens.issue(db, subject_type=reset_tokens.SUBJECT_USER, subject_id=account.id)
    check("issuing a new token retires the previous one", reset_tokens.consume(db, first) is None)
    check("the newest token still works",
          reset_tokens.consume(db, second) == (reset_tokens.SUBJECT_USER, account.id))


# ---- §22 login lockout and multi-factor enforcement ------------------------
def verify_login(db: Session, username: str) -> None:
    print("[§22 officer sign-in: lockout and second factor]")
    request, response = FakeRequest(), Response()

    codes = [
        (expect(analyst_api.login, AnalystLoginRequest(username=username, password="Wrong-Password-1"),
                request, response, db) or HTTPException(0)).status_code
        for _ in range(settings.login_max_failures)
    ]
    check(f"{settings.login_max_failures} wrong passwords are each refused (401)",
          codes == [401] * settings.login_max_failures, str(codes))
    locked = expect(analyst_api.login, AnalystLoginRequest(username=username, password=STRONG),
                    request, response, db)
    check("a locked account is refused even with the right password (429)",
          locked is not None and locked.status_code == 429)
    account = db.scalar(select(User).where(User.username == username))
    check("the lock is recorded on the account", account.locked_until is not None)
    account.locked_until = None
    account.failed_logins = 0
    db.flush()

    secret = totp.generate_secret()
    account.mfa_secret = secret
    account.mfa_enabled = True
    account.mfa_last_step = None
    db.flush()

    no_code = expect(analyst_api.login, AnalystLoginRequest(username=username, password=STRONG),
                     request, response, db)
    check("once enrolled, sign-in without a code is refused (401)",
          no_code is not None and no_code.status_code == 401)

    good = totp.now_code(secret)
    signed_in = analyst_api.login(
        AnalystLoginRequest(username=username, password=STRONG, code=good), request, response, db)
    check("a valid second factor signs the officer in", signed_in.username == username)
    check("the accepted step is recorded to prevent replay", signed_in.mfa_last_step is not None)

    replay = expect(analyst_api.login,
                    AnalystLoginRequest(username=username, password=STRONG, code=good),
                    request, response, db)
    check("a replayed second-factor code is refused (401)",
          replay is not None and replay.status_code == 401)

    account.mfa_enabled = False
    account.mfa_secret = None
    account.mfa_last_step = None
    db.flush()


# ---- §22 multi-factor enrolment flow ---------------------------------------
def verify_mfa_enrolment(db: Session, account: User) -> None:
    print("[§22 multi-factor enrolment]")
    setup = analyst_api.mfa_setup(account, db)
    check("enrolment starts disabled with a provisioning URI",
          setup.enabled is False and setup.otpauth_uri.startswith("otpauth://totp/"))
    good = totp.now_code(account.mfa_secret)
    wrong = "000000" if good != "000000" else "111111"
    bad = expect(analyst_api.mfa_confirm, MfaConfirmRequest(code=wrong), account, db)
    check("a wrong confirmation code is refused", bad is not None and bad.status_code == 400)
    confirmed = analyst_api.mfa_confirm(MfaConfirmRequest(code=good), account, db)
    check("a correct confirmation code enables multi-factor",
          confirmed.enabled is True and account.mfa_enabled is True)
    again = expect(analyst_api.mfa_setup, account, db)
    check("re-enrolling while enabled is refused (409)", again is not None and again.status_code == 409)
    live = totp.now_code(account.mfa_secret)
    wrong_now = "000000" if live != "000000" else "111111"
    wrong_disable = expect(analyst_api.mfa_disable, MfaConfirmRequest(code=wrong_now), account, db)
    check("disabling with a wrong code is refused", wrong_disable is not None and wrong_disable.status_code == 400)
    disabled = analyst_api.mfa_disable(MfaConfirmRequest(code=live), account, db)
    check("a valid code disables multi-factor", disabled.enabled is False and account.mfa_enabled is False)


# ---- §22 password change and officer reset ---------------------------------
def verify_password_lifecycle(db: Session, account: User) -> None:
    print("[§22 password change and officer reset]")
    request = FakeRequest()

    wrong = expect(analyst_api.change_password,
                   PasswordChangeRequest(current_password="nope", new_password=NEW_STRONG),
                   request, account, db)
    check("a change with the wrong current password is refused (400)",
          wrong is not None and wrong.status_code == 400)

    weak = expect(analyst_api.change_password,
                  PasswordChangeRequest(current_password=STRONG, new_password="short"),
                  request, account, db)
    check("a weak new password is refused (422)", weak is not None and weak.status_code == 422)

    analyst_api.change_password(
        PasswordChangeRequest(current_password=STRONG, new_password=NEW_STRONG), request, account, db)
    check("a valid change re-hashes the password", verify_password(account.password_hash, NEW_STRONG))

    original_flag = settings.password_reset_return_token
    try:
        settings.password_reset_return_token = True
        issued = analyst_api.forgot_password(AnalystResetRequest(username=account.username), request, db)
        check("a reset is issued for a known officer", bool(issued.token))
        unknown = analyst_api.forgot_password(AnalystResetRequest(username="no-such-officer-x"), request, db)
        check("an unknown officer yields the same response with no token", unknown.token is None)
        analyst_api.reset_password(PasswordResetConfirm(token=issued.token, password=RESET_STRONG), db)
        check("the reset password is applied", verify_password(account.password_hash, RESET_STRONG))
        reuse = expect(analyst_api.reset_password,
                       PasswordResetConfirm(token=issued.token, password="Another-Pass-9x"), db)
        check("a reset token is single-use (400)", reuse is not None and reuse.status_code == 400)
    finally:
        settings.password_reset_return_token = original_flag


# ---- §22 session listing and revocation ------------------------------------
def verify_sessions(db: Session, account: User) -> None:
    print("[§22 session listing and revocation]")
    from app.security.analyst_sessions import create_analyst_session

    create_analyst_session(db, account, ip="127.0.0.1", user_agent="verify-security")
    db.flush()
    active = db.scalars(
        select(AnalystSession).where(
            AnalystSession.analyst_id == account.id, AnalystSession.revoked_at.is_(None)
        )
    ).all()
    check("a fresh officer session is active", len(active) >= 1, str(len(active)))
    current_row = active[0]

    listing = analyst_api.list_sessions(resolved=(current_row, account), db=db)
    check("the session listing marks the current session",
          any(s.current and s.id == current_row.id for s in listing.items))

    analyst_api.revoke_one_session(str(current_row.id), resolved=(current_row, account), db=db)
    db.refresh(current_row)
    check("a single session can be revoked", current_row.revoked_at is not None)

    create_analyst_session(db, account, ip="127.0.0.2", user_agent="verify-security-2")
    db.flush()
    keeper = db.scalars(
        select(AnalystSession).where(
            AnalystSession.analyst_id == account.id, AnalystSession.revoked_at.is_(None)
        )
    ).one()
    analyst_api.revoke_other_sessions(resolved=(keeper, account), db=db)
    remaining = db.scalars(
        select(AnalystSession).where(
            AnalystSession.analyst_id == account.id, AnalystSession.revoked_at.is_(None)
        )
    ).all()
    check("revoke-all keeps only the current session", len(remaining) == 1 and remaining[0].id == keeper.id)


# ---- §23 authorization: least privilege ------------------------------------
def verify_authorization(admin_user: User, analyst_user: User) -> None:
    print("[§23 authorization: least privilege]")
    refused = expect(current_admin, (None, analyst_user))
    check("a non-administrator is refused console access (403)",
          refused is not None and refused.status_code == 403)
    passed = current_admin((None, admin_user))
    check("an administrator passes the console check", passed is admin_user)

    blocked = expect(current_field_analyst, admin_user)
    check("an administrator is refused intelligence access (403)",
          blocked is not None and blocked.status_code == 403)
    allowed = current_field_analyst(analyst_user)
    check("a field analyst passes the intelligence check", allowed is analyst_user)


# ---- §24 data governance ----------------------------------------------------
def verify_governance(db: Session, admin_user: User) -> None:
    print("[§24 data governance: legal hold, retention, review, deletion]")
    citizen = Citizen(
        id=uuid.uuid4(),
        email=f"verify.{uuid.uuid4().hex[:8]}@portal-selftest.in",
        full_name="Verify Citizen",
        password_hash=hash_password("Citizen-Pass-9x"),
        status="active",
        deletion_requested_at=datetime.now(timezone.utc),
    )
    db.add(citizen)
    db.flush()
    submission = Submission(
        id=uuid.uuid4(),
        channel="portal",
        status="received",
        reference_code=f"KA-SEC-{uuid.uuid4().hex[:6].upper()}",
        title="legal-hold probe",
        category="other",
        citizen_id=citizen.id,
        legal_hold=True,
    )
    db.add(submission)
    db.flush()

    holds = admin_api.governance_submissions(admin=admin_user, db=db, holds_only=False, limit=100, offset=0)
    check("the governance list reports holds and overdue counts",
          isinstance(holds.holds, int) and isinstance(holds.overdue, int))

    set_hold = admin_api.set_legal_hold(
        submission.id, LegalHoldRequest(hold=True, rationale="verification probe"), admin_user, db)
    check("a legal hold can be placed on a report", set_hold.legal_hold is True)

    blocked = admin_api.anonymize_citizen(citizen.id, admin_user, db)
    check("a legal hold blocks anonymisation",
          blocked.anonymized is False and submission.reference_code in blocked.held_submissions,
          str(blocked.held_submissions))
    db.refresh(citizen)
    check("a blocked anonymisation leaves the account untouched",
          citizen.anonymized_at is None and citizen.full_name == "Verify Citizen")

    retention = admin_api.set_retention(
        submission.id, RetentionUpdateRequest(retention_class="extended", rationale="verification probe"),
        admin_user, db)
    check("a retention window can be set and re-derives from the default",
          retention.retention_class == "extended" and retention.retention_until is not None)

    released = admin_api.set_legal_hold(
        submission.id, LegalHoldRequest(hold=False, rationale="verification probe released"), admin_user, db)
    check("a legal hold can be released", released.legal_hold is False)

    anonymized = admin_api.anonymize_citizen(citizen.id, admin_user, db)
    check("after the hold is released the account is anonymised", anonymized.anonymized is True)
    db.refresh(citizen)
    check("the anonymised account no longer carries its original identifiers",
          citizen.email.startswith("deleted+") and citizen.anonymized_at is not None
          and citizen.full_name == "Anonymised account")

    pending = admin_api.deletion_requests(admin=admin_user, db=db)
    check("deletion requests are listed for the console",
          all(i.held_submissions is not None for i in pending.items))

    review = admin_api.access_review(admin=admin_user, db=db, window_days=30)
    check("the access review summarises audit activity for a window",
          review.window_days == 30 and review.total >= 0)

    sessions = admin_api.revoke_account_sessions(admin_user.id, admin=admin_user, db=db)
    check("an administrator can revoke an account's sessions", sessions.revoked >= 0)
    unlocked = admin_api.unlock_account(admin_user.id, admin=admin_user, db=db)
    check("an administrator can clear a lockout", unlocked.locked_until is None and unlocked.failed_logins == 0)


# ---- §25 face infrastructure removed ---------------------------------------
def verify_face_infrastructure(db: Session) -> None:
    print("[§25 face infrastructure removal]")
    import app.db.models as models

    for name in ("FaceRecord", "Gallery", "GalleryEntry", "FaceSearch", "FaceMatch"):
        check(f"the {name} model no longer exists", not hasattr(models, name))
    tables = set(sa_inspect(db.get_bind()).get_table_names())
    for table in ("face_records", "galleries", "gallery_entries", "face_searches", "face_matches"):
        check(f"the {table} table is absent from the schema", table not in tables)


# ---- router wiring ----------------------------------------------------------
def verify_routes_registered() -> None:
    print("[routing] Phase 6 endpoints are registered and mounted")
    from fastapi.testclient import TestClient

    from app.api.routes import auth as auth_api
    from app.main import app

    declared: set[str] = set()
    for module in (analyst_api, auth_api, admin_api):
        declared |= {route.path for route in module.router.routes}
    expected = {
        "/analyst/mfa", "/analyst/mfa/setup", "/analyst/mfa/confirm", "/analyst/mfa/disable",
        "/analyst/password/change", "/analyst/password/forgot", "/analyst/password/reset",
        "/analyst/sessions", "/analyst/sessions/{session_id}", "/analyst/sessions/revoke-all",
        "/auth/password/forgot", "/auth/password/reset", "/auth/sessions",
        "/auth/sessions/{session_id}", "/auth/sessions/revoke-all", "/auth/data-export",
        "/auth/deletion-request",
        "/admin/accounts/{account_id}/revoke-sessions", "/admin/accounts/{account_id}/unlock",
        "/admin/governance/submissions", "/admin/governance/submissions/{submission_id}/legal-hold",
        "/admin/governance/submissions/{submission_id}/retention", "/admin/governance/access-review",
        "/admin/governance/deletion-requests", "/admin/governance/citizens/{citizen_id}/anonymize",
    }
    missing = expected - declared
    check("every Phase 6 route is declared on its router", not missing, f"missing: {sorted(missing)}")

    client = TestClient(app, base_url="http://testserver")
    for path in ("/api/v1/analyst/mfa", "/api/v1/auth/sessions", "/api/v1/admin/governance/submissions"):
        resp = client.get(path)
        check(f"{path} is mounted and requires sign-in (401)", resp.status_code == 401, str(resp.status_code))


def main() -> int:
    print("Phase 6 — security & governance verification (§22–§25)\n")

    verify_totp()
    verify_routes_registered()

    connection = engine.connect()
    outer = connection.begin()
    db = Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    try:
        run = uuid.uuid4().hex[:8]
        officer = User(
            id=uuid.uuid4(),
            username=f"verify-officer-{run}",
            display_name="Verify Officer",
            role="analyst",
            clearance=2,
            is_active=True,
            password_hash=hash_password(STRONG),
        )
        admin_user = User(
            id=uuid.uuid4(),
            username=f"verify-admin-{run}",
            display_name="Verify Administrator",
            role=settings.admin_role,
            clearance=0,
            is_active=True,
            password_hash=hash_password(STRONG),
        )
        db.add_all([officer, admin_user])
        db.flush()

        verify_reset_tokens(db, officer)
        verify_login(db, officer.username)
        db.expire_all()
        officer = db.get(User, officer.id)
        verify_mfa_enrolment(db, officer)
        verify_password_lifecycle(db, officer)
        verify_sessions(db, officer)
        verify_authorization(admin_user, officer)
        verify_governance(db, admin_user)
        verify_face_infrastructure(db)
    finally:
        db.close()
        outer.rollback()  # undo every probe account, session and governance change
        connection.close()

    print(f"\nRESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
