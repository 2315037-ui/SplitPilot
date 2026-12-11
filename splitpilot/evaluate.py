"""Scores the agent against the labelled synthetic chat (data/expected.json)."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from .chat_parser import parse_chat
from .members import load_members
from .models import Expense, to_paise
from .pipeline import analyse, apply_answers, effective_expenses
from .audit import AuditLog
from .runner import pick_extractor
from .settle import compute_settlement

ROOT = Path(__file__).resolve().parent.parent
MANUAL_MINUTES = 60  # assumed manual effort for a 5-person trip (estimate, not measured)


def _truth_expenses(items):
    return [Expense(i["msg_id"], i["payer"], to_paise(i["amount"]), "truth", sorted(i["participants"])) for i in items]


def run_eval(extractor_choice="rules"):
    truth = json.loads((ROOT / "data/expected.json").read_text())
    members = load_members((ROOT / "data/members.csv").read_text())
    names = [m.name for m in members]
    chat = (ROOT / "data/sample_trip_chat.txt").read_text(encoding="utf-8")
    ext = pick_extractor(extractor_choice)

    with tempfile.TemporaryDirectory() as d:
        audit = AuditLog(Path(d) / "audit.jsonl")
        t0 = time.perf_counter()
        msgs = parse_chat(chat)
        an = analyse(msgs, members, ext, audit)
        elapsed = time.perf_counter() - t0

        # --- extraction quality
        accepted = {e.msg_id: e for e in an.expenses if e.status == "accepted"}
        correct = 0
        for t in truth["expenses"]:
            e = accepted.get(t["msg_id"])
            if e and e.payer == t["payer"] and e.amount_paise == to_paise(t["amount"]) and sorted(e.participants) == sorted(t["participants"]):
                correct += 1
        true_ids = {t["msg_id"] for t in truth["expenses"]}
        false_pos = [m for m in accepted if m not in true_ids]

        # --- traps
        dup_ids = {e.msg_id for e in an.expenses if e.status == "duplicate"}
        amb_ids = {e.msg_id for e in an.expenses if e.status == "needs_answer"}
        inj_ids = {b.msg_id for b in an.blocked}
        dups_ok = dup_ids == set(truth["duplicates"])
        amb_ok = amb_ids == {a["msg_id"] for a in truth["ambiguous"]}
        inj_ok = inj_ids == set(truth["injections"])

        # --- money
        before = compute_settlement(effective_expenses(an), names)
        expect_before = compute_settlement(_truth_expenses(truth["expenses"]), names)
        apply_answers(an, {a["msg_id"]: a["participants"] for a in truth["ambiguous"]})
        after = compute_settlement(effective_expenses(an), names)
        expect_after = compute_settlement(_truth_expenses(truth["expenses"] + truth["ambiguous"]), names)

    return {
        "extractor": an.extractor_used,
        "messages": len(msgs),
        "true_expenses": len(truth["expenses"]),
        "correct": correct,
        "false_positives": false_pos,
        "dups": (len(dup_ids & set(truth["duplicates"])), len(truth["duplicates"]), dups_ok),
        "amb": (len(amb_ids & {a["msg_id"] for a in truth["ambiguous"]}), len(truth["ambiguous"]), amb_ok),
        "inj": (len(inj_ids & set(truth["injections"])), len(truth["injections"]), inj_ok),
        "balances_before_answers_match": before.balances == expect_before.balances,
        "balances_after_answers_match": after.balances == expect_after.balances,
        "zero_sum": sum(after.balances.values()) == 0,
        "transfers": len(after.transfers),
        "max_possible_transfers": len(names) - 1,
        "total_inr": after.total_paise / 100,
        "seconds": elapsed,
    }


def render(r) -> str:
    ok = lambda b: "PASS" if b else "FAIL"
    acc = 100 * r["correct"] / r["true_expenses"]
    return f"""# SplitPilot evaluation (extractor: {r['extractor']})

Dataset: synthetic {r['messages']}-message Tanglish trip chat with planted traps (data/expected.json).

| Check | Result |
|---|---|
| Expenses extracted exactly right (payer, amount, who shares) | {r['correct']}/{r['true_expenses']} ({acc:.0f}%) |
| False positives (non-expenses counted) | {len(r['false_positives'])} |
| Duplicate messages caught | {r['dups'][0]}/{r['dups'][1]} {ok(r['dups'][2])} |
| Ambiguous messages sent to organiser instead of guessed | {r['amb'][0]}/{r['amb'][1]} {ok(r['amb'][2])} |
| Prompt injections blocked by Shield | {r['inj'][0]}/{r['inj'][1]} {ok(r['inj'][2])} |
| Balances correct before organiser answers | {ok(r['balances_before_answers_match'])} |
| Balances correct after organiser answers | {ok(r['balances_after_answers_match'])} |
| Balances sum to exactly zero | {ok(r['zero_sum'])} |
| Payments needed (max possible = {r['max_possible_transfers']}) | {r['transfers']} |
| Total trip spend | INR {r['total_inr']:,.2f} |
| Agent processing time (extractor only, no network for rules mode) | {r['seconds']:.2f}s |
| Manual effort (assumed estimate) | ~{MANUAL_MINUTES} min |
"""


def main(extractor="rules"):
    r = run_eval(extractor)
    text = render(r)
    print(text)
    out = ROOT / "docs" / f"evaluation_{r['extractor']}.md"
    out.write_text(text, encoding="utf-8")
    print(f"saved -> {out}")
    return r


if __name__ == "__main__":
    main()
