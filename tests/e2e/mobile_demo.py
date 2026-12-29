"""Opt-in simulator qualification. Run explicitly with MAESTRO_DEVICE and Metro."""

import os
import socket
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from flask import request
from playwright.sync_api import expect

from payables.balances import balance
from tests.batches.test_outcomes import _completed, _member
from tests.e2e.test_batches import _enable_execution, _results, _submit
from tests.mobile_helpers import API

ROOT = Path(__file__).resolve().parents[2]
# The compiled demo uses this loopback port. Never attach to a running workspace.
pytestmark = pytest.mark.parametrize("mobile_server", [8003], indirect=True)


def _maestro(flow, **variables):
    device = os.environ.get("MAESTRO_DEVICE")
    if not device:
        pytest.fail("Set MAESTRO_DEVICE to the simulator UDID or emulator serial")
    args = ["maestro", "--device", device, "--no-ansi", "test"]
    for key, value in variables.items():
        args.extend(["-e", f"{key}={value}"])
    subprocess.run(
        [*args, f"mobile/maestro/{flow}.yaml"], cwd=ROOT, timeout=180, check=True
    )


def _funds(db, posted, held=0):
    assert balance(db, "clara-demo") == {
        "posted_balance_centavos": posted,
        "active_holds_centavos": held,
        "available_balance_centavos": posted - held,
    }


@pytest.mark.parametrize(
    "flow", ["home", "account-payments", "barcode", "individual", "approvals", "weekly"]
)
def test_native_flow(mobile_server, db, registry_sends, flow):
    app, _ = mobile_server
    lookups = []
    if flow == "account-payments":
        db.execute((ROOT / "fixtures/dashboard.sql").read_text(encoding="utf-8"))
    elif flow == "barcode":

        @app.before_request
        def record_lookup():
            if request.path.endswith("/lookup"):
                lookups.append(request.json)
    elif flow != "home":
        _enable_execution(db)
        if flow == "individual":
            db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled=true")
            db.execute("UPDATE companies SET ap_scheduled_payments_enabled=true")
    db.commit()
    before = db.execute("SELECT * FROM ledger_entries ORDER BY entry_id").fetchall()
    camera = flow == "barcode" and os.environ.get("CAMERA_SCAN") == "1"
    _maestro(flow, **({"CAMERA_SCAN": "1"} if camera else {}))
    assert not registry_sends
    assert not db.execute("SELECT FROM adapter_acceptance").fetchall()
    after = db.execute("SELECT * FROM ledger_entries ORDER BY entry_id").fetchall()
    if flow == "account-payments":
        assert len(after) == len(before) + 1 and all(row in after for row in before)
        assert db.execute("""SELECT count(*) FROM ledger_entries
            WHERE entry_type='FUNDING' AND entry_id<>'demo-funding'
              AND amount_centavos BETWEEN 20000 AND 50000""").fetchone() == (1,)
        return
    assert after == before
    rows = db.execute(
        "SELECT entry_channel,status,rejection_code FROM payments"
    ).fetchall()
    if flow in ("home", "barcode"):
        assert rows == []
        if flow == "barcode":
            assert lookups == [
                {"payment_code": "00090000010000000000000000000018616670000010001"}
            ]
    elif flow == "individual":
        assert rows == [("mobile", "PENDING_APPROVAL", None)]
    else:
        if flow == "weekly":
            ((status, count),) = db.execute(
                "SELECT status,item_count FROM payment_batches"
            ).fetchall()
            assert status == "REJECTED" and 7 <= count <= 12
        else:
            count = 1
        assert rows == [("mobile", "REJECTED", "DUPLICATE")] * count


@pytest.mark.parametrize("case", ["lost", "reject", "expired", "refusal", "timeout"])
def test_web_to_phone(mobile_server, site, db, registry_sends, case):
    app, _ = mobile_server
    outcome = {"timeout": "REGISTRY_TIMEOUT", "refusal": "INVALID_PAYEE_DATA"}.get(
        case, "PAID"
    )
    dialog = _submit(site, db, outcome)
    expect(dialog.get_by_role("heading", name="Pending approval")).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    site.page.wait_for_url("**/?tab=pending")
    ((bid,),) = db.execute("SELECT batch_id FROM payment_batches").fetchall()
    path = f"{API}/batches/{bid}"
    _funds(db, 20000)
    assert not registry_sends
    dropped = []
    restarted = False

    @app.after_request
    def interrupt(response):
        nonlocal restarted
        if response.status_code != 200:
            return response
        if case == "expired" and request.path == f"{path}/code":
            site.now += timedelta(seconds=121)
        if case == "lost" and not restarted:
            if dropped and request.path == f"{API}/session":
                restarted = True
            elif request.path == f"{path}/confirm" or (
                dropped and request.path == path
            ):
                # Close before HTTP headers. The OS may retry a GET on a broken connection.
                request.environ["werkzeug.socket"].shutdown(socket.SHUT_RDWR)
                dropped.append(request.method)
        return response

    _maestro("handoff", CASE=case)
    if case == "lost":
        assert restarted and dropped[:2] == ["POST", "GET"]
        assert dropped.count("POST") == 1
    assert db.execute("SELECT entry_channel FROM payments").fetchall() == [("web",)] * 2
    site.page.goto("/?tab=overview")
    member = site.page.get_by_role("button", name="View batch for Papelaria Demo")
    member.click()
    receipts = db.execute(
        "SELECT action,user_id FROM authorization_receipts ORDER BY action"
    ).fetchall()
    action = "batch_reject" if case == "reject" else "batch_approve_confirm"
    assert db.execute(
        """SELECT accepted,rejection_code FROM boundary_audit_logs
        WHERE action=%s AND actor_user_id='demo-002' AND batch_id=%s""",
        (action, bid),
    ).fetchall() == [(False, "OTP_EXPIRED") if case == "expired" else (True, None)]
    if case in ("reject", "expired"):
        rejected = case == "reject"
        expect(
            dialog.get_by_role(
                "heading", name="Rejected" if rejected else "Pending approval"
            )
        ).to_be_visible()
        assert receipts == [("submit", "demo-001")]
        assert not registry_sends
        assert db.execute(
            "SELECT count(*) FROM ledger_entries WHERE payment_id IS NOT NULL"
        ).fetchone() == (0,)
        assert (
            db.execute("SELECT status,rejection_code FROM payments").fetchall()
            == [("REJECTED", "DUPLICATE") if rejected else ("PENDING_APPROVAL", None)]
            * 2
        )
        _funds(db, 20000)
        return

    assert receipts == [("approve", "demo-002"), ("submit", "demo-001")]
    assert registry_sends == ["POST", "POST"]
    paid_key = _member(db, bid, "bill-2", 9790, "PAID")
    if case == "refusal":
        _results(dialog, "Partially settled", "Failed · Invalid payee data", "R$ 97,90")
        _member(db, bid, "bill-1", 10210, outcome)
        _completed(db, bid, "PARTIALLY_SETTLED", 1, 9790)
        _funds(db, 10210)
        return
    if case == "timeout":
        _results(dialog, "Processing", "Processing", "R$ 97,90")
        key = _member(db, bid, "bill-1", 10210, "PROCESSING", timeout=True)
        _funds(db, 10210, 10210)
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
        db.execute(
            "INSERT INTO mock_payment_updates(idempotency_key,outcome) VALUES (%s,'PAID')",
            (key,),
        )
        db.commit()
        site.now += timedelta(minutes=10)
        _maestro("reconcile")
        assert _member(db, bid, "bill-1", 10210, "PAID", timeout=True) == key
        assert _member(db, bid, "bill-2", 9790, "PAID") == paid_key
        assert registry_sends == ["POST", "POST"]
        site.page.reload()
        member.click()
    else:
        _member(db, bid, "bill-1", 10210, "PAID")
    _results(dialog, "Settled", "Paid", "R$ 200,00")
    _completed(db, bid, "SETTLED", 2, 20000)
    _funds(db, 0)
