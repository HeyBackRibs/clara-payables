"""The web form and local JSON adapter authenticate the same demo identities."""

import secrets

from flask import abort, session
from werkzeug.security import check_password_hash, generate_password_hash

from .db import connect

COMPANY = "clara-demo"
ROLES = ("operator", "approver", "admin")
_DUMMY_HASH = generate_password_hash(secrets.token_urlsafe())


def csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe()
    return session["csrf_token"]


def sign_in(dsn, email, role, password) -> str | None:
    if "\x00" in email or "\x00" in role:
        abort(400)
    with connect(dsn) as conn:
        row = conn.execute(
            """SELECT u.password_hash, u.user_id, u.email, u.role, c.name
               FROM public.users u JOIN public.companies c USING (company_id)
               WHERE u.company_id = %s AND u.email = %s AND u.role = %s AND u.active""",
            (COMPANY, email, role),
        ).fetchone()
    if not check_password_hash(row[0] if row else _DUMMY_HASH, password) or not row:
        return None
    if role not in ROLES:
        return None
    session.clear()
    session.update(company_id=COMPANY, user_id=row[1], email=row[2], role=row[3])
    return row[4]


def member(conn, *, writing=False):
    return conn.execute(
        """SELECT c.name, u.email, u.role,
                  c.ap_scheduled_payments_enabled AND EXISTS (
                      SELECT FROM public.global_flags WHERE ap_scheduled_payments_enabled
                  )
           FROM public.users u JOIN public.companies c USING (company_id)
           WHERE u.company_id = %s AND u.user_id = %s AND u.role = %s
             AND u.email = %s AND u.active"""
        + (" FOR SHARE OF u" if writing else ""),
        (COMPANY, session["user_id"], session["role"], session["email"]),
    ).fetchone()
