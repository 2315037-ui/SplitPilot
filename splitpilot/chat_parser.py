"""Parse a WhatsApp 'Export chat' .txt file (Android and iOS styles)."""
from __future__ import annotations

import re

from .models import Message

HEADER = re.compile(
    r"^\[?(?P<date>\d{1,2}/\d{1,2}/\d{2,4}),?\s+(?P<time>\d{1,2}:\d{2}(?::\d{2})?\s?(?:[AaPp]\.?[Mm]\.?)?)\]?\s*(?:[-–]\s*)?(?P<rest>.*)$"
)
SKIP_TEXT = ("<media omitted>", "this message was deleted", "you deleted this message", "<attached:")


def parse_chat(text: str) -> list:
    text = text.replace("\u200e", "").replace("\u200f", "").replace("\ufeff", "")
    messages: list = []
    current = None
    for line in text.splitlines():
        m = HEADER.match(line)
        if m:
            current = None
            rest = m.group("rest")
            if ": " not in rest:
                continue  # system line (e.g. "Ravi added Kavi")
            sender, body = rest.split(": ", 1)
            if body.strip().lower().startswith(SKIP_TEXT):
                continue
            current = Message(
                id=len(messages) + 1,
                ts=f"{m.group('date')} {m.group('time')}".strip(),
                sender=sender.strip(),
                text=body.strip(),
            )
            messages.append(current)
        elif current is not None and line.strip():
            current.text += "\n" + line.strip()  # multi-line message
    return messages
