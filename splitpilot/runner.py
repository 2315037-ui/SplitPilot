"""One place that wires the steps together (used by both the CLI and the Streamlit app)."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from .audit import AuditLog
from .chat_parser import parse_chat
from .extractor_llm import LLMExtractor
from .extractor_rules import RulesExtractor
from .pipeline import analyse
from .settle import compute_settlement
from .mailer import init_state
from .reports import write_reports
from .pipeline import effective_expenses

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_environment(env_file=None):
    """Load project settings from .env without overriding explicit process env."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)


def pick_extractor(choice: str = "auto"):
    load_environment()
    if choice == "llm" or (choice == "auto" and os.environ.get("ANTHROPIC_API_KEY")):
        return LLMExtractor()
    return RulesExtractor()


def reader_notice(choice: str, analysis):
    """Return (level, text) for the reader status shown in the UI."""
    if analysis.fallback_reason and choice == "auto":
        return "caption", "Reader used: rules (automatic fallback)"
    if analysis.fallback_reason and choice == "llm":
        return (
            "error",
            "LLM extraction failed; the displayed expenses came from Rules. "
            f"Details: {analysis.fallback_reason}",
        )
    return "caption", f"Reader used: {analysis.extractor_used}"


def new_run_dir(base="runs") -> Path:
    p = Path(base) / datetime.now().strftime("%Y%m%d-%H%M%S")
    p.mkdir(parents=True, exist_ok=True)
    return p


def start_run(chat_text, members, extractor, run_dir):
    audit = AuditLog(Path(run_dir) / "audit.jsonl")
    messages = parse_chat(chat_text)
    audit.record("ingest", "parsed", f"parsed {len(messages)} chat messages", messages=len(messages))
    analysis = analyse(messages, members, extractor, audit)
    return analysis, audit


def finalise(analysis, trip, run_dir, audit):
    exps = effective_expenses(analysis)
    names = [m.name for m in analysis.members]
    s = compute_settlement(exps, names)
    audit.record(
        "settle", "computed",
        f"{len(exps)} expenses, total {s.total_paise / 100:.2f}; balances sum to zero; {len(s.transfers)} transfers settle everyone",
        expenses=len(exps), transfers=[(t.frm, t.to, t.amount_paise) for t in s.transfers],
    )
    write_reports(run_dir, exps, s, analysis.members, trip)
    init_state(run_dir, trip, s)
    return s
