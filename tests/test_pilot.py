import json
import sys
from datetime import datetime
from unittest.mock import patch

import pytest

from payables.__main__ import main
from payables.calendar import SP
from payables.history import import_history
from payables.seed import seed
from tests import test_pilot_headers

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
            "unknown,,mobile,yes,", "paid,,mobile,yes,2026-03-10T11:10:00"
        )
    )
    requests = pilot / "requests.csv"
    requests.write_text(
        requests.read_text().replace("Olá", "Aprovação em lote private-note")
    )
    import_history(db, pilot)
    db.commit()
    result = json.loads(_cli(capsys, *args))
    assert result["adoption"]["observed"] == {
        "paid_centavos": 29,
        "due_centavos": 10030,
        "share_pct": "0.29",
    }
    assert result["adoption"]["eligible"]["share_pct"] == "INSUFFICIENT_DATA"
    assert result["groups"]["Pays by file elsewhere"]["observed"]["paid_centavos"] == 0
    assert result["economics"]["settled_tpv_brl"] == "0.29"
    assert result["economics"]["net_contribution_brl"] == "INSUFFICIENT_DATA"
    assert result["workflow"] == "INSUFFICIENT_DATA"
    assert result["themes"]["Approval"] == result["themes"]["Batch & file"] == 1
    evidence = pilot / "evidence.json"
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
