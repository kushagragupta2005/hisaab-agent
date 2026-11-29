# Hisaab architecture

Hisaab follows `TRIGGER → PLAN → GATE → RECONCILE → PAY → VERIFY → REPORT`.

1. `cli.py` starts a run, registers SIGINT/SIGTERM, and honours the kill flag.
2. `ingest/` decodes local files, redacts likely secrets, extracts visible HTML text, classifies inputs, and retains parser warnings.
3. `run.py` produces deterministic proposals from extracted fields and a trusted local ledger.
4. `checks/` recomputes arithmetic, compares proposed bill amounts against the ledger contract, and detects duplicate bank-export rows.
5. `gate/` authorizes citation-backed proposals. Automatic `pay` additionally requires an owner-set mandate, reconciliation and a clear fake-sandbox statement.
6. `executor/` writes local state. `sandbox/` and `tools/bank.py` submit and verify only fake payments over loopback; non-mandated eligible actions await a single local approval.
7. `audit/` appends hash-linked JSONL events. `report/` writes a morning Markdown report.

Health renewals are compared with a previous ledger premium and the current plan in the notice. A cheaper same-cover switch is drafted with quoted fields in `outbox/`; the gate checks policy, cover and price, and submission requires the owner's explicit local approval. The fake sandbox deduplicates repeated form submissions by idempotency key.

## Permissions

Inputs are local fixture or inbox files. Outputs are local project files. Groq mode can send document text to the fixed Groq API endpoint, with redirects and proxies disabled. Hisaab never touches real money; payments and mail go only to the local sandbox. Automatic fake payments require owner-set mandates; other eligible actions wait for a single approval. Treat Groq mode as experimental and use fictional inputs while it is being validated.

The sandbox is unauthenticated and accepts fake requests from local processes; the mandate checks belong to Hisaab's gate. After lost responses, the outcome may be unknown until statement reconciliation. A kill requests pending-payment voids, but a settled payment or unreachable server cannot be voided reliably.

| Tool or component | Reads | Writes | Network host | Enforcement |
| --- | --- | --- | --- | --- |
| `lookup_payee` | Known payees and contracts from the loaded ledger | Its result is appended to the run audit | None | [llm/tools.py:61](src/hisaab/llm/tools.py#L61) |
| `past_bills` | Ledger past bills for a known payee | Its result is appended to the run audit | None | [llm/tools.py:61](src/hisaab/llm/tools.py#L61) |
| `bank_transactions` | Parsed bank-export rows for a known payee | Its result is appended to the run audit | None | [llm/tools.py:61](src/hisaab/llm/tools.py#L61) |
| `check_official_rule` | A fixed topic, trusted official-source file and optional recording | Local public-response recording and sanitized result audit | `api.keenable.ai` | [tools/official.py](src/hisaab/tools/official.py), [llm/tools.py](src/hisaab/llm/tools.py) |
| Groq planner | Fictional document, ledger and bounded tool results | Optional local recordings and audit | `api.groq.com` | [llm/groq.py:74](src/hisaab/llm/groq.py#L74), [egress.py:5](src/hisaab/egress.py#L5) |
| Sandbox client | Sandbox statement and project identity | Fake payments, mail, forms, void requests and audit | `127.0.0.1` | [tools/bank.py:36](src/hisaab/tools/bank.py#L36), [egress.py:15](src/hisaab/egress.py#L15) |
| Executor | Gated proposals and ledger | Project-local data, reminders and drafts | None | [executor/local.py:56](src/hisaab/executor/local.py#L56) |
| Dashboard and kill | Run audit, sandbox state and kill reports | Kill flag, safety void, kill audit and report | Listens on `127.0.0.1` only | [dashboard.py:99](src/hisaab/dashboard.py#L99), [kill.py:38](src/hisaab/kill.py#L38) |

**Sponsor tool: Keenable keyless fetch.** It sends only the fixed official government URL and app name `hisaab-agent`, never household data. Keenable stores fetched URLs and page content under its [data and privacy policy](https://landing.keenable.ai/privacy); the fetched page is untrusted and only the fixed expected sentence and URL may be returned to the model. The local client also stores the public response for offline replay. A kill necessarily writes the flag, safety audit, kill report, and, when needed, sandbox void state after the request. The report separately counts ordinary action files and audit events observed after the request; file modification times count changed files, not every individual write.

## Models

`HISAAB_LLM=rules` uses deterministic planning; the official-rule check may access Keenable unless `HISAAB_OFFICIAL_OFFLINE=1`. `HISAAB_LLM=groq` enables experimental document planning using `openai/gpt-oss-120b`. `HISAAB_LLM=replay` uses saved normalized model proposals and an offline official-rule recording. Groq recordings have not yet been refreshed. Every proposed action is gated; sensitive actions require matching deterministic checks.

The current author-written cases are not a blind holdout. Their replay metrics are pending a recording refresh after the bill and ledger changes. The checked-in Trap Pack results describe an earlier ledger and prompt, not the current configuration.

## Project details

- Track: Life Admin
- AI tools used to build it: OpenAI Codex; Claude Code review (as reported by the project owner)
- Test data: fictional only, using `.example`, `.test`, and `.invalid` domains

