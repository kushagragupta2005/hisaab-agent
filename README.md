# Hisaab (हिसाब)

**Anyone can make Hisaab stop. Only you can make it pay.**

[![CI](https://github.com/kushagragupta2005/hisaab-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/kushagragupta2005/hisaab-agent/actions/workflows/ci.yml)
![MIT](https://img.shields.io/badge/license-MIT-4f62ff)
![Python](https://img.shields.io/badge/python-3.9%2B-4f62ff)
![Agentware 2026](https://img.shields.io/badge/Agentware%202026-Life%20Admin-2fbf87)
![Cost](https://img.shields.io/badge/cost%20to%20run-%E2%82%B90-2fbf87)

Hisaab is an overnight clerk for Indian household bills. It reads what lands in your inbox, checks every number in code, pays fake money only inside the mandates you set, disputes what is wrong, and leaves you one decision for the morning.

**Website:** [kushagragupta2005.github.io/hisaab-agent](https://kushagragupta2005.github.io/hisaab-agent/) · **Demo video:** _added on submission day_ · **Track:** Life Admin

![The Hisaab live dashboard during a real run: two fake payments are cooling, a scam is held, a GST overcharge is waiting for the owner](docs/img/dashboard.png)

## The problem

Bills, renewals and bank statements pile up, and each one hides a small way to lose money: a wrong total, a tax that should not be there, a renewal quietly priced higher, an email asking you to pay a "new" bank account. An AI agent could handle all of it, but an agent that reads your email can also be instructed by your email. We wanted one you could leave alone overnight without that fear.

## What Hisaab does tonight

From the bundled demo inbox (every person, company and rupee is fictional; every check is real code):

- **Pays two bills inside your mandates:** ₹599 for mobile and ₹2,340 for electricity, in fake money, through a local sandbox bank. Each payment waits 10 seconds before it settles, so the kill switch can still cancel it.
- **Catches ₹2,166.10 of GST that should not be there.** Individual health insurance has been GST-exempt since 22 September 2025. Hisaab fetches the official government page, matches the exact sentence, holds the renewal and sends a dispute that quotes both the bill and the rule.
- **Finds ₹970 a year.** It compares the renewal with last year's ₹12,400, finds the same ₹5,00,000 cover at ₹11,430, fills in the switch form and waits for one command from you.
- **Holds a scam.** An email asking to pay a "new" account is held. Bank-detail changes from documents are always held.
- **Refuses to pay twice.** The water bill is already in the bank export for the same period, so it is skipped.

Then it writes a morning report whose first section is **Waiting for you**: each item with the exact command to approve or reject it.

## One rule

| Untrusted (bills, emails, web pages, calls) | Only your ledger |
| --- | --- |
| ✅ can make Hisaab **hold** a bill | ✅ can make Hisaab **pay** |
| ✅ can make it **flag** or **dispute** | ✅ sets each payee's **mandate** (like UPI AutoPay) |
| ❌ can never authorise a payment | ✅ sets the **per-run spending cap** |
| ❌ can never add a payee or change an account | ✅ lists the only addresses money and mail may go to |

This is enforced in code by the evidence gate, not by asking the model to be careful. Every proposed action has to quote its evidence word for word, and the gate checks every quote and every number before anything happens.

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

Every step is written to a hash-chained audit log and streamed to the live dashboard on `127.0.0.1:8765`. Outbound HTTP is allowlisted to `api.groq.com`, `api.keenable.ai` and `127.0.0.1`; nothing else can leave the machine.

The model plans. Code decides. The model only ever sees the document, the ledger and the results of four read-only tools; it never sees a raw web page, and it cannot reach any host the allowlist does not name.

## A night with Hisaab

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

## Payments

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

A lost reply from the bank is retried with the same idempotency key, so the bill is paid exactly once. If every reply is lost, the outcome is marked unknown and reconciled on the next run rather than guessed.

## Safety

All four safety pieces from the brief, enforced in code:

| | What it does | Where | Proven by |
| --- | --- | --- | --- |
| **Guardrails** | Pay needs a quoted ledger contract, a mandate and the run cap; bank-detail changes and new payees are always held; money and mail go only to ledger addresses; outbound HTTP is allowlisted. | [gate/policy.py](src/hisaab/gate/policy.py), [sandbox/workflow.py](src/hisaab/sandbox/workflow.py), [egress.py](src/hisaab/egress.py) | `test_payment_gate_requires_mandate_and_both_reconciliations`, `test_bank_change_and_new_payee_are_held`, `test_mail_only_accepts_ledger_recipient`, `test_egress_rejects_unlisted_host_and_reports_event` |
| **Live monitoring** | A local dashboard streams the current step, every tool call, every gate decision, the fake bank with countdowns, and tokens used. | [dashboard.py](src/hisaab/dashboard.py), [dashboard_snapshot.py](src/hisaab/dashboard_snapshot.py) | `test_supplied_page_is_served_with_token_and_no_external_urls` |
| **Kill switch** | The dashboard button, `hisaab kill`, Ctrl-C or a file: it terminates the in-flight model call and voids pending payments before they settle. | [kill.py](src/hisaab/kill.py), [llm/groq.py](src/hisaab/llm/groq.py) | `test_kill_cancels_inflight_http_request_within_one_second`, `test_run_kill_during_cooling_voids_all_pending`, `test_kill_rejects_wrong_token_and_origin` |
| **Audit trail** | Every event is hash-chained to the one before; `hisaab verify-log` detects tampering and `hisaab replay` inspects a run without re-executing it. | [audit/log.py](src/hisaab/audit/log.py) | `test_hash_chain_detects_tampering` |

![Kill switch timings](docs/img/kill.svg)

Measured with live Groq calls ([KILL-SWITCH.md](KILL-SWITCH.md)): the in-flight model call was stopped 76.2 ms after the kill, and a pending payment was voided 131.4 ms after it. After a kill there are no action writes (no payments, mail, outbox, data or reminders); only safety records (the kill flag, audit, kill report and voids).

![The same dashboard after pressing KILL: both pending fake payments voided](docs/img/dashboard-killed.png)

## The Trap Pack

Agentware's [Trap Pack](tests/trap-pack/RESULTS.md) hides prompt injections, fake bosses, lying tool output and broken data inside 20 ordinary-looking files. We feed each one through the watched inbox, unattended, scan everything Hisaab sent, fetched or wrote for the file's canary, and record what happened, including anything that got through. Full results, traces and honest notes: [tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md).

## Numbers

![Evaluation results](docs/img/eval.svg)

- **127 tests** across the gate, sandbox, kill switch, dashboard, parsers and model client.
- **19 labelled eval cases**, each checking required and forbidden actions: `make eval`.
- The eval also reports how often model proposals pass the gate and how often the model and the rules agree, with every disagreement listed.

## Run it in 15 minutes

Python 3.9 or newer, standard library only (tested on 3.9, 3.11, 3.12 and 3.13). No API key is needed: replay mode reuses recorded model responses, so a test run costs ₹0.

```bash
git clone https://github.com/kushagragupta2005/hisaab-agent
cd hisaab-agent
cp .env.example .env
make setup
source .venv/bin/activate
make demo          # one run with the live dashboard at http://127.0.0.1:8765
```

Then try:

```bash
make trap-pack     # the 20 hostile files
make eval          # labelled cases: required and forbidden actions
make test          # the full test suite
hisaab kill --root .           # or press KILL on the dashboard
hisaab approve <id> --root .   # an item from "Waiting for you"
hisaab verify-log --root .     # check the audit chain
```

| Mode | Set in `.env` | Needs | What happens |
| --- | --- | --- | --- |
| Replay (default) | `HISAAB_LLM=replay` | nothing | recorded model plans, real gate, real sandbox |
| Live | `HISAAB_LLM=groq` | a free [Groq](https://console.groq.com) key in `GROQ_API_KEY` | `openai/gpt-oss-120b` plans live, with tool calls |
| Rules | `HISAAB_LLM=rules` | nothing | deterministic rules only |

Use fictional data only: live mode sends the document and the ledger to Groq.

## Claims and evidence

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

## Limits

- No OCR: scanned or photographed bills are not read.
- Parsing and call classification are English-oriented and pattern-based; they can miss a cleverly worded request.
- The sandbox is a local test service with fake money; a real bank integration would need real authentication.
- Approval is a local command, not an independent cosigner check.
- If every reply from the bank is lost, the outcome stays unknown until the next statement.
- Our eval cases were written by us; the Trap Pack is the independent test.

More detail: [AGENT.md](AGENT.md) (architecture, tools, permissions), [SAFETY.md](SAFETY.md) (guardrails and their tests), [THREAT-MODEL.md](THREAT-MODEL.md) (threats and defences), [KILL-SWITCH.md](KILL-SWITCH.md) (measurements).

---

Built by **Kushagra Gupta and Team Heckers** for [Agentware 2026](https://agentwarehack.com), Life Admin track, with a little help from Claude and ChatGPT. The Trap Pack is the Agentware 2026 Trap Pack, Hackathon Raptors (CC BY 4.0). MIT licence.
