import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

import splitpilot.pipeline as pipeline
import splitpilot.runner as runner
from splitpilot.audit import AuditLog
from splitpilot.chat_parser import parse_chat
from splitpilot.extractor_llm import LLMExtractor
from splitpilot.extractor_rules import RulesExtractor
from splitpilot.members import load_members
from splitpilot.pipeline import effective_expenses


MEMBERS = load_members(
    "name,email,upi_id\nRavi,r@x.com,r@upi\nKavi,k@x.com,k@upi\nArun,a@x.com,a@upi\n"
)
CHAT = """12/03/24, 8:01 am - Ravi: Petrol 900 paid, ellarum split
12/03/24, 8:02 am - Kavi: Lunch 600 kuduthen, Arun ku vendaam
"""
DUPLICATE_CHAT = """12/03/24, 8:01 am - Ravi: Petrol 900 paid, ellarum split
12/03/24, 8:02 am - Ravi: Petrol 900 paid, ellarum split
"""


def reply_for_both_messages():
    return json.dumps({"expenses": [
        {"msg_id": 1, "payer": "Ravi", "amount": 900, "description": "petrol", "participants": "all", "confidence": 0.95},
        {"msg_id": 2, "payer": "Kavi", "amount": 600, "description": "lunch", "participants": "all", "confidence": 0.9},
    ]})


def reply_for_first_duplicate_message():
    return json.dumps({"expenses": [
        {"msg_id": 1, "payer": "Ravi", "amount": 900, "description": "petrol", "participants": "all", "confidence": 0.95},
    ]})


class SequenceClient:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=outcome)])


def use_client(monkeypatch, client, *, batch_size=30):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")
    monkeypatch.setattr(
        runner,
        "LLMExtractor",
        lambda: LLMExtractor(client=client, batch_size=batch_size, retries=0),
    )


def analyze(chat, extractor, tmp_path):
    return pipeline.analyse(
        parse_chat(chat),
        MEMBERS,
        extractor,
        AuditLog(tmp_path / "audit.jsonl"),
    )


def test_auto_uses_successful_llm_when_configured(monkeypatch, tmp_path):
    client = SequenceClient([reply_for_both_messages()])
    use_client(monkeypatch, client)

    analysis = analyze(CHAT, runner.pick_extractor("auto"), tmp_path)

    assert client.calls == 1
    assert analysis.extractor_used == "llm"
    assert not analysis.fallback_reason
    assert len(analysis.expenses) == 2


def test_auto_falls_back_to_rules_after_llm_failure(monkeypatch, tmp_path):
    client = SequenceClient([ConnectionError("WinError 10013: socket access forbidden")])
    use_client(monkeypatch, client)

    analysis = analyze(CHAT, runner.pick_extractor("auto"), tmp_path)

    assert client.calls == 1
    assert analysis.extractor_used == "rules"
    assert "WinError 10013" in analysis.fallback_reason
    assert len(analysis.expenses) == 2
    assert len(effective_expenses(analysis)) == 2


def test_rules_mode_does_not_construct_or_call_anthropic(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")

    def unexpected_llm():
        pytest.fail("Rules mode must not initialize the Anthropic reader")

    monkeypatch.setattr(runner, "LLMExtractor", unexpected_llm)
    extractor = runner.pick_extractor("rules")
    analysis = analyze(CHAT, extractor, tmp_path)

    assert isinstance(extractor, RulesExtractor)
    assert analysis.extractor_used == "rules"
    assert not analysis.fallback_reason


def test_explicit_llm_failure_is_reported_with_actual_error(monkeypatch, tmp_path):
    client = SequenceClient([ConnectionError("WinError 10013: socket access forbidden")])
    use_client(monkeypatch, client)

    analysis = analyze(CHAT, runner.pick_extractor("llm"), tmp_path)
    level, message = runner.reader_notice("llm", analysis)

    assert analysis.extractor_used == "rules"  # fallback results are identified honestly
    assert level == "error"
    assert "LLM extraction failed" in message
    assert "WinError 10013" in message
    assert client.calls == 1


def test_partial_llm_results_are_discarded_and_fallback_expenses_are_deduplicated(
    monkeypatch, tmp_path
):
    client = SequenceClient([
        reply_for_first_duplicate_message(),
        ConnectionError("WinError 10013: socket access forbidden"),
    ])
    use_client(monkeypatch, client, batch_size=1)
    rules_calls = []
    real_rules = pipeline.RulesExtractor

    class RecordingRulesExtractor(real_rules):
        def extract(self, messages, member_names):
            rules_calls.append(len(messages))
            return super().extract(messages, member_names)

    monkeypatch.setattr(pipeline, "RulesExtractor", RecordingRulesExtractor)
    analysis = analyze(DUPLICATE_CHAT, runner.pick_extractor("auto"), tmp_path)

    assert client.calls == 2
    assert rules_calls == [2]
    assert analysis.extractor_used == "rules"
    assert [e.msg_id for e in analysis.expenses] == [1, 2]
    assert [e.status for e in analysis.expenses] == ["accepted", "duplicate"]
    assert len(effective_expenses(analysis)) == 1


def test_auto_fallback_ui_notice_is_neutral_not_an_error():
    analysis = SimpleNamespace(
        extractor_used="rules",
        fallback_reason="ExtractionError: WinError 10013",
    )

    level, message = runner.reader_notice("auto", analysis)

    assert level == "caption"
    assert message == "Reader used: rules (automatic fallback)"


def test_auto_fallback_review_page_has_no_red_error_banner(monkeypatch, tmp_path):
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    client = SequenceClient([ConnectionError("WinError 10013: socket access forbidden")])
    use_client(monkeypatch, client)

    def pick_failing_llm(choice):
        assert choice == "auto"
        return LLMExtractor(client=client, retries=0)

    def temporary_run_dir(_base):
        run_dir = tmp_path / "run"
        run_dir.mkdir(exist_ok=True)
        return run_dir

    monkeypatch.setattr(runner, "pick_extractor", pick_failing_llm)
    monkeypatch.setattr(runner, "new_run_dir", temporary_run_dir)
    at = AppTest.from_file(str(app_path), default_timeout=60).run()
    next(selectbox for selectbox in at.selectbox if selectbox.label == "Reader").set_value("auto")
    next(button for button in at.button if button.label == "Analyse chat").click().run()

    assert not at.exception
    assert not at.error
    assert any("automatic fallback" in caption.value for caption in at.caption)
