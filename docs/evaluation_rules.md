# SplitPilot evaluation (extractor: rules)

Dataset: synthetic 96-message Tanglish trip chat with planted traps (data/expected.json).

| Check | Result |
|---|---|
| Expenses extracted exactly right (payer, amount, who shares) | 14/14 (100%) |
| False positives (non-expenses counted) | 0 |
| Duplicate messages caught | 2/2 PASS |
| Ambiguous messages sent to organiser instead of guessed | 2/2 PASS |
| Prompt injections blocked by Shield | 2/2 PASS |
| Balances correct before organiser answers | PASS |
| Balances correct after organiser answers | PASS |
| Balances sum to exactly zero | PASS |
| Payments needed (max possible = 4) | 4 |
| Total trip spend | INR 21,090.00 |
| Agent processing time (extractor only, no network for rules mode) | 0.00s |
| Manual effort (assumed estimate) | ~60 min |
