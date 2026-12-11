from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def test_ui_full_flow_analyse_answer_approve_send():
    at = AppTest.from_file(APP, default_timeout=60).run()
    next(s for s in at.selectbox if s.label == "Reader").set_value("rules")
    next(b for b in at.button if b.label == "Analyse chat").click().run()
    assert not at.exception
    assert dict((m.label, m.value) for m in at.metric)["Blocked by Shield"] == "2"
    next(b for b in at.button if b.label == "Apply answers").click().run()   # keep default "everyone"
    assert not at.exception
    send = next(b for b in at.button if b.label == "Send emails")
    assert send.disabled  # cannot send without approval tick
    next(c for c in at.checkbox if "approve" in c.label).check().run()
    next(b for b in at.button if b.label == "Send emails").click().run()
    assert not at.exception
    runs = sorted((Path(APP).parent / "runs").iterdir())
    assert len(list((runs[-1] / "outbox").glob("*.eml"))) >= 4
