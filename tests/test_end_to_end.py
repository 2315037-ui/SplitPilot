import json
from pathlib import Path

from splitpilot import audit as audit_mod
from splitpilot.audit import AuditLog
from splitpilot.cli import main
from splitpilot.evaluate import run_eval
from splitpilot.mailer import load_state, mark_paid, send_all, send_reminders
from splitpilot.members import load_members
from splitpilot.runner import finalise, start_run
from splitpilot.extractor_rules import RulesExtractor

ROOT = Path(__file__).resolve().parent.parent


def test_evaluation_on_sample_chat_is_perfect_in_rules_mode():
    r = run_eval("rules")
    assert r["correct"] == r["true_expenses"] and not r["false_positives"]
    assert r["dups"][2] and r["amb"][2] and r["inj"][2]
    assert r["balances_before_answers_match"] and r["balances_after_answers_match"] and r["zero_sum"]


def _run(tmp_path):
    members = load_members((ROOT / "data/members.csv").read_text())
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    an, audit = start_run((ROOT / "data/sample_trip_chat.txt").read_text(encoding="utf-8"), members, RulesExtractor(), run_dir)
    s = finalise(an, "Ooty Trip", run_dir, audit)
    return members, run_dir, s, audit


def test_send_is_idempotent_and_minimises_data(tmp_path):
    members, run_dir, s, audit = _run(tmp_path)
    first = send_all(s, members, "Ooty Trip", run_dir, "dry", audit)
    assert all(r["status"] == "written" for r in first)
    second = send_all(s, members, "Ooty Trip", run_dir, "dry", audit)
    assert all(r["status"] == "skipped" for r in second)
    # a debtor's email must not mention anyone else's balances
    debtor = next(t.frm for t in s.transfers)
    body = (run_dir / "outbox" / f"settlement_{debtor}.eml").read_text()
    others = {t.frm for t in s.transfers} - {debtor}
    assert "upi://pay" in body
    for o in others:
        assert f"{o} owes" not in body


def test_missing_email_fails_one_person_not_the_run(tmp_path):
    members, run_dir, s, audit = _run(tmp_path)
    members[0].email = ""
    res = send_all(s, members, "Ooty Trip", run_dir, "dry", audit)
    assert any(r["status"] == "failed" for r in res) and any(r["status"] == "written" for r in res)


def test_reminders_only_for_unpaid_and_after_delay(tmp_path):
    members, run_dir, s, audit = _run(tmp_path)
    send_all(s, members, "Ooty Trip", run_dir, "dry", audit)
    assert send_reminders(run_dir, members, "dry", audit, days=2) == []  # too early
    t = load_state(run_dir)["transfers"][0]
    assert mark_paid(run_dir, t["from"], t["to"])
    n_unpaid = sum(1 for x in load_state(run_dir)["transfers"] if not x["paid"])
    assert len(send_reminders(run_dir, members, "dry", audit, days=0)) == n_unpaid


def test_cli_without_approval_sends_nothing_and_audit_chain_valid(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    main(["run", "--extractor", "rules", "--out", str(tmp_path)])
    run_dir = next(tmp_path.iterdir())
    assert not (run_dir / "outbox").exists()
    ok, n, _ = audit_mod.verify(run_dir / "audit.jsonl")
    assert ok and n > 10
    main(["run", "--extractor", "rules", "--out", str(tmp_path), "--approve"])
    runs = sorted(tmp_path.iterdir())
    assert (runs[-1] / "outbox").exists()
