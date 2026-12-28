from datetime import datetime
from uuid import uuid4

import pytest
from flask import request, request_started, session

from payables import batches
from payables.app import _build_app, create_app
from payables.calendar import SP
from payables.db import connect
from payables.seed import DEMO_USERS, seed


class Run:
    def __init__(self, db, dsn):
        self.db = db
        self.app = create_app(dsn)
        self.app.testing = True
        self.now = datetime(2026, 12, 24, 12, tzinfo=SP)
        self.app.config["QUOTE_CLOCK"] = lambda: self.now
        self.client = self.app.test_client()
        self.login("operator")

    def login(self, role, client=None):
        client = client or self.client
        if role == "backup":
            user, email, role = "backup", "backup@clara.test", "approver"
        else:
            user, email = DEMO_USERS[role]
        with client.session_transaction() as session:
            session.update(
                company_id="clara-demo",
                user_id=user,
                role=role,
                email=email,
                csrf_token="private-batch-token",
            )
        return client

    def post(self, path, client=None, **fields):
        return (client or self.client).post(
            path, data={"csrf_token": "private-batch-token", **fields}
        )

    def review(
        self,
        ids=("bill-1", "bill-2"),
        prior="",
        requested="2026-12-24",
        *,
        week="2026-12-21",
    ):
        key = uuid4()
        response = self.post(
            "/weekly/review",
            week_start=week,
            requested_date=requested,
            request_id=str(key),
            prior_batch_id=prior,
            bill_id=list(ids),
        )
        assert response.status_code == 303, response.text
        (batch_id,) = self.db.execute(
            "SELECT batch_id FROM payment_batches WHERE request_id=%s", (key,)
        ).fetchone()
        self.db.commit()
        return batch_id

    def code(self, bid, action="submit", client=None):
        response = self.post(f"/batches/{bid}/code", client, action=action)
        assert response.status_code == 200, response.text
        data = response.json
        return {
            "action": action,
            "challenge_id": data["challenge_id"],
            "code": data["mock_code"],
        }

    def confirm(self, bid, form, client=None):
        return self.post(f"/batches/{bid}/confirm", client, **form)

    def policy(self, rule):
        self.db.execute(
            "UPDATE companies SET approval_rule=%s, approver_user_id=%s WHERE company_id='clara-demo'",
            (rule, "demo-002" if rule == "one_approver" else None),
        )
        self.db.commit()

    def fault(self, bill_id, outcome):
        self.db.execute(
            "INSERT INTO mock_payment_outcomes VALUES ('clara-demo',%s,%s)",
            (bill_id, outcome),
        )
        self.db.commit()


@pytest.fixture
def sends():
    # Count actual HTTP calls, even if a repeated key would reuse the same receipt.
    amounts = []

    def record(sender, **kwargs):
        if request.path == "/mock-registry/boletos/pay":
            amounts.append(request.json["amount_centavos"])

    with request_started.connected_to(record):
        yield amounts


@pytest.fixture
def run(db, database_url):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true;
        INSERT INTO users (company_id,user_id,email,role,password_hash)
            SELECT company_id,'backup','backup@clara.test',role,password_hash
            FROM users WHERE role='approver';
    """)
    db.commit()
    return Run(db, database_url)


@pytest.fixture
def mobile_client(run, database_url):
    # One launcher, independent cookie jars, same challenge issuer.
    app = _build_app(database_url, mobile=True)
    app.config.update(TESTING=True, QUOTE_CLOCK=lambda: run.now)
    run.app = app
    run.client = run.login("operator", app.test_client())
    return app.test_client()


@pytest.fixture
def other_operator(run, db):
    db.execute("""INSERT INTO users (company_id,user_id,email,role,password_hash)
        SELECT company_id,'operator-2','operator2@clara.test',role,password_hash
        FROM users WHERE user_id='demo-001'""")
    db.commit()
    client = run.login("operator", run.app.test_client())
    with client.session_transaction() as state:
        state.update(user_id="operator-2", email="operator2@clara.test")
    return client


@pytest.fixture
def reserved(run, database_url):
    # Interrupt the HTTP handler after commit, before transferring send permission.
    def reserve(bid, form):
        with run.client.session_transaction() as state:
            identity = dict(state)
        with run.app.test_request_context(
            method="POST", data={**form, "csrf_token": identity["csrf_token"]}
        ):
            session.update(identity)
            with connect(database_url) as conn:
                claims = batches.handle(conn, "clara-demo", bid, "confirm")
        assert isinstance(claims, list), claims
        return claims

    return reserve
