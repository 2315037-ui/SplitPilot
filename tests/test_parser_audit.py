import json

from splitpilot import audit
from splitpilot.chat_parser import parse_chat

CHAT = """12/03/24, 8:00 am - Messages are encrypted. Nobody can read.
12/03/24, 8:01 am - Ravi: Petrol 2400 paid
split ellarum
12/03/24, 8:02 am - Kavi: <Media omitted>
12/03/24, 8:03 am - Kavi added Siva
[13/03/2024, 9:15:02 pm] Meena: Auto 240 kuduthen
"""


def test_parser_handles_multiline_system_media_and_ios_style():
    msgs = parse_chat(CHAT)
    assert [m.sender for m in msgs] == ["Ravi", "Meena"]
    assert "split ellarum" in msgs[0].text
    assert [m.id for m in msgs] == [1, 2]


def test_audit_chain_detects_tampering(tmp_path):
    log = audit.AuditLog(tmp_path / "a.jsonl")
    for i in range(5):
        log.record("step", "ok", f"reason {i}", n=i)
    assert audit.verify(tmp_path / "a.jsonl")[0]
    lines = (tmp_path / "a.jsonl").read_text().splitlines()
    e = json.loads(lines[2])
    e["reason"] = "edited after the fact"
    lines[2] = json.dumps(e)
    (tmp_path / "a.jsonl").write_text("\n".join(lines) + "\n")
    ok, _, bad = audit.verify(tmp_path / "a.jsonl")
    assert not ok and bad == 3
