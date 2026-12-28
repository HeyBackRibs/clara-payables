import pytest

from payables.app import _build_app
from payables.seed import DEMO_USERS, seed
from tests.mobile_helpers import API, login

SESSION = f"{API}/session"
LOGIN = f"{API}/login"
LOGOUT = f"{API}/logout"
ACCOUNT = f"{API}/account"


@pytest.fixture
def client(db, database_url):
    seed(db)
    db.commit()
    app = _build_app(database_url, mobile=True)
    app.testing = True
    return app.test_client()


def _denied(response, status):
    assert response.status_code == status and response.cache_control.no_store
    assert set(response.json) == {"error", "message"}
    assert not response.location and "clara-demo" not in response.text


@pytest.mark.preflight
def test_bootstrap_sign_in_and_sign_out(client):
    _denied(client.get(ACCOUNT), 401)
    bootstrap = client.get(SESSION)
    assert bootstrap.cache_control.no_store and bootstrap.json["user"] is None
    assert set(bootstrap.json["presets"]) == {"operator", "approver", "admin"}
    before = {"X-CSRF-Token": bootstrap.json["csrf_token"]}
    credentials = {"role": "operator", **bootstrap.json["presets"]["operator"]}
    _denied(client.post(LOGIN, json=credentials), 403)
    _denied(
        client.post(LOGIN, headers=before, json=credentials | {"role": "admin"}), 401
    )
    _denied(
        client.post(LOGIN, headers=before, json=credentials | {"password": "bad"}), 401
    )
    signed_in = client.post(LOGIN, headers=before, json=credentials)
    assert signed_in.status_code == 200 and signed_in.cache_control.no_store
    assert "HttpOnly" in signed_in.headers["Set-Cookie"]
    assert "SameSite=Strict" in signed_in.headers["Set-Cookie"]
    after = {"X-CSRF-Token": signed_in.json["csrf_token"]}
    assert before != after
    assert (
        signed_in.json
        == client.get(SESSION).json
        == {
            "user": {
                "user_id": "demo-001",
                "role": "operator",
                "email": "operator@clara.test",
                "company_name": "Atlas Comércio",
            },
            "csrf_token": after["X-CSRF-Token"],
        }
    )
    _denied(client.post(LOGOUT, headers=before, json={}), 403)
    _denied(
        client.post(
            LOGIN,
            headers=after,
            json=credentials | {"role": "admin", "email": "admin@clara.test"},
        ),
        409,
    )
    assert client.get(SESSION).json["user"]["role"] == "operator"
    assert client.post(LOGOUT, headers=after, json={}).json == {"user": None}
    _denied(client.get(ACCOUNT), 401)
    fresh = client.get(SESSION).json
    assert fresh["user"] is None and fresh["csrf_token"] not in {
        before["X-CSRF-Token"],
        after["X-CSRF-Token"],
    }


def test_no_identity_or_tenant_overrides(client):
    bootstrap = client.get(SESSION).json
    headers = {"X-CSRF-Token": bootstrap["csrf_token"]}
    credentials = {"role": "operator", **bootstrap["presets"]["operator"]}
    for override in (
        {"company_id": "other"},
        {"user_id": "demo-003"},
        {"entry_channel": "web"},
    ):
        response = client.post(LOGIN, headers=headers, json=credentials | override)
        _denied(response, 403 if "company_id" in override else 400)
    assert client.get(SESSION).json["user"] is None
    signed_in = login(client)
    _denied(client.get(f"{ACCOUNT}?company_id=other"), 403)
    _denied(client.get(ACCOUNT, headers={"X-Company-Id": "other"}), 403)
    _denied(
        client.post(
            f"{API}/demo/fund", headers=signed_in, json={"company_id": "other"}
        ),
        403,
    )
    assert client.get(ACCOUNT).json["posted_balance_centavos"] == "20000"


def test_mobile_and_browser_session_boundaries(client):
    headers = login(client, "admin")
    assert client.get("/account/reconciliation.csv").status_code == 403
    assert (
        client.post(
            "/approval-settings",
            data={"csrf_token": headers["X-CSRF-Token"], "approval_rule": "none"},
        ).status_code
        == 403
    )
    _denied(client.get(f"{API}/approval-settings"), 404)
    _denied(client.get(LOGOUT), 405)
    browser = client.application.test_client()
    browser.get("/login")
    with browser.session_transaction() as state:
        token = state["csrf_token"]
    assert (
        browser.post(
            "/login",
            data={
                "csrf_token": token,
                "email": DEMO_USERS["admin"][1],
                "role": "admin",
                "password": "clara-demo",
            },
        ).status_code
        == 303
    )
    _denied(browser.get(ACCOUNT), 403)
    assert browser.get("/account/reconciliation.csv").status_code == 200


@pytest.mark.parametrize("resource", ["payments", "batches"])
@pytest.mark.parametrize("action", ["confirm", "reject"])
def test_pre_handler_denial_is_distinct_from_an_interrupted_decision(
    client, db, resource, action
):
    path = f"{API}/{resource}/pending/{action}"
    guest = client.get(SESSION).json["csrf_token"]
    missing = client.post(path, json={}, headers={"X-CSRF-Token": guest})
    assert (missing.status_code, missing.json["error"]) == (401, "DECISION_NOT_STARTED")
    login(client, "approver")
    stale = client.post(path, json={}, headers={"X-CSRF-Token": guest})
    assert (stale.status_code, stale.json["error"]) == (403, "DECISION_NOT_STARTED")
    assert db.execute("SELECT count(*) FROM boundary_audit_logs").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM authorization_receipts").fetchone() == (0,)


def test_duplicate_keys_and_invalid_bodies_never_change_balance(client, db):
    headers = login(client)
    path = f"{API}/demo/fund"
    key = '"request_id":"d0cd3422-44e2-4a52-af1e-3849df81eb82"'
    for body in (
        "{" + key + "," + key + "}",
        "{",
        "null",
        '{"request_id":1}',
        r'{"request_id":"\ud800"}',
        '{"request_id":{}}',
    ):
        _denied(
            client.post(
                path, headers=headers, data=body, content_type="application/json"
            ),
            400,
        )
    _denied(client.post(path, data={"csrf_token": headers["X-CSRF-Token"]}), 403)
    _denied(
        client.post(
            path, headers=headers, data="x" * 16385, content_type="application/json"
        ),
        413,
    )
    assert db.execute("SELECT entry_id FROM ledger_entries").fetchall() == [
        ("demo-funding",)
    ]
    assert not db.execute("SELECT 1 FROM boundary_audit_logs").fetchone()


@pytest.mark.parametrize(
    "change", ["active=false", "role='admin'", "email='new@clara.test'"]
)
def test_changed_operator_cannot_fund(client, db, change):
    headers = login(client)
    db.execute(f"UPDATE users SET {change} WHERE role='operator'")
    db.commit()
    _denied(
        client.post(
            f"{API}/demo/fund",
            headers=headers,
            json={"request_id": "d0cd3422-44e2-4a52-af1e-3849df81eb82"},
        ),
        401,
    )
    assert client.get(SESSION).json["user"] is None
    assert db.execute("SELECT entry_id FROM ledger_entries").fetchall() == [
        ("demo-funding",)
    ]
