from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional


@dataclass
class Message:
    id: int
    ts: str
    sender: str
    text: str


@dataclass
class Member:
    name: str
    email: str = ""
    upi_id: str = ""


@dataclass
class Expense:
    msg_id: int
    payer: str
    amount_paise: int
    description: str
    participants: list = field(default_factory=list)
    confidence: float = 1.0
    status: str = "accepted"  # accepted | duplicate | needs_answer
    include: bool = True
    note: str = ""
    question: str = ""
    duplicate_of: Optional[int] = None
    source_text: str = ""


@dataclass
class Transfer:
    frm: str
    to: str
    amount_paise: int


@dataclass
class Blocked:
    msg_id: int
    sender: str
    text: str
    reason: str


@dataclass
class Rejected:
    msg_id: Optional[int]
    reason: str
    raw: dict


@dataclass
class Analysis:
    members: list
    messages: list
    expenses: list
    blocked: list
    rejected: list
    extractor_used: str = "rules"
    fallback_reason: str = ""


def to_paise(value) -> int:
    """Exact money conversion: never use floats for rupees."""
    d = Decimal(str(value).replace(",", "").strip())
    return int((d * 100).to_integral_value(rounding=ROUND_HALF_UP))


def fmt(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    return f"{sign}₹{paise // 100:,}.{paise % 100:02d}"
