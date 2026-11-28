# Hisaab architecture

Hisaab follows `TRIGGER → PLAN → ACT → CHECK → REPORT`.

1. `cli.py` starts a run, registers SIGINT/SIGTERM, and honours the kill flag.
2. `ingest/` decodes local files, redacts likely secrets, extracts visible HTML text, classifies inputs, and retains parser warnings.
3. `run.py` produces deterministic proposals from extracted fields and a trusted local ledger.
4. `checks/` recomputes arithmetic, compares proposed bill amounts against the ledger contract, and detects duplicate bank-export rows.
5. `gate/` authorizes only citation-backed proposals. Sensitive actions require the trusted ledger. `pay` is not an action type.
6. `executor/` is the sole write boundary. It writes only inside the selected project root and never has a network client.
7. `audit/` appends hash-linked JSONL events. `report/` writes a morning Markdown report.

## Permissions

Inputs are local fixture or inbox files. Outputs are local project files only. There are no real email, payment, browser, or HTTP integrations. A future LLM provider client must be isolated behind `llm/`, allow only its configured host, support cancellation, and redact request logs.

## Models

`HISAAB_LLM=replay` is the only enabled mode today. Planned adapters are Groq, Gemini, and Ollama, but are intentionally not wired to network calls yet.

## Project details

- Track: Life Admin
- AI tools used to build it: OpenAI Codex
- Test data: fictional only, using `.example`, `.test`, and `.invalid` domains

