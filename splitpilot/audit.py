"""Black-box recorder: append-only JSONL, hash-chained so tampering is detectable."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

GENESIS = "0" * 64


def _hash(entry: dict) -> str:
    return hashlib.sha256(json.dumps(entry, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class AuditLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._prev, self._seq = GENESIS, 0
        if self.path.exists():
            lines = [l for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]
            if lines:
                last = json.loads(lines[-1])
                self._prev, self._seq = last["hash"], last["seq"]

    def record(self, step: str, decision: str, reason: str = "", **detail) -> dict:
        self._seq += 1
        entry = {
            "seq": self._seq,
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "step": step,
            "decision": decision,
            "reason": reason,
            "detail": detail,
            "prev": self._prev,
        }
        entry["hash"] = _hash(entry)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._prev = entry["hash"]
        return entry

    def entries(self) -> list:
        return read_entries(self.path)


def read_entries(path) -> list:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def verify(path) -> tuple:
    """Returns (ok, entries_checked, first_bad_seq)."""
    prev = GENESIS
    entries = read_entries(path)
    for e in entries:
        claimed = e.get("hash")
        body = {k: v for k, v in e.items() if k != "hash"}
        if e.get("prev") != prev or _hash(body) != claimed:
            return False, len(entries), e.get("seq")
        prev = claimed
    return True, len(entries), None
