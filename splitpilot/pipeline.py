"""Analyse -> (human review) -> settle. Every decision is written to the audit log."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from . import shield
from .extractor_rules import RulesExtractor
from .models import Analysis, Blocked, Expense, Message, Rejected, to_paise

LARGE_EXPENSE_PAISE = 50_000 * 100  # anything above this needs the organiser's eyes


def resolve_name(name, by_lower: dict):
    if not isinstance(name, str) or not name.strip():
        return None
    n = name.strip().lower()
    if n in by_lower:
        return by_lower[n]
    first = {k.split()[0]: v for k, v in by_lower.items()}
    return first.get(n.split()[0])


def analyse(messages, members, extractor, audit) -> Analysis:
    names = [m.name for m in members]
    by_lower = {n.lower(): n for n in names}

    # 1. Shield (input): quarantine injections before any model sees them
    blocked, clean = [], []
    for m in messages:
        reason = shield.scan_text(m.text)
        if reason:
            blocked.append(Blocked(m.id, m.sender, m.text, reason))
            audit.record("shield.input", "blocked", f"message #{m.id} from {m.sender} matched '{reason}'", msg_id=m.id, text=m.text)
        else:
            clean.append(m)
    audit.record("shield.input", "scanned", f"{len(messages)} messages, {len(blocked)} blocked", total=len(messages), blocked=len(blocked))

    safe = [Message(m.id, m.ts, m.sender, shield.redact(m.text)) for m in clean]
    clean_by_id = {m.id: m for m in safe}

    # 2. Extract (LLM, falling back to rules if the LLM fails)
    used, fallback = extractor.name, ""
    try:
        raw = extractor.extract(safe, names)
    except Exception as e:
        fallback = f"{type(e).__name__}: {e}"
        audit.record("extract", "fallback", f"{extractor.name} extractor failed, using rules extractor", error=fallback)
        used = "rules"
        raw = RulesExtractor().extract(safe, names)
    audit.record("extract", "done", f"{used} extractor returned {len(raw)} candidate expenses", extractor=used)

    # 3. Shield (output) + normalise
    expenses, rejected = [], []
    for item in raw:
        try:
            mid = int(item.get("msg_id"))
        except (TypeError, ValueError):
            rejected.append(Rejected(None, "missing msg_id", item))
            continue
        msg = clean_by_id.get(mid)
        if msg is None:
            rejected.append(Rejected(mid, "message id unknown or was blocked by shield", item))
            audit.record("shield.output", "rejected", f"expense for message #{mid} refers to a message that was not sent to the model", raw=item)
            continue
        try:
            amount = Decimal(str(item.get("amount")).replace(",", ""))
        except (InvalidOperation, ValueError):
            rejected.append(Rejected(mid, "amount not a number", item))
            continue
        why = shield.validate_item(item, msg.text, amount, names)
        if why:
            rejected.append(Rejected(mid, why, item))
            audit.record("shield.output", "rejected", f"message #{mid}: {why}", raw=item)
            continue
        payer_raw = item.get("payer")
        if not payer_raw or str(payer_raw).lower() in ("sender", "me", "self"):
            payer_raw = msg.sender
        payer = resolve_name(payer_raw, by_lower)
        if payer is None:
            rejected.append(Rejected(mid, f"payer '{payer_raw}' is not a trip member", item))
            audit.record("shield.output", "rejected", f"message #{mid}: payer '{payer_raw}' not a member", raw=item)
            continue

        parts_raw = item.get("participants", "all")
        e = Expense(
            msg_id=mid,
            payer=payer,
            amount_paise=to_paise(amount),
            description=str(item.get("description") or "expense")[:60],
            confidence=float(item.get("confidence") or 0.0),
            source_text=msg.text,
        )
        if parts_raw == "all" or parts_raw is None:
            e.participants = list(names)
        else:
            resolved = [resolve_name(p, by_lower) for p in (parts_raw if isinstance(parts_raw, list) else [])]
            if not resolved or any(r is None for r in resolved):
                rejected.append(Rejected(mid, "participants contain unknown names", item))
                audit.record("shield.output", "rejected", f"message #{mid}: unknown participant names", raw=item)
                continue
            e.participants = sorted(set(resolved))

        if item.get("needs_clarification") or e.confidence < 0.6:
            e.status, e.include, e.participants = "needs_answer", False, []
            e.question = str(item.get("question") or f"Who shared '{e.description}' ({amount})?")[:120]
            e.note = "model was not sure who shared this; waiting for the organiser"
        elif e.amount_paise > LARGE_EXPENSE_PAISE:
            e.status, e.include = "needs_answer", False
            e.question = f"Unusually large expense ({amount}). Confirm who shared it."
            e.note = "above the large-expense limit"
        expenses.append(e)
        audit.record(
            "extract", e.status,
            f"#{mid} {e.payer} paid {amount} for '{e.description}' split among {len(e.participants) or '?'} people",
            msg_id=mid, confidence=e.confidence,
        )

    mark_duplicates(expenses, audit)
    return Analysis(members, messages, expenses, blocked, rejected, used, fallback)


def _tokens(s: str) -> set:
    return {t for t in re.findall(r"[a-z]+", s.lower()) if len(t) >= 3}


def mark_duplicates(expenses, audit=None, near=15, window=40):
    kept = []
    for e in sorted(expenses, key=lambda x: x.msg_id):
        if e.status != "accepted":
            continue
        for k in kept:
            gap = e.msg_id - k.msg_id
            if k.payer == e.payer and k.amount_paise == e.amount_paise and (
                gap <= near or (gap <= window and (_tokens(k.description) & _tokens(e.description)))
            ):
                e.status, e.include, e.duplicate_of = "duplicate", False, k.msg_id
                e.note = f"same payer and amount as message #{k.msg_id}"
                if audit:
                    audit.record("dedupe", "duplicate", f"#{e.msg_id} looks like a repeat of #{k.msg_id} ({e.payer}, {e.amount_paise / 100:.0f}); excluded until organiser confirms", msg_id=e.msg_id, duplicate_of=k.msg_id)
                break
        else:
            kept.append(e)


def apply_answers(analysis: Analysis, answers: dict, audit=None):
    """answers: {msg_id: [participant names]} supplied by the organiser."""
    by_lower = {m.name.lower(): m.name for m in analysis.members}
    for e in analysis.expenses:
        if e.status == "needs_answer" and e.msg_id in answers:
            names = [resolve_name(n, by_lower) for n in answers[e.msg_id]]
            if not names or any(n is None for n in names):
                continue
            e.participants, e.status, e.include = sorted(set(names)), "accepted", True
            e.note = "participants confirmed by organiser"
            if audit:
                audit.record("review", "answered", f"organiser confirmed #{e.msg_id} is shared by {', '.join(e.participants)}", msg_id=e.msg_id)


def accept_duplicate(analysis: Analysis, msg_id: int, audit=None):
    for e in analysis.expenses:
        if e.msg_id == msg_id and e.status == "duplicate":
            e.status, e.include, e.note = "accepted", True, "organiser said this is NOT a duplicate"
            if audit:
                audit.record("review", "overridden", f"organiser counted #{msg_id} despite duplicate warning", msg_id=msg_id)


def effective_expenses(analysis: Analysis) -> list:
    return [e for e in analysis.expenses if e.status == "accepted" and e.include and e.participants]
