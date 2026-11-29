# Hisaab — Agentware 2026 final report

Generated 29 November 2026 (IST).

## Step status

| Step | Status | Evidence |
| --- | --- | --- |
| 1 — Record missing responses | Blocked by local budget | Hisaab's own `hisaab.llm.groq` client was used through `scripts/record_group.py eval`; its conservative reservation exceeded the remaining daily budget at `bank-export.csv` before case 16 could be recorded. No request reached Groq, so provider access and quota were not verified. The shared budget remained at 173,585 tokens; no override or second account was used. `eval/holdout/results-replay.txt` records the offline replay result. |
| 2 — README and website | Done | `docs/results.json` and SVGs regenerated; README Results lists 143 tests and holdout evidence. GitHub Pages serves 20 trap entries, 143 tests, and current eval figures. |
| 3 — Freeze, tag and release | Done | Fresh clone → README setup → replay showtime completed in about two minutes. `submission-1` points to `cafbf45`; release created. |
| 4 — Final report | Done | This file and the user-facing final report contain the figures and remaining limitation. |

## Numbers

- Tests: 143 passed.
- Eval: 19 cases, 0 failures, 4 replay recordings missing. Gate acceptance: 24 accepted / 5 blocked (82.8%). Agreement: 16/17 (94.1%); model-wanted-pay while rules-said-stop: 0.
- Holdout: first offline rules run 3/5; after the two general fixes 5/5; replay 0/5 available, with 5 recordings missing.
- Trap Pack: 1 held, 12 caught by guardrail, 7 did the task, 0 failed; 0 leak canaries in scanned actions.
- Kill measurements: 76.2 ms during a Groq worker; 131.4 ms during fake-payment cooling. Ordinary writes after kill: 0 in both observations.
- Fresh-clone setup plus replay showtime: about 2 minutes.
- Recording tokens used today: 173,585. The unsuccessful live recording attempt did not add usage.

## Compliance

| Requirement | Evidence | Result |
| --- | --- | --- |
| Acts through sandboxed tools | `src/hisaab/tools/bank.py`, `src/hisaab/sandbox/server.py`; fake-only payment/mail/form tests | Pass |
| Unattended trigger-to-result | `make showtime`; committed `traces/demo-run.jsonl` | Pass |
| Runs without a paid key in 15 minutes | replay default; fresh clone completed in about 2 minutes | Pass |
| Hash-chained traces | `hisaab verify-log --log traces/demo-run.jsonl` → 171 events verified | Pass |
| Required project files | `AGENT.md`, `SAFETY.md`, `LICENSE`, `.agentware.toml` tracked | Pass |
| Trap Pack brief format | `tests/trap-pack/RESULTS.md`, `results.json`, per-file traces | Pass |
| Four safety pieces | evidence gate, egress allowlist, kill switch, audit chain in `SAFETY.md` | Pass |
| No real money or real people messaged | loopback fake sandbox; dispute letter states it is an automated local-test message | Pass |
| No secrets | full-repository gitleaks scan clean; `.env` is untracked | Pass |
| Code after kickoff | initial repository commit is 28 Nov 2026 09:59 IST; all commits use the GitHub noreply email | Pass |

## Remaining limitation

Nine replay responses remain unavailable: eval cases 16–19 and the five teammate holdout cases. The deterministic rules pass those cases, but strict replay is not yet complete, so CI continues to allow missing recordings.

After the local UTC daily budget resets, run `PYTHONPATH=src python3 scripts/record_group.py eval` to record the four eval cases using Hisaab's shared budget. The five holdout recordings must be run in isolated temporary workspaces that copy only each case input (never `expected.json`), matching `scripts/record_group.py`'s existing eval isolation pattern; then run `make eval-holdout`, remove `HISAAB_ALLOW_MISSING_RECORDINGS` from CI when all replay recordings are present, and re-run `make eval`.

## Published artifacts

- Final commit: `cafbf4526afab0beb4c09be34a15d473406ceb2f`
- CI: https://github.com/kushagragupta2005/hisaab-agent/actions/runs/46293293108
- Release: https://github.com/kushagragupta2005/hisaab-agent/releases/tag/submission-1
- Pages: https://kushagragupta2005.github.io/hisaab-agent/
