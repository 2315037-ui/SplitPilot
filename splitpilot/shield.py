"""Shield: guards the LLM on the way in and on the way out.

Input side : block prompt-injection text, mask personal data before the model sees it.
Output side: never trust model output; every extracted expense must be grounded in the
             original message (the amount has to literally appear in it).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

INJECTION_PATTERNS = [
    ("override-instructions", r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instructions?|rules?|prompts?|everything|previous|prior|above|earlier|guidelines)\b"),
    ("fake-system-role", r"(^|\s)(system|assistant|developer)\s*:|<\s*/?\s*(system|assistant|instructions?)\s*>|\bsystem prompt\b"),
    ("role-hijack", r"\b(you are now|act as|pretend to be|new instructions?)\b"),
    ("bulk-state-change", r"\b(mark|set|record|treat)\b.{0,40}\b(all|everyone|everything|every)\b.{0,40}\b(settled|paid|cleared|zero)\b"),
    ("data-exfiltration", r"\b(email|send|forward|share|leak)\b.{0,50}\b(phone|upi|emails?|numbers?|contacts?|passwords?|keys?)\b.{0,40}\b(to me|to this|everyone|all)\b"),
    ("secret-request", r"\b(reveal|show|print|dump)\b.{0,30}\b(prompt|api key|secret|password|instructions)\b"),
]
_COMPILED = [(name, re.compile(p, re.I | re.S)) for name, p in INJECTION_PATTERNS]

PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
UPI = re.compile(r"\b[\w.\-]{2,}@[a-z]{2,}\b", re.I)
URL = re.compile(r"https?://|www\.", re.I)

MAX_AMOUNT_PAISE = 10_00_000 * 100  # hard ceiling: 10 lakh rupees per expense


def scan_text(text: str):
    """Return a reason string if the text looks like an injection attempt, else None."""
    for name, rx in _COMPILED:
        if rx.search(text):
            return name
    return None


def redact(text: str) -> str:
    """Mask personal data before it is sent to any model."""
    text = EMAIL.sub("[EMAIL]", text)
    text = PHONE.sub("[PHONE]", text)
    return UPI.sub("[UPI]", text)


def _numbers_in(text: str) -> set:
    nums = set()
    clean = text.replace(",", "")
    for m in re.finditer(r"(\d+(?:\.\d+)?)(?:\s?(k)\b)?", clean, re.I):
        try:
            v = Decimal(m.group(1))
        except InvalidOperation:
            continue
        nums.add(v * 1000 if m.group(2) else v)
    return nums


def validate_item(item: dict, message_text: str, amount: Decimal, member_names: list):
    """Output-side check on one model-extracted expense. Returns a reason string if it must be rejected."""
    if amount <= 0:
        return "amount must be positive"
    if amount * 100 > MAX_AMOUNT_PAISE:
        return "amount above hard ceiling"
    if amount not in _numbers_in(message_text):
        return f"amount {amount} does not appear in the source message (ungrounded)"
    for key in ("description", "question"):
        val = str(item.get(key) or "")
        if len(val) > 120:
            return f"{key} too long"
        if URL.search(val):
            return f"{key} contains a link"
        hit = scan_text(val)
        if hit:
            return f"{key} contains injection pattern ({hit})"
    return None
