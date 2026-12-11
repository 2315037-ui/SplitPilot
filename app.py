"""SplitPilot - Streamlit front-end. Run:  streamlit run app.py"""
from pathlib import Path

import pandas as pd
import streamlit as st

from splitpilot import audit as audit_mod
from splitpilot.mailer import load_state, mark_paid, send_all, send_reminders
from splitpilot.members import load_members
from splitpilot.models import fmt
from splitpilot.pipeline import accept_duplicate, apply_answers, effective_expenses
from splitpilot.runner import finalise, new_run_dir, pick_extractor, reader_notice, start_run
from splitpilot.settle import compute_settlement

ROOT = Path(__file__).parent
st.set_page_config(page_title="SplitPilot", page_icon="💸", layout="wide")
st.title("💸 SplitPilot")
st.caption("Upload a WhatsApp trip chat. The agent finds every expense, settles it, and emails each person after you approve.")

with st.sidebar:
    trip = st.text_input("Trip / group name", "Ooty Trip")
    extractor_choice = st.selectbox("Reader", ["auto", "llm", "rules"], help="auto = LLM if ANTHROPIC_API_KEY is set, otherwise offline rules")
    send_mode = st.selectbox("Email mode", ["dry", "smtp"], help="dry = write .eml files to the run's outbox folder")
    chat_file = st.file_uploader("WhatsApp chat export (.txt)", type=["txt"])
    members_file = st.file_uploader("Members CSV (name,email,upi_id)", type=["csv"])
    use_sample = st.checkbox("Use the sample Ooty chat", value=chat_file is None)
    go = st.button("Analyse chat", type="primary")

if go:
    chat_text = (ROOT / "data/sample_trip_chat.txt").read_text(encoding="utf-8") if use_sample or not chat_file else chat_file.getvalue().decode("utf-8")
    members_text = members_file.getvalue().decode("utf-8") if members_file else (ROOT / "data/members.csv").read_text()
    members = load_members(members_text)
    run_dir = new_run_dir(str(ROOT / "runs"))
    with st.spinner("Reading the chat..."):
        analysis, audit = start_run(chat_text, members, pick_extractor(extractor_choice), run_dir)
    st.session_state.update(
        analysis=analysis,
        run_dir=str(run_dir),
        members=members,
        sent=None,
        reader_choice=extractor_choice,
    )

if "analysis" not in st.session_state:
    st.info("Pick the sample chat or upload your own, then press **Analyse chat**.")
    st.stop()

analysis, run_dir, members = st.session_state["analysis"], Path(st.session_state["run_dir"]), st.session_state["members"]
audit = audit_mod.AuditLog(run_dir / "audit.jsonl")
names = [m.name for m in members]

c1, c2, c3, c4 = st.columns(4)
c1.metric("Messages read", len(analysis.messages))
c2.metric("Blocked by Shield", len(analysis.blocked))
c3.metric("Duplicates held", sum(e.status == "duplicate" for e in analysis.expenses))
c4.metric("Questions for you", sum(e.status == "needs_answer" for e in analysis.expenses))
notice_level, notice_text = reader_notice(st.session_state.get("reader_choice", "auto"), analysis)
if notice_level == "error":
    st.error(notice_text)
else:
    st.caption(notice_text)

tab_review, tab_settle, tab_after, tab_audit = st.tabs(["1. Review", "2. Settlement & approval", "3. Reminders", "Audit log"])

with tab_review:
    if analysis.blocked:
        st.subheader("🛡️ Blocked by Shield (never sent to the model)")
        st.dataframe(pd.DataFrame([{"msg": b.msg_id, "sender": b.sender, "text": b.text, "reason": b.reason} for b in analysis.blocked]), hide_index=True, width="stretch")
    if analysis.rejected:
        st.subheader("Rejected model output")
        st.dataframe(pd.DataFrame([{"msg": r.msg_id, "reason": r.reason} for r in analysis.rejected]), hide_index=True, width="stretch")

    qs = [e for e in analysis.expenses if e.status == "needs_answer"]
    if qs:
        st.subheader("❓ The agent needs you (it will not guess)")
        with st.form("answers"):
            picked = {}
            for e in qs:
                st.markdown(f"**#{e.msg_id}** {e.payer} paid {fmt(e.amount_paise)} for *{e.description}*  \n> {e.source_text}")
                picked[e.msg_id] = st.multiselect(e.question, names, default=names, key=f"q{e.msg_id}")
            if st.form_submit_button("Apply answers"):
                apply_answers(analysis, picked, audit)
                st.rerun()

    dups = [e for e in analysis.expenses if e.status == "duplicate"]
    if dups:
        st.subheader("♊ Possible duplicates (excluded)")
        for e in dups:
            col_a, col_b = st.columns([5, 1])
            col_a.write(f"#{e.msg_id} {e.payer} {fmt(e.amount_paise)} {e.description} - {e.note}")
            if col_b.button("Count it", key=f"dup{e.msg_id}"):
                accept_duplicate(analysis, e.msg_id, audit)
                st.rerun()

    st.subheader("✅ Expenses that will be counted")
    ok = effective_expenses(analysis)
    st.dataframe(pd.DataFrame([{"msg": e.msg_id, "payer": e.payer, "amount": e.amount_paise / 100, "for": e.description, "shared by": ", ".join(e.participants) if len(e.participants) < len(names) else "everyone"} for e in ok]), hide_index=True, width="stretch")

with tab_settle:
    ok = effective_expenses(analysis)
    if not ok:
        st.warning("No confirmed expenses yet.")
    else:
        s = compute_settlement(ok, names)
        st.success(f"Total spend {fmt(s.total_paise)}. Everyone is settled with **{len(s.transfers)}** payments. Balances sum to exactly zero.")
        st.dataframe(pd.DataFrame([{"from": t.frm, "to": t.to, "amount": fmt(t.amount_paise)} for t in s.transfers]), hide_index=True, width="stretch")
        st.dataframe(pd.DataFrame([{"person": n, "paid": fmt(s.paid[n]), "share": fmt(s.share[n]), "net": fmt(s.balances[n])} for n in names]), hide_index=True, width="stretch")
        pending = sum(e.status == "needs_answer" for e in analysis.expenses)
        if pending:
            st.warning(f"{pending} question(s) are still unanswered and are NOT in this settlement.")
        approve = st.checkbox("I reviewed this settlement and approve sending emails")
        if st.button("Send emails", disabled=not approve, type="primary"):
            audit.record("approval", "approved", f"organiser approved sending in '{send_mode}' mode")
            fin = finalise(analysis, trip, run_dir, audit)
            st.session_state["sent"] = send_all(fin, members, trip, run_dir, send_mode, audit)
        if st.session_state.get("sent"):
            st.dataframe(pd.DataFrame(st.session_state["sent"]), hide_index=True, width="stretch")
            if send_mode == "dry":
                st.caption(f"Dry run: emails written to `{run_dir / 'outbox'}`")

with tab_after:
    if (run_dir / "state.json").exists():
        state = load_state(run_dir)
        st.dataframe(pd.DataFrame([{"from": t["from"], "to": t["to"], "amount": fmt(t["amount_paise"]), "emailed": t["sent_at"] or "-", "paid": t["paid"], "reminders": t["reminders"]} for t in state["transfers"]]), hide_index=True, width="stretch")
        cols = st.columns(2)
        who = cols[0].selectbox("Mark as paid", [f"{t['from']} -> {t['to']}" for t in state["transfers"] if not t["paid"]] or ["(none)"])
        if cols[0].button("Mark paid") and "->" in who:
            a, b = who.split(" -> ")
            mark_paid(run_dir, a, b, audit)
            st.rerun()
        days = cols[1].number_input("Remind if unpaid for (days)", 0.0, 30.0, 2.0)
        if cols[1].button("Send reminders"):
            st.write(send_reminders(run_dir, members, send_mode, audit, days=days) or "Nobody is due a reminder yet.")
    else:
        st.info("Send the settlement emails first.")

with tab_audit:
    ok_chain, n, bad = audit_mod.verify(run_dir / "audit.jsonl")
    st.write(f"Hash chain: {'✅ valid' if ok_chain else f'❌ broken at #{bad}'} ({n} entries)")
    st.dataframe(pd.DataFrame([{"#": e["seq"], "time": e["ts"][11:19], "step": e["step"], "decision": e["decision"], "why": e["reason"]} for e in audit_mod.read_entries(run_dir / "audit.jsonl")]), hide_index=True, width="stretch")
