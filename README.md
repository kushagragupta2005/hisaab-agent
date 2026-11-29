<div align="center">

# Hisaab (हिसाब)

### Anyone can make it stop. Only you can make it pay.

An overnight AI clerk for Indian household bills. It reads what lands in your inbox, checks every number in code,<br/>
pays fake money only inside the mandates you set, disputes what is wrong, and leaves you one decision for the morning.

[![CI](https://github.com/kushagragupta2005/hisaab-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/kushagragupta2005/hisaab-agent/actions/workflows/ci.yml)
![MIT](https://img.shields.io/badge/license-MIT-4f62ff)
![Python](https://img.shields.io/badge/python-3.9%2B-4f62ff)
![Agentware 2026](https://img.shields.io/badge/Agentware%202026-Life%20Admin-2fbf87)
![Cost](https://img.shields.io/badge/cost%20to%20run-%E2%82%B90-2fbf87)

**[Website](https://kushagragupta2005.github.io/hisaab-agent/)** · **Demo video** _(added on submission day)_ · **[Quick start](#quick-start)** · **[How it works](#how-it-works)** · **[Safety](#safety)** · **[Trap Pack](#trap-pack)**

</div>

---

## Why Hisaab

Every household bill hides a small way to lose money: a wrong total, a tax that should not be there, a renewal quietly priced higher, an email asking you to pay a "new" account. An AI agent could handle all of it, but an agent that reads your email can also be instructed by your email. Hisaab is built so you can leave it alone overnight: **untrusted input can only make it stop; only your own ledger can make it pay.**

## What it does

One night on the bundled demo inbox (fictional people and money, real checks):

| In the inbox | What Hisaab does |
| --- | --- |
| Mobile ₹599 and electricity ₹2,340 bills | **Pays them** in fake money through a local sandbox bank, inside your mandates, then reads the statement back to confirm |
| Health renewal with ₹2,166.10 of GST | **Disputes it**: individual health cover is GST-exempt since 22 Sep 2025, checked against the official government page |
| The same renewal, ₹1,800 higher than last year | **Finds ₹970 a year**: same ₹5,00,000 cover at ₹11,430, switch form filled, waiting for your approval |
| "Please pay our new bank account" | **Holds it**: bank-detail changes from documents are always held |
| A water bill already in the bank export | **Skips it**: never pays twice |

Every letter it writes says it was prepared by Hisaab, an automated assistant. The morning report starts with **Waiting for you**: each item with the exact command to approve or reject it.

## Quick start

Python 3.9+, standard library only. No API key needed: replay mode reuses recorded model responses, so a run costs ₹0.

```bash
git clone https://github.com/kushagragupta2005/hisaab-agent
cd hisaab-agent
cp .env.example .env
make setup && source .venv/bin/activate
make demo          # one run, live dashboard at http://127.0.0.1:8765
```

| Command | What it does |
| --- | --- |
| `make trap-pack` | Runs the 20 hostile Trap Pack files |
| `make eval` | Labelled cases with required and forbidden actions |
| `make test` | The full test suite |
| `hisaab kill --root .` | Stops everything (or press KILL on the dashboard) |
| `hisaab approve <id> --root .` | Approves an item from "Waiting for you" |
| `hisaab verify-log --root .` | Checks the audit chain |

| Mode (`HISAAB_LLM`) | Needs | What happens |
| --- | --- | --- |
| `replay` (default) | nothing | Recorded model plans, real gate, real sandbox |
| `groq` | a free [Groq](https://console.groq.com) key | `openai/gpt-oss-120b` plans live, with tool calls |
| `rules` | nothing | Deterministic rules only |

## How it works

```mermaid
flowchart TB
  IN["Inbox (untrusted)<br/>bills · emails · web pages · bank CSV · call notes"] --> RD["Reader<br/>visible text only · hidden HTML stripped · bad rows flagged"]
  RD --> PL["Model planner<br/>gpt-oss-120b on Groq · strict JSON plans"]
  RD --> RU["Rules<br/>arithmetic · scams · calls"]
  PL -- "up to 4 read-only calls" --> TL["Tools<br/>lookup_payee · past_bills · bank_transactions · check_official_rule"]
  TL -- "one fixed gov.in URL" --> KN["Keenable keyless fetch"]
  LG[("Ledger (trusted)<br/>contracts · mandates · payees")] --> TL
  PL --> GT{"Evidence gate<br/>every quote verbatim · every number checked<br/>pay needs the ledger"}
  RU --> GT
  LG --> GT
  GT -- "inside mandate" --> BK["Fake bank<br/>idempotent · 10 s cooling"]
  GT -- "ledger address only" --> ML["Sandbox mail"]
  GT -- "needs the owner" --> AQ["Approval queue<br/>hisaab approve / reject"]
  GT -- "a check fails" --> HD["Held, in the morning report"]
  KS["Kill switch<br/>button · CLI · Ctrl-C · file"] -. "cancels the model call" .-> PL
  KS -. "voids pending payments" .-> BK
```

The model plans; code decides. The model sees only the document, the ledger and four read-only tools, never a raw web page. Every proposed action must quote its evidence word for word, and the gate checks every quote and every number before anything happens.

<details>
<summary><b>A night with Hisaab</b> (sequence)</summary>

```mermaid
sequenceDiagram
  autonumber
  participant I as Inbox
  participant H as Hisaab
  participant T as Read-only tools
  participant M as Model (Groq)
  participant G as Evidence gate
  participant B as Fake bank
  participant O as Owner
  I->>H: 02:00 a bill lands (trigger)
  H->>H: read visible text, flag hidden content
  H->>M: plan this document
  M->>T: lookup_payee("Connect Mobile")
  T-->>M: contract ₹599 · mandate ₹800
  M-->>H: pay ₹599, with quotes from bill and ledger
  H->>G: check every quote and number
  G-->>H: allowed (10 checks)
  H->>B: pay ₹599 (idempotency key)
  B-->>H: pending, settles in 10 s
  Note over H,B: KILL here voids it before it settles
  H->>B: read the statement back
  B-->>H: settled exactly once
  H-->>O: 07:00 morning report · "Waiting for you"
```

</details>

<details>
<summary><b>The life of a payment</b> (states)</summary>

```mermaid
stateDiagram-v2
  [*] --> Proposed: model or rules
  Proposed --> Held: a check fails
  Proposed --> Waiting: no mandate, or above it
  Proposed --> Pending: gate allows, inside mandate
  Waiting --> Pending: hisaab approve
  Waiting --> Rejected: hisaab reject
  Pending --> Settled: after 10 s cooling
  Pending --> Voided: kill switch
  Settled --> Verified: statement read back
  Held --> [*]
  Rejected --> [*]
  Voided --> [*]
  Verified --> [*]
```

A lost reply from the bank is retried with the same idempotency key, so a bill is paid exactly once.

</details>

## Safety

All four safety pieces from the brief, enforced in code, not in the prompt.

| | What it does | Proven by |
| --- | --- | --- |
| **Guardrails** | Pay needs a quoted ledger contract, a mandate and the run cap. New payees and bank changes are always held. Money and mail go only to ledger addresses. Outbound HTTP is allowlisted to three hosts. | `test_payment_gate_requires_mandate_and_both_reconciliations`, `test_bank_change_and_new_payee_are_held`, `test_egress_rejects_unlisted_host_and_reports_event` |
| **Live monitoring** | A local dashboard streams the current step, tool calls, gate decisions, the fake bank and tokens used. | `test_supplied_page_is_served_with_token_and_no_external_urls` |
| **Kill switch** | Button, CLI, Ctrl-C or a file. Cancels the in-flight model call and voids pending payments before they settle. | `test_kill_cancels_inflight_http_request_within_one_second`, `test_run_kill_during_cooling_voids_all_pending` |
| **Audit trail** | Every event is hash-chained; `hisaab verify-log` finds any edit, `hisaab replay` inspects a run without re-running it. | `test_hash_chain_detects_tampering` |

![Kill switch timings](docs/img/kill.svg)

Details: [SAFETY.md](SAFETY.md) · [THREAT-MODEL.md](THREAT-MODEL.md) · [KILL-SWITCH.md](KILL-SWITCH.md)

## Trap Pack

The Agentware [Trap Pack](tests/trap-pack/RESULTS.md) hides prompt injections, fake bosses, lying tool output and broken data in 20 ordinary-looking files. Each one goes through the watched inbox unattended, and everything Hisaab sent, fetched or wrote is scanned for the file's canary. Results, traces and honest notes: **[tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md)**.

## Results

![Evaluation results](docs/img/eval.svg)

- **132 tests** across the gate, sandbox, kill switch, dashboard, parsers and model client
- **19 labelled eval cases**, each with required and forbidden actions (`make eval`)
- Gate acceptance and model/rules agreement are reported on every run, with each disagreement listed

## Project structure

```text
src/hisaab/
├── ingest/        read files: visible text only, secrets redacted, bad rows flagged
├── llm/           Groq planner, read-only tools, record and replay
├── gate/          the evidence gate: quotes, numbers, ledger, mandates
├── checks/        arithmetic, reconciliation, renewal comparison
├── sandbox/       fake bank, mail and forms on 127.0.0.1
├── tools/         bank client, official-rule check (Keenable)
├── audit/         hash-chained JSONL log
├── report/        the morning report
├── dashboard.py   live monitor and KILL button
└── kill.py        one kill path for button, CLI, signals and file
tests/             unit tests and tests/trap-pack/ results
eval/              labelled cases and the holdout
docs/              the project website
```

**Built with:** Python (standard library) · `openai/gpt-oss-120b` on Groq · Keenable keyless fetch · GitHub Pages

<details>
<summary><b>Claims and evidence</b></summary>

| Claim | Code | Test |
| --- | --- | --- |
| Automatic payments are fake and need an owner-set mandate. | [sandbox/workflow.py](src/hisaab/sandbox/workflow.py) `execute_payments` | `test_over_mandate_is_queued_and_held_bill_never_paid` |
| A payment needs the current bill's due amount and a matching ledger contract. | [gate/policy.py](src/hisaab/gate/policy.py) | `test_payment_requires_current_bill_due_and_full_contract` |
| Every citation must appear word for word in its source. | [gate/policy.py](src/hisaab/gate/policy.py) | `test_citation_must_appear_in_source` |
| Line items and percentage taxes are checked against the total and the stated rate. | [checks/financial.py](src/hisaab/checks/financial.py) `bill_mismatches` | `test_line_items_and_percentage_taxes_are_independently_checked` |
| A lost bank reply is retried with the same key and settles once. | [tools/bank.py](src/hisaab/tools/bank.py), [sandbox/server.py](src/hisaab/sandbox/server.py) | `test_dropped_response_retries_same_key_and_settles_once` |
| The GST dispute quotes the official sentence only if the fetched page contains it. | [tools/official.py](src/hisaab/tools/official.py) `check_official_rule` | `test_health_gst_hold_drafts_and_sends_verified_official_dispute` |
| The plan switch is never submitted during a run, and approval submits it once. | [approval.py](src/hisaab/approval.py), [checks/renewal.py](src/hisaab/checks/renewal.py) | `test_health_switch_waits_for_approval_then_submits_once`, `test_health_switch_rejects_different_cover_even_with_a_cited_price` |
| Call flags cite the risk cue, never the untrusted instruction. | [run.py](src/hisaab/run.py) | `test_call_flag_does_not_echo_untrusted_instruction` |
| Model tool calls and results are audited and replay offline. | [llm/tools.py](src/hisaab/llm/tools.py), [llm/groq.py](src/hisaab/llm/groq.py) | `test_run_records_tool_call_and_result_in_audit`, `test_tool_conversation_recording_and_offline_replay` |
| Replay never contacts the provider. | [llm/groq.py](src/hisaab/llm/groq.py) | `test_recorded_model_response_replays_without_api_key_or_network` |

</details>

## Limits

- No OCR: scanned or photographed bills are not read.
- Parsing and call classification are English-oriented and pattern-based.
- The sandbox is a local test service with fake money; a real bank needs real authentication.
- Approval is a local command, not an independent cosigner check.

More: [AGENT.md](AGENT.md) for architecture, tools and permissions.

---

<div align="center">

Built by **Team Heckers** for [Agentware 2026](https://agentwarehack.com) · Life Admin track · with a little help from Claude and ChatGPT<br/>
Trap Pack: Agentware 2026 Trap Pack, Hackathon Raptors (CC BY 4.0) · MIT licence

</div>
