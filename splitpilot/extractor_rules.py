"""Offline fallback extractor (no API key, CI, or LLM outage).

Deliberately simple keyword rules. The LLM extractor is the main path and handles far
more varied language; this one exists so the system degrades instead of stopping.
"""
from __future__ import annotations

import re

PAID = re.compile(
    r"\b(paid|spent|bought|kuduthen|kuduthaen|kuduthuten|kudutheen|koduthen|koduthuten|pay\s*pann?(?:en|aen)|pay\s*pann?iten)\b",
    re.I,
)
NOT_MONEY_AFTER = re.compile(r"^\s*(mani|am|pm|km|kms|per|people|persons?|naal|days?|th|nd|rd|st)\b|^\s*:", re.I)
EXCLUDE = [
    re.compile(r"\b(\w+)\s+(?:ku\s+)?(?:vendaam|venam|vendam)\b", re.I),
    re.compile(r"\b(\w+)\s+(?:vara\s*matt\w+|varala|vandhala|illa|sapdala|sappidala)\b", re.I),
    re.compile(r"\bwithout\s+(\w+)", re.I),
    re.compile(r"\bexcept\s+(\w+)", re.I),
]
AMBIGUOUS = re.compile(r"\b(half|paadhi|some of us|yaarellam|yaar yaar|who all|not sure|theriyala)\b", re.I)
STOP = set(
    "for la ku ah da di naan nan i me my ellarum everyone all split the a an and paid pay spent bought rs rupees "
    "kuduthen kuduthaen kuduthuten koduthen so nu sonna ok only ellam".split()
)


class RulesExtractor:
    name = "rules"

    def extract(self, messages, member_names):
        lower = {n.lower(): n for n in member_names}
        out = []
        for m in messages:
            if not PAID.search(m.text):
                continue
            amount = self._amount(m.text)
            if amount is None:
                continue
            payer = m.sender
            pm = re.search(r"\b(\w+)\s+(?:paid|kuduthaan|kuduthaar)\b", m.text, re.I)
            if pm and pm.group(1).lower() in lower:
                payer = lower[pm.group(1).lower()]
            desc = self._description(m.text, amount)
            mentioned = [lower[w.lower()] for w in re.findall(r"\w+", m.text) if w.lower() in lower]
            item = {
                "msg_id": m.id,
                "payer": payer,
                "amount": amount,
                "description": desc,
                "participants": "all",
                "needs_clarification": False,
                "question": None,
                "confidence": 0.9,
            }
            if AMBIGUOUS.search(m.text):
                item.update(
                    needs_clarification=True,
                    confidence=0.5,
                    question=f"{desc} ({amount}): who shared this expense?",
                )
            elif re.search(r"\bmattum\b", m.text, re.I) and mentioned:
                item["participants"] = sorted(set(mentioned))
            else:
                excluded = set()
                for rx in EXCLUDE:
                    for g in rx.findall(m.text):
                        if g.lower() in lower:
                            excluded.add(lower[g.lower()])
                if excluded:
                    item["participants"] = [n for n in member_names if n not in excluded]
            out.append(item)
        return out

    @staticmethod
    def _amount(text):
        for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)(?:\s?(k)\b)?", text, re.I):
            tail = text[m.end():m.end() + 12]
            if NOT_MONEY_AFTER.match(tail) and not m.group(2):
                continue
            val = float(m.group(1).replace(",", ""))
            if m.group(2):
                val *= 1000
            if val > 0:
                return int(val) if val == int(val) else val
        return None

    @staticmethod
    def _description(text, amount):
        t = re.sub(r"\d[\d,]*(?:\.\d+)?k?", " ", text)
        words = [w for w in re.findall(r"[A-Za-z]+", t) if w.lower() not in STOP and len(w) > 2]
        return " ".join(words[:2]).lower() or "expense"
