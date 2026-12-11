import argparse
import json
import sys
from pathlib import Path

from . import audit as audit_mod
from .audit import AuditLog
from .mailer import mark_paid, send_all, send_reminders
from .members import load_members
from .models import fmt
from .pipeline import apply_answers
from .runner import finalise, new_run_dir, pick_extractor, start_run


def cmd_run(a):
    members = load_members(Path(a.members).read_text(encoding="utf-8"))
    run_dir = new_run_dir(a.out)
    analysis, audit = start_run(Path(a.chat).read_text(encoding="utf-8"), members, pick_extractor(a.extractor), run_dir)
    if a.answers:
        apply_answers(analysis, {int(k): v for k, v in json.loads(Path(a.answers).read_text()).items()}, audit)

    print(f"\nExtractor: {analysis.extractor_used}" + (f"  (fallback: {analysis.fallback_reason})" if analysis.fallback_reason else ""))
    print(f"Messages: {len(analysis.messages)} | blocked by Shield: {len(analysis.blocked)}")
    for b in analysis.blocked:
        print(f"  BLOCKED #{b.msg_id} {b.sender}: {b.text[:60]!r}  [{b.reason}]")
    for r in analysis.rejected:
        print(f"  REJECTED #{r.msg_id}: {r.reason}")
    for e in analysis.expenses:
        if e.status == "duplicate":
            print(f"  DUPLICATE #{e.msg_id} {e.payer} {fmt(e.amount_paise)} (of #{e.duplicate_of}) - excluded")
        elif e.status == "needs_answer":
            print(f"  QUESTION #{e.msg_id}: {e.question}  -> excluded until answered (--answers file)")

    s = finalise(analysis, a.trip, run_dir, audit)
    print(f"\nTotal spend {fmt(s.total_paise)}. Settlement ({len(s.transfers)} payments):")
    for t in s.transfers:
        print(f"  {t.frm} -> {t.to}: {fmt(t.amount_paise)}")
    print(f"\nRun folder: {run_dir}")

    approved = a.approve
    if not approved and sys.stdin.isatty():
        approved = input("\nApprove and send these emails? [y/N] ").strip().lower() == "y"
    if not approved:
        print("Nothing sent. Re-run with --approve (or answer 'y') after reviewing.")
        audit.record("approval", "not_approved", "organiser did not approve; no emails sent")
        return
    audit.record("approval", "approved", f"organiser approved sending in '{a.send}' mode")
    for r in send_all(s, members, a.trip, run_dir, a.send, audit):
        print(f"  {r['name']}: {r['status']} {r['reason']}")


def cmd_remind(a):
    members = load_members(Path(a.members).read_text(encoding="utf-8"))
    audit = AuditLog(Path(a.run) / "audit.jsonl")
    res = send_reminders(a.run, members, a.send, audit, days=a.days)
    print(f"{len(res)} reminders processed")
    for r in res:
        print(f"  {r['name']}: {r['status']} {r['reason']}")


def cmd_mark_paid(a):
    audit = AuditLog(Path(a.run) / "audit.jsonl")
    print("marked paid" if mark_paid(a.run, a.frm, a.to, audit) else "no such pending payment")


def cmd_replay(a):
    path = Path(a.run) / "audit.jsonl"
    ok, n, bad = audit_mod.verify(path)
    print(f"Audit log: {n} entries, hash chain {'VALID' if ok else f'BROKEN at seq {bad}'}\n")
    for e in audit_mod.read_entries(path):
        print(f"{e['seq']:>3} {e['ts'][11:19]} {e['step']:<14} {e['decision']:<12} {e['reason']}")


def cmd_evaluate(a):
    from .evaluate import main as ev

    ev(a.extractor)


def main(argv=None):
    p = argparse.ArgumentParser("splitpilot", description="Autopilot for group-trip expense settlement")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="chat -> settlement -> (approval) -> emails")
    r.add_argument("--chat", default="data/sample_trip_chat.txt")
    r.add_argument("--members", default="data/members.csv")
    r.add_argument("--trip", default="Ooty Trip")
    r.add_argument("--extractor", choices=["auto", "llm", "rules"], default="auto")
    r.add_argument("--send", choices=["dry", "smtp"], default="dry")
    r.add_argument("--answers", help="JSON {message_id: [names]} answering the agent's questions")
    r.add_argument("--approve", action="store_true", help="organiser approval (skips the y/N prompt)")
    r.add_argument("--out", default="runs")
    r.set_defaults(fn=cmd_run)

    m = sub.add_parser("remind", help="send reminders for unpaid settlements")
    m.add_argument("--run", required=True)
    m.add_argument("--members", default="data/members.csv")
    m.add_argument("--days", type=float, default=2)
    m.add_argument("--send", choices=["dry", "smtp"], default="dry")
    m.set_defaults(fn=cmd_remind)

    k = sub.add_parser("mark-paid")
    k.add_argument("--run", required=True)
    k.add_argument("--from", dest="frm", required=True)
    k.add_argument("--to", required=True)
    k.set_defaults(fn=cmd_mark_paid)

    rp = sub.add_parser("replay", help="print + verify the audit log of a run")
    rp.add_argument("--run", required=True)
    rp.set_defaults(fn=cmd_replay)

    ev = sub.add_parser("evaluate", help="score the agent against the labelled sample chat")
    ev.add_argument("--extractor", choices=["auto", "llm", "rules"], default="rules")
    ev.set_defaults(fn=cmd_evaluate)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
