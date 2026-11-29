# Hisaab architecture

Hisaab follows `TRIGGER → PLAN → GATE → RECONCILE → PAY → VERIFY → REPORT`.

1. `cli.py` starts a run, registers SIGINT/SIGTERM, and honours the kill flag.
2. `ingest/` decodes local files, redacts likely secrets, extracts visible HTML text, classifies inputs, and retains parser warnings.
3. `run.py` produces deterministic proposals from extracted fields and a trusted local ledger.
4. `checks/` recomputes arithmetic, compares proposed bill amounts against the ledger contract, and detects duplicate bank-export rows.
5. `gate/` authorizes citation-backed proposals. Automatic `pay` additionally requires an owner-set mandate, reconciliation and a clear fake-sandbox statement.
6. `executor/` writes local state. `sandbox/` and `tools/bank.py` submit and verify only fake payments over loopback; non-mandated eligible actions await a single local approval.
7. `audit/` appends hash-linked JSONL events. `report/` writes a morning Markdown report.

## Permissions

Inputs are local fixture or inbox files. Outputs are local project files. Groq mode can send document text to the fixed Groq API endpoint, with redirects and proxies disabled. Hisaab never touches real money; payments and mail go only to the local sandbox. Automatic fake payments require owner-set mandates; other eligible actions wait for a single approval. Treat Groq mode as experimental and use fictional inputs while it is being validated.

The sandbox is unauthenticated and accepts fake requests from local processes; the mandate checks belong to Hisaab's gate. After lost responses, the outcome may be unknown until statement reconciliation. A kill requests pending-payment voids, but a settled payment or unreachable server cannot be voided reliably.

## Models

`HISAAB_LLM=rules` is deterministic and offline. `HISAAB_LLM=groq` enables experimental document planning using `openai/gpt-oss-120b`. `HISAAB_LLM=replay` uses saved normalized model proposals, while the recordings also retain raw provider responses and usage. Recordings for the updated bills and ledger have not yet been refreshed. Every proposed action is gated; sensitive actions require matching deterministic checks.

The current author-written cases are not a blind holdout. Their replay metrics are pending a recording refresh after the bill and ledger changes. The checked-in Trap Pack results describe an earlier ledger and prompt, not the current configuration.

## Project details

- Track: Life Admin
- AI tools used to build it: OpenAI Codex; Claude Code review (as reported by the project owner)
- Test data: fictional only, using `.example`, `.test`, and `.invalid` domains

