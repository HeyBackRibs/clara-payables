import re

import pytest
from flask import template_rendered
from flask.testing import FlaskClient
from psycopg import Connection
from werkzeug.test import TestResponse

from payables.app import create_app
from payables.seed import seed


@pytest.fixture
def client(db: Connection, database_url: str) -> FlaskClient:
    seed(db)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    return app.test_client()


def _token(page: TestResponse) -> str:
    field = re.search(
        r"""<input\b(?=[^>]*name=["']csrf_token["'])[^>]*value=["']([^"']+)["']""",
        page.text,
    )
    assert field
    return field[1]


def _credentials(client: FlaskClient, role: str = "operator") -> dict[str, str]:
    return {
        "csrf_token": _token(client.get("/login")),
        "email": f"{role}@clara.test",
        "role": role,
        "password": "clara-demo",
    }


def _assert_signed_out(client: FlaskClient) -> None:
    response = client.get("/")
    assert response.status_code == 302
    assert response.location == "/login"


@pytest.mark.parametrize("role", ["operator", "approver", "admin"])
def test_login_and_logout(client: FlaskClient, role: str) -> None:
    _assert_signed_out(client)
    form = _credentials(client, role)
    response = client.post("/login", data=form)
    assert response.status_code == 303 and response.location == "/"
    assert "HttpOnly" in response.headers["Set-Cookie"]
    assert "SameSite=Strict" in response.headers["Set-Cookie"]
    page = client.get("/")
    assert page.status_code == 200 and page.cache_control.no_store
    assert "Atlas Comércio" in page.text and form["email"] in page.text
    token = _token(page)
    assert token != form["csrf_token"]
    assert client.get("/logout").status_code == 405
    assert client.post("/logout", data=form).status_code == 403
    assert client.get("/").status_code == 200
    response = client.post("/logout", data={"csrf_token": token})
    assert response.status_code == 303 and response.location == "/login"
    _assert_signed_out(client)


def test_rejects_invalid_credentials_and_csrf(client: FlaskClient) -> None:
    form = _credentials(client)
    for token in (None, "incorrect", "inválido"):
        assert (
            client.post("/login", data={**form, "csrf_token": token}).status_code == 403
        )
    for change in (
        {"password": "wrong"},
        {"role": "admin"},
        {"email": "absent@clara.test"},
    ):
        response = client.post("/login", data=form | change)
        assert response.status_code == 401
        assert "Invalid email, password or role." in response.text
    _assert_signed_out(client)


@pytest.mark.parametrize(
    ("active", "email"),
    [(False, "operator@clara.test"), (True, "new@clara.test")],
)
def test_revalidates_membership(
    client: FlaskClient, db: Connection, active: bool, email: str
) -> None:
    form = _credentials(client)
    assert client.post("/login", data=form).status_code == 303
    db.execute(
        """UPDATE users SET active = %s, email = %s
           WHERE company_id = 'clara-demo' AND email = 'operator@clara.test'""",
        (active, email),
    )
    db.commit()
    _assert_signed_out(client)
    assert client.post("/login", data=_credentials(client)).status_code == 401


def test_session_tracks_individual_operator(
    client: FlaskClient, db: Connection
) -> None:
    db.execute(
        """INSERT INTO users (company_id, user_id, email, role, password_hash)
           SELECT company_id, 'person-42', 'second@clara.test', role, password_hash
           FROM users WHERE company_id = 'clara-demo' AND email = 'operator@clara.test'"""
    )
    db.commit()
    form = _credentials(client) | {"email": "second@clara.test", "user_id": "admin"}
    assert client.post("/login", data=form | {"role": "admin"}).status_code == 401
    _assert_signed_out(client)
    assert client.post("/login", data=form).status_code == 303
    with client.session_transaction() as session:
        assert (session["user_id"], session["role"]) == ("person-42", "operator")
    assert "second@clara.test" in client.get("/").text

    db.execute(
        """UPDATE users SET user_id = 'person-43'
           WHERE company_id = 'clara-demo' AND email = 'second@clara.test'"""
    )
    db.commit()
    _assert_signed_out(client)


def test_role_change_requires_new_login(client: FlaskClient, db: Connection) -> None:
    form = _credentials(client)
    assert client.post("/login", data=form).status_code == 303
    with client.session_transaction() as session:
        user_id = session["user_id"]
    db.execute(
        """UPDATE users SET role = 'admin'
           WHERE company_id = 'clara-demo' AND email = 'operator@clara.test'"""
    )
    db.commit()
    _assert_signed_out(client)
    form = _credentials(client)
    assert client.post("/login", data=form).status_code == 401
    assert client.post("/login", data=form | {"role": "admin"}).status_code == 303
    assert client.get("/").status_code == 200
    with client.session_transaction() as session:
        assert (session["user_id"], session["role"]) == (user_id, "admin")


def test_session_without_user_id_requires_login(client: FlaskClient) -> None:
    assert client.post("/login", data=_credentials(client)).status_code == 303
    with client.session_transaction() as session:
        del session["user_id"]
    _assert_signed_out(client)


def test_tenant_boundaries(client: FlaskClient, db: Connection) -> None:
    db.execute("SET LOCAL history.importing = 'on'")
    db.execute(
        """INSERT INTO history.companies VALUES
           ('history-only', '00000000000000', 'retail', 'small', 5, 'two_approvers', false)"""
    )
    db.execute(
        """INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
                  approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
           SELECT 'foreign', 'Other company', '12345678000195', segment, size, 1,
                  'none', false, daily_limit_centavos, 0
           FROM companies WHERE company_id = 'clara-demo'"""
    )
    db.execute(
        """INSERT INTO users (company_id, user_id, email, role, password_hash)
           SELECT 'foreign', user_id, 'foreign@clara.test', role, password_hash
           FROM users WHERE company_id = 'clara-demo' AND email = 'operator@clara.test'"""
    )
    db.execute(
        """INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
                  due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
           SELECT 'foreign', bill_id, type, source, payment_code, canonical_payment_code,
                  due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document
           FROM bills WHERE company_id = 'clara-demo' AND type = 'boleto' LIMIT 1"""
    )
    db.execute(
        """INSERT INTO payments (payment_id, company_id, bill_id, idempotency_key,
               payload_hash, requester_user_id, amount_centavos, rail, entry_channel, status)
           SELECT 'other-payment', b.company_id, bill_id, 'other-key', 'other-terms',
                  u.user_id, b.amount_centavos, 'boleto', 'web', 'DRAFT'
           FROM bills b JOIN users u USING (company_id)
           WHERE b.company_id = 'foreign'"""
    )
    db.commit()
    form = _credentials(client)
    assert (
        client.post("/login", data={**form, "email": "foreign@clara.test"}).status_code
        == 401
    )
    for company in ("foreign", "history-only"):
        assert (
            client.post("/login", data={**form, "company_id": company}).status_code
            == 403
        )
        _assert_signed_out(client)
    assert client.post("/login", data=form).status_code == 303
    rendered: dict[str, object] = {}

    def capture(sender: object, context: dict[str, object], **extra: object) -> None:
        rendered.update(context)

    with template_rendered.connected_to(capture, client.application):
        page = client.get("/")
    assert rendered["counts"] == {"overview": 0, "pending": 0, "drafts": 0}
    assert rendered["role"] == "operator"
    assert "Other company" not in page.text
    for company in ("foreign", "history-only"):
        assert client.get("/", query_string={"company_id": company}).status_code == 403
        assert client.get("/", headers={"X-Company-Id": company}).status_code == 403
        data = {"csrf_token": _token(page), "company_id": company}
        assert client.post("/logout", data=data).status_code == 403
        assert client.get("/").status_code == 200
    with client.session_transaction() as session:
        session.update(company_id="foreign", email="foreign@clara.test")
    _assert_signed_out(client)
