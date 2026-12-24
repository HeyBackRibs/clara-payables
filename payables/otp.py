"""Mock payment codes. The caller holds the company and target locks."""

import hmac
import secrets
from datetime import datetime, timedelta
from typing import LiteralString
from uuid import UUID, uuid4

from flask import current_app
from psycopg import Connection, sql
from psycopg.rows import dict_row

from .decisions import DecisionError


def _mock_code() -> str:
    return f"{secrets.randbelow(100_000):05d}"


def _digest(challenge_id: UUID, code: str) -> bytes:
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return hmac.digest(
        key, b"payment-otp:" + challenge_id.bytes + code.encode("ascii"), "sha256"
    )


def matches(challenge_id: UUID, code: str, digest: bytes) -> bool:
    return (
        len(code) == 5
        and code.isascii()
        and code.isdigit()
        and hmac.compare_digest(digest, _digest(challenge_id, code))
    )


def _target(statement: LiteralString, batch: bool) -> sql.Composed:
    return sql.SQL(statement).format(
        target=sql.Identifier("batch_id" if batch else "payment_id")
    )


def issue(
    conn: Connection,
    company: str,
    payment_id: str,
    user: str,
    action: str,
    quote_id: UUID | str | None,
    terms_hash: str,
    now: datetime,
    *,
    batch: bool = False,
) -> dict[str, str]:
    challenge_id = uuid4()
    code = _mock_code()
    expires = now + timedelta(seconds=120)
    issued = conn.execute(
        _target(
            """INSERT INTO public.payment_otp AS otp
               (company_id, {target}, user_id, action, challenge_id, quote_id, terms_hash,
                code_digest, expires_at_sp)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (company_id, {target}) DO UPDATE SET
                   user_id = excluded.user_id, action = excluded.action,
                   challenge_id = excluded.challenge_id, quote_id = excluded.quote_id,
                   terms_hash = excluded.terms_hash, code_digest = excluded.code_digest,
                   expires_at_sp = excluded.expires_at_sp,
                   failures = CASE WHEN otp.locked_until_sp IS NULL THEN otp.failures ELSE 0 END,
                   locked_until_sp = NULL
               WHERE otp.locked_until_sp IS NULL OR otp.locked_until_sp <= %s""",
            batch,
        ),
        (
            company,
            payment_id,
            user,
            action,
            challenge_id,
            quote_id,
            terms_hash,
            _digest(challenge_id, code),
            expires,
            now,
        ),
    )
    if not issued.rowcount:
        raise DecisionError("OTP_LOCKED", 423)
    return {
        "challenge_id": str(challenge_id),
        "mock_code": code,
        "expires_at_sp": expires.isoformat(),
    }


def verify(
    conn: Connection,
    company: str,
    payment_id: str,
    user: str,
    action: str,
    challenge_id: UUID | str,
    code: str,
    quote_id: UUID | str | None,
    terms_hash: str,
    now: datetime,
    *,
    batch: bool = False,
) -> bytes:
    with conn.cursor(row_factory=dict_row) as cur:
        otp = cur.execute(
            _target(
                """SELECT user_id, action, challenge_id, quote_id::text, terms_hash, code_digest,
                          expires_at_sp, failures, locked_until_sp
                   FROM public.payment_otp WHERE company_id = %s AND {target} = %s""",
                batch,
            ),
            (company, payment_id),
        ).fetchone()
    if otp and otp["locked_until_sp"] and now < otp["locked_until_sp"]:
        raise DecisionError("OTP_LOCKED", 423)
    if (
        not otp
        or not otp["challenge_id"]
        or str(otp["challenge_id"]) != str(challenge_id)
        or otp["user_id"] != user
        or otp["action"] != action
    ):
        raise DecisionError("STALE_OTP")
    current_quote = str(quote_id) if quote_id is not None else None
    if otp["terms_hash"] != terms_hash or otp["quote_id"] != current_quote:
        invalidate(conn, company, payment_id, user, challenge_id, batch=batch)
        raise DecisionError("STALE_OTP")
    if now >= otp["expires_at_sp"]:
        raise DecisionError("OTP_EXPIRED")
    if not matches(otp["challenge_id"], code, otp["code_digest"]):
        locked = otp["failures"] == 2
        conn.execute(
            _target(
                """UPDATE public.payment_otp SET failures = failures + 1, locked_until_sp = %s
                   WHERE company_id = %s AND {target} = %s""",
                batch,
            ),
            (now + timedelta(minutes=15) if locked else None, company, payment_id),
        )
        if locked:
            raise DecisionError("OTP_LOCKED", 423)
        raise DecisionError("INVALID_OTP", 400)
    reset(conn, company, payment_id, batch=batch)
    return otp["code_digest"]


def invalidate(
    conn: Connection,
    company: str,
    payment_id: str,
    user: str,
    challenge_id: UUID | str,
    *,
    batch: bool = False,
) -> None:
    conn.execute(
        _target(
            """UPDATE public.payment_otp SET challenge_id = NULL, code_digest = NULL
               WHERE company_id = %s AND {target} = %s AND user_id = %s
                 AND challenge_id::text = %s""",
            batch,
        ),
        (company, payment_id, user, str(challenge_id)),
    )


def reset(
    conn: Connection, company: str, payment_id: str, *, batch: bool = False
) -> None:
    conn.execute(
        _target(
            "DELETE FROM public.payment_otp WHERE company_id = %s AND {target} = %s",
            batch,
        ),
        (company, payment_id),
    )
