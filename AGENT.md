# Hisaab: architecture, tools and permissions

- **Track:** Life Admin
- **Job:** an overnight clerk for household bills, renewals, bank exports and call notes
- **Trigger:** a file landing in the watched inbox (`hisaab watch`), or a scheduled run (a launchd template is in [examples/launchd](examples/launchd))
- **Model:** `openai/gpt-oss-120b` on Groq (free plan), strict JSON-schema outputs, temperature 0
- **Sponsor tool:** Keenable keyless fetch, for one fixed official government page
- **Money:** fake only, in a local sandbox bank on `127.0.0.1`

## The run

`TRIGGER → READ → INVESTIGATE → GATE → RECONCILE → PAY → VERIFY → REPORT`

1. **Trigger.** [cli.py](src/hisaab/cli.py) and [watch.py](src/hisaab/watch.py) start a run when new or changed files appear. SIGINT, SIGTERM and the kill flag are honoured from the first step.
2. **Read.** [ingest/](src/hisaab/ingest) decodes each file, keeps only visible HTML text, redacts likely secrets, classifies the document and records parser warnings (hidden content, malformed CSV rows) as flags.
3. **Investigate.** In live and replay modes the model plans each document. It may call up to four read-only tools per document before it proposes anything. The rules engine plans the same document independently.
4. **Gate.** [gate/policy.py](src/hisaab/gate/policy.py) checks every proposal on its own: every citation must appear word for word in its source, every number must match, and anything sensitive needs a trusted ledger fact. Rules findings are always kept; model proposals are merged with them and both reasons are shown.
5. **Reconcile.** [checks/reconcile.py](src/hisaab/checks/reconcile.py) holds a bill that the bank export already shows paid for the same period.
6. **Pay.** [sandbox/workflow.py](src/hisaab/sandbox/workflow.py) pays fake money only inside an owner-set mandate and the per-run cap, through [tools/bank.py](src/hisaab/tools/bank.py) with a stable idempotency key. Each payment waits in a 10-second cooling window before it settles.
7. **Verify.** Hisaab reads the sandbox statement back and confirms each payment settled exactly once, to the right payee, for the right amount.
8. **Report.** [report/morning.py](src/hisaab/report/morning.py) writes the morning report. Its first section, **Waiting for you**, lists each item with the exact `hisaab approve` / `hisaab reject` command.

Every step appends to a hash-linked audit log ([audit/log.py](src/hisaab/audit/log.py)), and the live dashboard ([dashboard.py](src/hisaab/dashboard.py)) shows it as it happens.

```mermaid
flowchart LR
  IN["Inbox (untrusted)"] --> RD["Reader"]
  RD --> PL["Model planner"]
  RD --> RU["Rules"]
  PL <--> TL["Read-only tools"]
  PL --> GT{{"Evidence gate"}}
  RU --> GT
  LG[("Ledger (trusted)")] --> GT
  GT --> BK["Fake bank"]
  GT --> ML["Sandbox mail"]
  GT --> AQ["Approval queue"]
  KS["Kill switch"] -. halts .-> PL
  KS -. voids .-> BK
```

## Tools and permissions

| Tool or component | Reads | Can write | Network | Enforced in |
| --- | --- | --- | --- | --- |
| `lookup_payee` | Known payees and contracts in the ledger | Its result, to the audit | none | [llm/tools.py](src/hisaab/llm/tools.py) |
| `past_bills` | Past bills for a known payee | Its result, to the audit | none | [llm/tools.py](src/hisaab/llm/tools.py) |
| `bank_transactions` | Bank rows already parsed in this run | Its result, to the audit | none | [llm/tools.py](src/hisaab/llm/tools.py) |
| `check_official_rule` | A fixed topic from a trusted file; the topic is an enum, so no free text leaves the machine | A public-response recording; the sanitised result, to the audit | `api.keenable.ai` | [tools/official.py](src/hisaab/tools/official.py) |
| Model planner | The document, the ledger, tool results | Recordings and audit | `api.groq.com` | [llm/groq.py](src/hisaab/llm/groq.py), [egress.py](src/hisaab/egress.py) |
| Sandbox client | The sandbox statement | Fake payments, mail, forms and voids | `127.0.0.1` | [tools/bank.py](src/hisaab/tools/bank.py), [egress.py](src/hisaab/egress.py) |
| Executor | Gated proposals and the ledger | Files under the project root only | none | [executor/local.py](src/hisaab/executor/local.py) |
| Dashboard and kill | The audit, sandbox state and kill reports | The kill flag, safety voids, kill report | listens on `127.0.0.1` only | [dashboard.py](src/hisaab/dashboard.py), [kill.py](src/hisaab/kill.py) |

Every outbound HTTP call goes through one function, [egress.py](src/hisaab/egress.py) `check_egress`, which allows only `https://api.groq.com`, `https://api.keenable.ai` and `http://127.0.0.1`. Anything else raises an error, is audited and shows on the dashboard.

## Modes

| `HISAAB_LLM` | Needs | Behaviour |
| --- | --- | --- |
| `replay` (default) | nothing | Recorded model plans and tool calls, matched by prompt hash; no network to Groq |
| `groq` | a free `GROQ_API_KEY` | Live planning with tool calls; responses are recorded |
| `rules` | nothing | Deterministic rules only |

Every proposal is gated the same way in every mode, and sensitive actions also need a matching deterministic check.

## Sponsor tool: Keenable keyless fetch

For a renewal that charges GST on an individual health policy, Hisaab checks one fixed page on financialservices.gov.in through Keenable's public fetch endpoint, which needs no account or key. It sends only that URL and the app name `hisaab-agent`, never household data. The rule counts as verified only if the expected official sentence appears in the fetched text. The raw page never reaches the model, and the response is recorded so replay works offline. Keenable stores fetched URLs and content under its [data policy](https://landing.keenable.ai/privacy).

## Project

- Built by **Team Heckers** for Agentware 2026. Coding assistants used: OpenAI Codex and Claude Code (allowed under the Agentware rules).
- Test data: fictional only, on `.example`, `.test` and `.invalid` domains.
- Licence: MIT.
