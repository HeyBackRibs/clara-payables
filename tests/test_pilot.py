import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from jinja2 import Environment, nodes

from payables.__main__ import main
from payables.calendar import SP
from payables.history import import_history
from payables.pilot import _themes, html_report, report
from payables.publisher import publish
from payables.seed import seed
from tests import test_authorization, test_funnel, test_pilot_headers

authorization_client = test_authorization.client
pilot_export = test_pilot_headers.pilot


def _cli(capsys, *args):
    with (
        patch.object(sys, "argv", ["payables", *args]),
        patch("payables.pilot.datetime") as clock,
    ):
        clock.now.return_value = datetime(2026, 4, 1, 10, tzinfo=SP)
        main()
    return capsys.readouterr().out


def test_offline_cohort_excludes_workspace_and_preserves_gaps(db, pilot_export, capsys):
    pilot = pilot_export
    seed(db)
    db.commit()
    args = ("pilot-report", "--through", "2026-03-31")
    assert json.loads(_cli(capsys, *args))["adoption"] == "INSUFFICIENT_DATA"
    with (pilot / "companies.csv").open("a") as file:
        for i in range(38):
            file.write(f"company-{i},{i},retail,small,2,none,no\n")
    payments = pilot / "payments.csv"
    payments.write_text(
        payments.read_text().replace(
            "0.29,pix,clara,unknown,,mobile,yes,",
            "0.30,pix,clara,paid,,mobile,yes,2026-03-10T11:10:00",
        )
    )
    requests = pilot / "requests.csv"
    requests.write_text(
        requests.read_text().replace("Olá", "Aprovação em lote private-note")
    )
    import_history(db, pilot)
    db.commit()
    assert json.loads(_cli(capsys, *args))["economics"] == "INSUFFICIENT_DATA"
    with patch("payables.history.datetime", wraps=datetime) as clock:
        clock.now.return_value = datetime(2026, 4, 1, 10, tzinfo=SP)
        for _ in range(2):
            _cli(capsys, "import-history", str(pilot), "--through", "2026-03-31")
    outside = json.loads(_cli(capsys, "pilot-report", "--through", "2025-03-31"))
    assert outside["adoption"] == outside["economics"] == "INSUFFICIENT_DATA"
    result = json.loads(_cli(capsys, *args))
    assert result["adoption"]["observed"] == {
        "paid_centavos": 29,
        "due_centavos": 10030,
        "share_pct": "0.29",
    }
    assert result["adoption"]["eligible"]["share_pct"] == "INSUFFICIENT_DATA"
    assert result["groups"]["Pays by file elsewhere"]["observed"]["paid_centavos"] == 0
    assert result["economics"]["settled_tpv_brl"] == "0.29"
    assert result["economics"]["gross_settled_volume_brl"] == "0.30"
    assert result["economics"]["net_contribution_brl"] == "INSUFFICIENT_DATA"
    assert result["workflow"] == "INSUFFICIENT_DATA"
    assert result["themes"]["Approval"] == result["themes"]["Batch & file"] == 1
    evidence = pilot / "evidence.json"
    evidence.write_text(
        '{"events":[{"company_id":"a","event_name":"ap_payment_draft_started","payload":{}}]}'
    )
    gap = json.loads(_cli(capsys, *args, "--evidence", str(evidence)))
    assert gap["workflow"] == "INSUFFICIENT_DATA"
    assert gap["economics"]["settled_tpv_brl"] == "0.29"
    evidence.write_text(
        json.dumps(
            {
                "entitlements": [
                    {"company_id": "b", "date": "2026-03-10", "enabled": True}
                ]
            }
        )
    )
    html = _cli(capsys, *args, "--html", "--evidence", str(evidence))
    assert "100.00%" in html and "R$ 100,30" in html
    for text in (html, json.dumps(result)):
        assert all(
            private not in text
            for private in (
                "private-note",
                "clara-demo",
                "company-14",
                "000123",
                "<script",
            )
        )
    assert db.execute("SELECT count(*) FROM public.payments").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM public.companies").fetchone() == (1,)


def test_acknowledgment_requires_local_receipt_not_another_tenants_quarantine(
    db, capsys
):
    seed(db)
    db.execute("""INSERT INTO companies
         (company_id,name,document_cnpj,segment,size,user_count,approval_rule,pays_by_file_other_bank,daily_limit_centavos,balance_centavos)
         VALUES ('foreign','Foreign','123','tech','small',1,'none',false,100,0);
         INSERT INTO outbox_events VALUES (gen_random_uuid(),'foreign',NULL,'invalid','foreign:bad',now(),'{}',NULL);
         INSERT INTO outbox_events SELECT gen_random_uuid(),'clara-demo',NULL,'ap_payment_draft_started',
            'clara-demo:'||id,'2026-01-02 09:00-03',jsonb_build_object('draft_id',id,'source','unselected','entry_channel','web'),now()
            FROM (SELECT gen_random_uuid()::text AS id) ids""")
    db.commit()
    _cli(capsys, "publish")
    args = ("pilot-report", "--through", "2026-03-31", "--workspace")
    assert db.execute("SELECT reason FROM event_quarantine").fetchall() == [
        ("INVALID_EVENT",)
    ]
    assert json.loads(_cli(capsys, *args))["workflow"] == "INSUFFICIENT_DATA"
    db.execute("""INSERT INTO report_events
            SELECT gen_random_uuid(),company_id,batch_id,event_name,business_key,occurred_at_sp,payload
            FROM outbox_events WHERE company_id='clara-demo'""")
    db.commit()
    assert json.loads(_cli(capsys, *args))["workflow"][0]["starts"] == 1


def test_unfinished_closing_date_excludes_future_costs(tmp_path, db, capsys):
    evidence = tmp_path / "future.json"
    evidence.write_text(
        '{"costs":[{"incurred_at_sp":"2026-04-01T14:00:00-03:00"}],"snapshots":[{"at_sp":"2026-04-01T23:59:00-03:00"}]}'
    )
    with pytest.raises(SystemExit) as exc:
        _cli(
            capsys,
            "pilot-report",
            "--through",
            "2026-04-01",
            "--evidence",
            str(evidence),
        )
    assert exc.value.code == 2 and not capsys.readouterr().out


def test_legacy_request_window_uses_sp_under_utc(db):
    db.execute("""SET TIME ZONE 'UTC';
        SET LOCAL history.importing = 'on';
        INSERT INTO history.companies SELECT i::text,'000','tech','small',2,'none',false FROM generate_series(1,40) AS i;
        INSERT INTO history.requests(company_id,request_id,source_team,created_at_sp,note_pt_br) VALUES
        ('1','before','sales','2025-12-31 23:59-03','atraso'),
        ('1','first','sales','2026-01-01 00:00-03','lote'),
        ('1','last','sales','2026-03-31 23:59-03','lote'),
        ('1','after','sales','2026-04-01 00:00-03','atraso')""")
    db.commit()
    with patch("payables.pilot.datetime") as clock:
        clock.now.return_value = datetime(2026, 4, 1, 10, tzinfo=SP)
        end = datetime(2026, 3, 31, tzinfo=SP).date()
        partial = report(db, end)
        assert partial["adoption"] == partial["economics"] == "INSUFFICIENT_DATA"
        themes = _themes(db, datetime(2026, 1, 1, tzinfo=SP).date(), end)
    assert themes["Batch & file"] == 2 and themes["Due dates & charges"] == 0


def test_pilot_report_stays_offline_and_read_only():
    # HeadGate grants R2 only while the CLI owns this standalone report.
    package = Path(__file__).resolve().parents[1] / "payables"
    for module in package.rglob("*.py"):
        if module not in (package / "__main__.py", package / "pilot.py"):
            source = module.read_text(encoding="utf-8")
            assert "html_report" not in source and "pilot.html" not in source, module
    templates = package / "templates"
    report = templates / "pilot.html"
    for template in templates.rglob("*.html"):
        if template != report:
            assert "pilot.html" not in template.read_text(encoding="utf-8"), template

    source = report.read_text(encoding="utf-8")
    assert not re.search(r"<(?:script|form)\b", source, re.IGNORECASE)
    for filter_ in Environment().parse(source).find_all(nodes.Filter):
        if filter_.name == "safe":
            assert (
                isinstance(filter_.node, nodes.Name) and filter_.node.name == "tokens"
            )


def test_html_shows_exact_target_despite_rounding():
    events = [
        test_funnel.submit("a"),
        test_funnel.event(
            "payment_approved", "2026-01-12T15:00:01-03:00", payment_id="a"
        ),
    ]
    html = html_report(
        {
            "source": "Local <rehearsal>",
            "start": "2026-01-05",
            "through": "2026-04-04",
            "as_of": "2026-04-05T10:00-03:00",
            "workflow": test_funnel.report(events),
        }
    )
    assert "Local &lt;rehearsal&gt;" in html and "Local <rehearsal>" not in html
    assert "8.00 h" in html and "Approval target</dt><dd>Missed" in html
    assert "Conversion target</dt><dd><em>Unavailable" in html


def test_requester_cancellation_closes_individual_approval(authorization_client, db):
    payment = test_authorization._pending(authorization_client)
    path = f"/payments/{payment['payment_id']}/cancel"
    assert test_authorization._post(authorization_client, path)["status"] == "CANCELED"
    publish()
    now = test_authorization.NOW
    with patch("payables.pilot.datetime") as clock:
        clock.now.return_value = now + timedelta(days=1)
        week = report(db, now.date(), workspace=True)["workflow"][-1]
    assert (week["canceled"], week["rejected"], week["pending"]) == (1, 0, 0)


def test_workflow_waits_for_delivery_and_keeps_abandonment(db, capsys):
    seed(db)
    db.execute("""WITH ids AS (SELECT gen_random_uuid() AS id)
        INSERT INTO outbox_events (event_id,company_id,event_name,business_key,occurred_at_sp,payload)
        SELECT id,'clara-demo','ap_payment_draft_started','clara-demo:'||id::text, '2026-01-02 09:00-03',
        jsonb_build_object('draft_id',id,'source','unselected','entry_channel','web') FROM ids""")
    db.commit()
    args = ("pilot-report", "--through", "2026-03-31", "--workspace")
    assert json.loads(_cli(capsys, *args))["workflow"] == "INSUFFICIENT_DATA"
    for _ in range(2):
        _cli(capsys, "publish")
        result = json.loads(_cli(capsys, *args))
        assert "adoption" not in result
        week = result["workflow"][0]
        assert (week["starts"], week["submitted"], week["conversion_pct"]) == (
            1,
            0,
            "0.00",
        )
    assert "0 of 1 submitted" in _cli(capsys, *args, "--html")


@pytest.mark.parametrize(
    "bad", ['{"build_centavos":1.2}', '{"events":[],"events":[]}', '{"ledger":[null]}']
)
def test_malformed_evidence_does_not_publish_figures(tmp_path, capsys, bad):
    path = tmp_path / "evidence.json"
    path.write_text(bad)
    with pytest.raises(SystemExit) as exc:
        _cli(capsys, "pilot-report", "--through", "2026-03-31", "--evidence", str(path))
    assert exc.value.code == 2
    assert not capsys.readouterr().out
