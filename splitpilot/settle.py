"""Settlement maths. Pure Python, integer paise, no LLM anywhere near it."""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import Transfer


@dataclass
class Settlement:
    balances: dict = field(default_factory=dict)   # +ve = is owed, -ve = owes (paise)
    paid: dict = field(default_factory=dict)       # total each person paid
    share: dict = field(default_factory=dict)      # total each person consumed
    transfers: list = field(default_factory=list)
    total_paise: int = 0


def split_amount(amount_paise: int, participants: list) -> dict:
    """Equal split in whole paise; the leftover paise go to the first people alphabetically."""
    people = sorted(participants)
    base, rem = divmod(amount_paise, len(people))
    return {p: base + (1 if i < rem else 0) for i, p in enumerate(people)}


def min_transfers(balances: dict) -> list:
    """Fewest payments: n_people - (max number of independent zero-sum groups).

    Exact for up to 12 people with non-zero balances (bitmask DP); greedy beyond that.
    Inside each group, payments go directly debtor -> creditor (nobody passes money along).
    """
    names = sorted(n for n, v in balances.items() if v != 0)
    vals = [balances[n] for n in names]
    n = len(names)
    if n == 0:
        return []
    if n > 12:
        return _greedy(names, vals)
    full = (1 << n) - 1
    sums = [0] * (full + 1)
    for mask in range(1, full + 1):
        low = (mask & -mask).bit_length() - 1
        sums[mask] = sums[mask & (mask - 1)] + vals[low]
    dp = [0] * (full + 1)
    for mask in range(1, full + 1):
        best = 0
        for i in range(n):
            if mask >> i & 1:
                best = max(best, dp[mask ^ (1 << i)])
        dp[mask] = best + (1 if sums[mask] == 0 else 0)
    # rebuild one optimal ordering, then cut it into zero-sum groups
    order, mask = [], full
    while mask:
        for i in range(n):
            if mask >> i & 1:
                prev = mask ^ (1 << i)
                if dp[prev] + (1 if sums[mask] == 0 else 0) == dp[mask]:
                    order.append(i)
                    mask = prev
                    break
    order.reverse()
    groups, cur, run = [], [], 0
    for i in order:
        cur.append(i)
        run += vals[i]
        if run == 0:
            groups.append(cur)
            cur, run = [], 0
    out = []
    for g in groups:
        out.extend(_greedy([names[i] for i in g], [vals[i] for i in g]))
    return out


def _greedy(names, vals):
    debt = sorted([(v, n) for n, v in zip(names, vals) if v < 0])
    cred = sorted([(v, n) for n, v in zip(names, vals) if v > 0], key=lambda x: (-x[0], x[1]))
    out, d, c = [], [list(x) for x in debt], [list(x) for x in cred]
    while d and c:
        pay = min(-d[0][0], c[0][0])
        out.append(Transfer(d[0][1], c[0][1], pay))
        d[0][0] += pay
        c[0][0] -= pay
        if d[0][0] == 0:
            d.pop(0)
        if c[0][0] == 0:
            c.pop(0)
    return out


def compute_settlement(expenses: list, member_names: list) -> Settlement:
    s = Settlement(
        balances={n: 0 for n in member_names},
        paid={n: 0 for n in member_names},
        share={n: 0 for n in member_names},
    )
    for e in expenses:
        parts = split_amount(e.amount_paise, e.participants)
        s.balances[e.payer] += e.amount_paise
        s.paid[e.payer] += e.amount_paise
        s.total_paise += e.amount_paise
        for p, amt in parts.items():
            s.balances[p] -= amt
            s.share[p] += amt
    if sum(s.balances.values()) != 0:
        raise AssertionError("balances do not sum to zero")
    s.transfers = min_transfers(s.balances)
    if not verify(s):
        raise AssertionError("transfers do not settle all balances")
    return s


def verify(s: Settlement) -> bool:
    bal = dict(s.balances)
    for t in s.transfers:
        bal[t.frm] += t.amount_paise
        bal[t.to] -= t.amount_paise
    return all(v == 0 for v in bal.values())
