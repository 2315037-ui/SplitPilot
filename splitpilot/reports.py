import csv
from pathlib import Path

from .models import fmt
from .mailer import upi_link


def write_reports(run_dir, expenses, settlement, members, trip):
    run_dir = Path(run_dir)
    mm = {m.name: m for m in members}
    with (run_dir / "expenses.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["message_id", "payer", "amount_inr", "description", "shared_by"])
        for e in expenses:
            w.writerow([e.msg_id, e.payer, f"{e.amount_paise / 100:.2f}", e.description, " ".join(e.participants)])
    with (run_dir / "settlement.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["from", "to", "amount_inr", "upi_link"])
        for t in settlement.transfers:
            link = upi_link(mm[t.to].upi_id, t.to, t.amount_paise, f"{trip} settlement") if mm[t.to].upi_id else ""
            w.writerow([t.frm, t.to, f"{t.amount_paise / 100:.2f}", link])
    with (run_dir / "balances.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["person", "paid_inr", "share_inr", "net_inr"])
        for n in settlement.balances:
            w.writerow([n, f"{settlement.paid[n] / 100:.2f}", f"{settlement.share[n] / 100:.2f}", f"{settlement.balances[n] / 100:.2f}"])
