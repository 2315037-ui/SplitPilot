# SplitPilot: write-up (Track 1, Autopilot)

## Problem
Group trips and hostel life run on WhatsApp. Expenses are buried in chat, in Tamil, Tanglish and English, with exceptions ("Kavi ku vendaam"), repeats, and unclear shares. Settling up takes about an hour of scrolling and arguing, and apps like Splitwise fail because nobody enters data daily.

## What the agent does, end to end
1. Parses the exported chat. 2. **Shield** quarantines injection attempts and masks personal data. 3. A reader (LLM, or offline rules as fallback) turns messages into structured expenses. 4. **Shield (output)** rejects any expense whose amount is not literally in the source message. 5. Duplicates are held; ambiguous items become questions to the organiser. 6. Plain Python computes balances in integer paise and the fewest payments (exact search up to 12 people). 7. After approval, each person is **emailed their own amount with a UPI link**; unpaid ones get reminders after 2 days. 8. Every step is written to a hash-chained audit log.

## Design choices
- **LLM reads, Python calculates, a human approves, tools act.** Each part does only what it is reliable at.
- **Ask, don't guess:** low confidence or unclear shares go to the organiser.
- **Degrade, don't stop:** LLM failure falls back to rules; one failed email does not stop the others.

## Safety
Injection quarantine; grounded-amount check on model output; PII masking; approval gate; idempotent sending; data minimisation; tamper-evident audit log. Details in README.

## Evidence
- 41 automated tests (settlement vs brute force on 500 random cases, shield, parser, audit tamper detection, LLM stub incl. tampered output and configuration errors, idempotent email, reminders, reader-mode fallbacks, full UI flow).
- Labelled 96-message chat with planted traps (3 exclusions, 2 duplicates, 2 ambiguous, 2 injections): see `docs/evaluation_rules.md`, and regenerate with `--extractor llm` for the LLM numbers.
- Time: about 60 min by hand (estimate) vs seconds for the agent plus the organiser's review.

## Limitations
Equal splits only; WhatsApp text export only; heuristic injection patterns backed by output grounding; rules reader is a fallback, not the main extractor.
