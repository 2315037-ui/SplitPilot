"""Acting layer: builds one email per person and sends it (or writes it to outbox/ in dry-run).

- Data minimisation: each person only sees their own payments, never other people's balances.
- Idempotent: a person already emailed for this run is skipped, so re-running never double-sends.
- Failure handling: retries, then records the failure and carries on with the next person.
"""
from __future__ import annotations

import json
import os
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

from .models import fmt


def upi_link(upi_id: str, name: str, paise: int, note: str) -> str:
    return f"upi://pay?pa={quote(upi_id)}&pn={quote(name)}&am={paise // 100}.{paise % 100:02d}&cu=INR&tn={quote(note)}"


def build_settlement_email(member, member_map, transfers, trip) -> EmailMessage:
    owes = [t for t in transfers if t.frm == member.name]
    gets = [t for t in transfers if t.to == member.name]
    lines = [f"Hi {member.name},", "", f"Here is your settlement for '{trip}'.", ""]
    for t in owes:
        payee = member_map[t.to]
        lines.append(f"You pay {payee.name}: {fmt(t.amount_paise)}")
        if payee.upi_id:
            lines.append(f"  UPI ID: {payee.upi_id}")
            lines.append(f"  Pay link: {upi_link(payee.upi_id, payee.name, t.amount_paise, trip + ' settlement')}")
    for t in gets:
        lines.append(f"You receive from {t.frm}: {fmt(t.amount_paise)}")
    lines += ["", "This is the smallest set of payments that settles everyone.", "- SplitPilot"]
    msg = EmailMessage()
    msg["To"] = member.email
    msg["From"] = os.environ.get("SMTP_FROM", "splitpilot@example.com")
    msg["Subject"] = f"[{trip}] Your settlement" if owes else f"[{trip}] Money coming to you"
    msg.set_content("\n".join(lines))
    return msg


def build_reminder_email(member, payee, amount, trip, count) -> EmailMessage:
    msg = EmailMessage()
    msg["To"] = member.email
    msg["From"] = os.environ.get("SMTP_FROM", "splitpilot@example.com")
    msg["Subject"] = f"[{trip}] Friendly reminder: {fmt(amount)} to {payee.name}"
    body = [f"Hi {member.name},", "", f"Quick reminder that {fmt(amount)} is still pending to {payee.name} for '{trip}'."]
    if payee.upi_id:
        body.append(f"Pay link: {upi_link(payee.upi_id, payee.name, amount, trip + ' settlement')}")
    body += ["", f"(Reminder {count} of 3)", "- SplitPilot"]
    msg.set_content("\n".join(body))
    return msg


def _deliver(msg: EmailMessage, mode: str, outbox: Path, filename: str):
    if mode == "dry":
        outbox.mkdir(parents=True, exist_ok=True)
        (outbox / filename).write_bytes(bytes(msg))
        return
    host, user, pwd = os.environ["SMTP_HOST"], os.environ["SMTP_USER"], os.environ["SMTP_PASS"]
    last = None
    for attempt in range(3):
        try:
            with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
                s.starttls()
                s.login(user, pwd)
                s.send_message(msg)
            return
        except Exception as e:
            last = e
            time.sleep(1 + attempt)
    raise RuntimeError(f"SMTP failed after 3 attempts: {last}")


def _now():
    return datetime.now(timezone.utc)


def init_state(run_dir, trip, settlement):
    state = {
        "trip": trip,
        "created": _now().isoformat(timespec="seconds"),
        "sent": {},
        "transfers": [
            {"from": t.frm, "to": t.to, "amount_paise": t.amount_paise, "sent_at": None, "paid": False, "reminders": 0, "last_reminder": None}
            for t in settlement.transfers
        ],
    }
    save_state(run_dir, state)
    return state


def load_state(run_dir) -> dict:
    return json.loads((Path(run_dir) / "state.json").read_text(encoding="utf-8"))


def save_state(run_dir, state):
    (Path(run_dir) / "state.json").write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def send_all(settlement, members, trip, run_dir, mode, audit) -> list:
    """Call ONLY after the organiser approved. Returns a list of per-person results."""
    run_dir = Path(run_dir)
    member_map = {m.name: m for m in members}
    state = load_state(run_dir)
    results = []
    involved = {t.frm for t in settlement.transfers} | {t.to for t in settlement.transfers}
    for name in sorted(involved):
        m = member_map[name]
        key = f"settle:{name}"
        if key in state["sent"]:
            results.append({"name": name, "status": "skipped", "reason": "already sent"})
            audit.record("act.email", "skipped", f"{name} was already emailed for this run (idempotency)", to=name)
            continue
        if not m.email:
            results.append({"name": name, "status": "failed", "reason": "no email address"})
            audit.record("act.email", "failed", f"no email address for {name}", to=name)
            continue
        msg = build_settlement_email(m, member_map, settlement.transfers, trip)
        try:
            _deliver(msg, mode, run_dir / "outbox", f"settlement_{name}.eml")
        except Exception as e:
            results.append({"name": name, "status": "failed", "reason": str(e)})
            audit.record("act.email", "failed", f"could not email {name}: {e}", to=name)
            continue
        ts = _now().isoformat(timespec="seconds")
        state["sent"][key] = ts
        for t in state["transfers"]:
            if t["from"] == name and t["sent_at"] is None:
                t["sent_at"] = ts
        results.append({"name": name, "status": "sent" if mode != "dry" else "written", "reason": ""})
        audit.record("act.email", "sent" if mode != "dry" else "written", f"settlement email for {name} ({mode} mode)", to=name)
    save_state(run_dir, state)
    return results


def mark_paid(run_dir, frm, to, audit=None) -> bool:
    state = load_state(run_dir)
    for t in state["transfers"]:
        if t["from"].lower() == frm.lower() and t["to"].lower() == to.lower():
            t["paid"] = True
            save_state(run_dir, state)
            if audit:
                audit.record("state", "paid", f"{t['from']} -> {t['to']} marked as paid")
            return True
    return False


def send_reminders(run_dir, members, mode, audit, days=2, now=None, max_reminders=3) -> list:
    now = now or _now()
    member_map = {m.name: m for m in members}
    state = load_state(run_dir)
    results = []
    for t in state["transfers"]:
        if t["paid"] or not t["sent_at"] or t["reminders"] >= max_reminders:
            continue
        due_from = datetime.fromisoformat(t["last_reminder"] or t["sent_at"])
        if now - due_from < timedelta(days=days):
            continue
        payer, payee = member_map[t["from"]], member_map[t["to"]]
        msg = build_reminder_email(payer, payee, t["amount_paise"], state["trip"], t["reminders"] + 1)
        try:
            _deliver(msg, mode, Path(run_dir) / "outbox", f"reminder{t['reminders'] + 1}_{payer.name}_to_{payee.name}.eml")
        except Exception as e:
            results.append({"name": payer.name, "status": "failed", "reason": str(e)})
            audit.record("act.reminder", "failed", f"reminder to {payer.name} failed: {e}")
            continue
        t["reminders"] += 1
        t["last_reminder"] = now.isoformat(timespec="seconds")
        results.append({"name": payer.name, "status": "sent" if mode != "dry" else "written", "reason": ""})
        audit.record("act.reminder", "sent", f"reminder {t['reminders']} to {payer.name} for {t['amount_paise']/100:.2f} owed to {payee.name}")
    save_state(run_dir, state)
    return results
