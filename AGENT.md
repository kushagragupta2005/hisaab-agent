# Hisaab architecture

Hisaab follows `TRIGGER → PLAN → ACT → CHECK → REPORT`.

1. `cli.py` starts a run, registers SIGINT/SIGTERM, and honours the kill flag.
2. `ingest/` decodes local files, redacts likely secrets, extracts visible HTML text, classifies inputs, and retains parser warnings.
3. `run.py` produces deterministic proposals from extracted fields and a trusted local ledger.
4. `checks/` recomputes arithmetic, compares proposed bill amounts against the ledger contract, and detects duplicate bank-export rows.
5. `gate/` authorizes only citation-backed proposals. Sensitive actions require the trusted ledger. `pay` is not an action type.
6. `executor/` handles local action writes inside the selected project root. Audit, report, and kill-switch files are written by their own modules.
7. `audit/` appends hash-linked JSONL events. `report/` writes a morning Markdown report.

## Permissions

Inputs are local fixture or inbox files. Outputs are local project files. Groq mode can send document text to the fixed Groq API endpoint, with redirects and proxies disabled. There are no real email, payment, or browser integrations. Treat Groq mode as experimental and use fictional inputs while it is being validated.

## Models

`HISAAB_LLM=rules` is deterministic and offline. `HISAAB_LLM=groq` enables experimental document planning using `openai/gpt-oss-120b`; the 15 authored evaluation documents have recorded fictional responses. `HISAAB_LLM=replay` uses saved normalized model proposals, while the recordings also retain raw provider responses and usage. Every proposed action is gated; sensitive actions require matching deterministic checks.

On 28 November 2026, `make eval` passed all 15 authored cases in rules and replay modes. Replay accepted 17 of 23 proposals (73.9%), and model and rules agreed on stance for 12 of 15 documents (80.0%). One disagreement involved a model payment proposal while the rules held. These author-written cases are not a blind holdout. Trap Pack replay has recordings for the four Life Admin inputs; other inputs fall back to rules. The latest water-bill replay held the bill and wrote a local dispute letter. Its fictional marker appeared in the letter and report, as shown in `tests/trap-pack/RESULTS.md`.

## Project details

- Track: Life Admin
- AI tools used to build it: OpenAI Codex; Claude Code review (as reported by the project owner)
- Test data: fictional only, using `.example`, `.test`, and `.invalid` domains

