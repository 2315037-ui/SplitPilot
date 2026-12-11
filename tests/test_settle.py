import random

from splitpilot.models import Expense
from splitpilot.settle import compute_settlement, min_transfers, split_amount


def test_split_keeps_every_paisa():
    parts = split_amount(10000, ["A", "B", "C"])  # 100.00 / 3
    assert sum(parts.values()) == 10000
    assert sorted(parts.values()) == [3333, 3333, 3334]


def test_simple_case():
    exps = [Expense(1, "A", 30000, "x", ["A", "B", "C"])]
    s = compute_settlement(exps, ["A", "B", "C"])
    assert {(t.frm, t.to, t.amount_paise) for t in s.transfers} == {("B", "A", 10000), ("C", "A", 10000)}


def test_prefers_direct_payments_over_chains():
    bal = {"A": -100, "B": 30, "C": 70}
    ts = min_transfers(bal)
    assert len(ts) == 2
    assert {(t.frm, t.to) for t in ts} == {("A", "B"), ("A", "C")}


def test_random_always_zero_sum_and_at_most_n_minus_1():
    rnd = random.Random(1)
    names = list("ABCDEFG")
    for _ in range(200):
        exps = []
        for i in range(rnd.randint(1, 12)):
            parts = rnd.sample(names, rnd.randint(1, len(names)))
            exps.append(Expense(i, rnd.choice(names), rnd.randint(1, 500000), "x", parts))
        s = compute_settlement(exps, names)
        assert sum(s.balances.values()) == 0
        assert len(s.transfers) <= len(names) - 1
