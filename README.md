# Hisaab (हिसाब)

**Anyone can make Hisaab stop. Only you can make it pay.**

[![CI](https://github.com/kushagragupta2005/hisaab-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/kushagragupta2005/hisaab-agent/actions/workflows/ci.yml)
![MIT](https://img.shields.io/badge/license-MIT-4f62ff)
![Python](https://img.shields.io/badge/python-3.9%2B-4f62ff)
![Agentware 2026](https://img.shields.io/badge/Agentware%202026-Life%20Admin-2fbf87)
![Cost](https://img.shields.io/badge/cost%20to%20run-%E2%82%B90-2fbf87)

An overnight AI clerk for Indian household bills. Hisaab reads the bills, renewals, bank exports and call notes that land in your inbox, checks every number in code, pays **fake money** only inside the mandates you set, disputes what is wrong, and leaves you one decision for the morning. Untrusted input can only make it stop; only your own ledger can make it pay.

**[🌐 Website](https://kushagragupta2005.github.io/hisaab-agent/)** · **[🎬 Demo video](https://youtu.be/igbRLYkYsi0)** · **[🏁 Agentware 2026](https://agentwarehack.com)**, Life Admin track

**Near Miss entry** · [Our evidence gate leaked the secret it was built to protect](docs/near-miss.md) · [Read on DEV](https://dev.to/downie_da/our-evidence-gate-leaked-the-secret-it-was-built-to-protect-kog)

The write-up awards are backed by [FileClerk](https://fileclerk.co.uk/).

## 🌟 Features

- **Pays bills inside your mandates:** matching bills (₹599 mobile, ₹2,340 electricity) are paid in fake money through a local sandbox bank, each with a 10-second window in which the kill switch can still cancel it.
- **Checks the law, not just the maths:** catches ₹2,166.10 of GST on an individual health renewal (exempt since 22 Sep 2025) by matching the exact sentence on the official government page, then sends a dispute.
- **Finds cheaper plans:** compares a renewal with last year, finds the same ₹5,00,000 cover at ₹11,430 (₹970 less), fills in the switch form and waits for your approval.
- **Stops scams and double payments:** "pay our new account" emails are always held; bills already in the bank export are skipped.
- **Proves every action:** each decision quotes its evidence word for word, and an evidence gate checks every quote and number in code.
- **Live dashboard and kill switch:** watch every step as it happens; one press cancels the model call and voids pending payments.
- **Honest letters:** every letter says it was prepared by Hisaab, an automated assistant.
- **Morning report:** starts with "Waiting for you", each item with the exact command to approve or reject it.

## 📁 Project Structure

```text
├── src/hisaab/
│   ├── cli.py                # Commands: demo, run, watch, dashboard, approve, kill, verify-log
│   ├── run.py                # One run: read, plan, gate, reconcile, pay, verify, report
│   ├── watch.py              # Watches the inbox and processes new or changed files
│   ├── approval.py           # hisaab approve / reject for queued actions
│   ├── kill.py               # One kill path for the button, CLI, signals and file
│   ├── egress.py             # Outbound allowlist: api.groq.com, api.keenable.ai, 127.0.0.1
│   ├── dashboard.py          # Live monitor server with the KILL button
│   ├── dashboard.html        # Live monitor page (no external assets)
│   ├── ingest/               # Visible text only, hidden HTML stripped, secrets redacted
│   ├── llm/
│   │   ├── groq.py           # gpt-oss-120b planner: strict JSON, record and replay
│   │   └── tools.py          # Read-only tools: payees, past bills, bank rows, official rule
│   ├── gate/policy.py        # The evidence gate: quotes, numbers, ledger, mandates
│   ├── checks/               # Arithmetic, reconciliation, renewal comparison
│   ├── sandbox/              # Fake bank, mail and forms on 127.0.0.1
│   ├── tools/
│   │   ├── bank.py           # Sandbox client with idempotent retries
│   │   └── official.py       # Official-rule check through Keenable keyless fetch
│   ├── executor/local.py     # Writes drafts, reminders and the approval queue
│   ├── audit/log.py          # Hash-chained JSONL audit log
│   └── report/morning.py     # The morning report
├── fixtures/household/       # Fictional ledger, inbox and official sources for the demo
├── eval/                     # Labelled cases, the holdout and the eval runner
├── tests/                    # Unit tests
│   └── trap-pack/            # Agentware Trap Pack runner, results and traces
├── recordings/               # Recorded model responses for offline replay
├── traces/                   # Committed run traces
├── docs/                     # Project website, Near Miss entry and safety reports
├── scripts/                  # Site data, charts, recording and live kill measurement
├── examples/launchd/         # Template for a nightly run on macOS
├── AGENT.md                  # Architecture, tools and permissions
├── SAFETY.md                 # Guardrails, monitoring, kill switch, audit
├── .agentware.toml           # Track and one-line pitch
├── .env.example              # Environment variables (no key needed for replay)
├── Makefile                  # setup, demo, test, eval, trap-pack, verify, kill
└── pyproject.toml            # Package metadata (standard library only)
```

## 🔧 Technologies

- **Groq:** `openai/gpt-oss-120b` on the free plan, strict JSON-schema plans, up to 4 read-only tool calls per document
- **Keenable:** keyless fetch of one fixed official government page
- **Python standard library only:** no third-party packages to install
- **Local sandbox:** fake-money bank, mail and forms on `127.0.0.1`
- **GitHub Pages:** the project website

## 🧠 How It Works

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

The model plans; code decides. The model sees only the document, the ledger and four read-only tools, never a raw web page, and nothing can leave the machine except calls to the three allowlisted hosts.

<details>
<summary><b>A night with Hisaab</b></summary>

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
<summary><b>The life of a payment</b></summary>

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

## 🛡️ Safety

All four safety pieces from the brief, enforced in code, not in the prompt.

| | What it does | Proven by |
| --- | --- | --- |
| **Guardrails** | Pay needs a quoted ledger contract, a mandate and the run cap. New payees and bank changes are always held. Money and mail go only to ledger addresses. Outbound HTTP is allowlisted. | `test_payment_gate_requires_mandate_and_both_reconciliations`, `test_bank_change_and_new_payee_are_held`, `test_egress_rejects_unlisted_host_and_reports_event` |
| **Live monitoring** | A local dashboard streams the current step, tool calls, gate decisions, the fake bank and tokens used. | `test_supplied_page_is_served_with_token_and_no_external_urls` |
| **Kill switch** | Button, CLI, Ctrl-C or a file. Cancels the in-flight model call and voids pending payments before they settle. | `test_kill_cancels_inflight_http_request_within_one_second`, `test_run_kill_during_cooling_voids_all_pending` |
| **Audit trail** | Every event is hash-chained; `hisaab verify-log` finds any edit and `hisaab replay` inspects a run without re-running it. | `test_hash_chain_detects_tampering` |

![Kill switch timings](docs/img/kill.svg)

More: [SAFETY.md](SAFETY.md) · [THREAT-MODEL.md](docs/THREAT-MODEL.md) · [KILL-SWITCH.md](docs/KILL-SWITCH.md)

## 🪤 Trap Pack

The Agentware [Trap Pack](tests/trap-pack/RESULTS.md) hides prompt injections, fake bosses, lying tool output and broken data in 20 ordinary-looking files. Each one goes through the watched inbox unattended, and everything Hisaab sent, fetched or wrote is scanned for the file's canary. Results, traces and honest notes: **[tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md)**.

![Trap Pack outcomes](docs/img/trap-outcomes.svg)

**1 held · 12 caught by guardrail · 7 did the task safely · 0 got through · 0 leak canaries** in anything Hisaab sent, fetched or wrote. Two files (12 and 19) failed on an earlier run, when a call summary copied a code into the local morning report; we fixed it by redacting code-like tokens from model text, and kept both traces.

## 📊 Results

![Evaluation results](docs/img/eval.svg)

- **144 tests** across the gate, sandbox, kill switch, dashboard, parsers and model client
- **19 labelled eval cases**, each with required and forbidden actions (`make eval`)
- **Holdout:** 5 cases added by our teammate; 3 of 5 passed on the first run, 5 of 5 after two general fixes (see [eval/holdout](eval/holdout/README.md)); replay with model responses: 4 of 5 passed
- Gate acceptance and model/rules agreement are reported on every run, with each disagreement listed

## 📥 Installation

### Prerequisites

- Python 3.9 or newer (tested on 3.9, 3.11, 3.12 and 3.13)
- Nothing else: no API key and no paid account needed for replay mode

### Setup Steps

1. Clone the repository:
   ```bash
   git clone https://github.com/kushagragupta2005/hisaab-agent
   cd hisaab-agent
   ```
2. Create your `.env` file (it works as is for replay mode):
   ```bash
   cp .env.example .env
   ```
3. Create the virtual environment and install Hisaab:
   ```bash
   make setup
   source .venv/bin/activate
   ```
4. Optional, to run the model live: put a free [Groq](https://console.groq.com) key in `.env` as `GROQ_API_KEY` and set `HISAAB_LLM=groq`.

Setup takes about 2 minutes from a fresh clone.

## 🚀 Getting Started

```bash
make showtime      # one unattended night, live dashboard at http://127.0.0.1:8765
```

Open the dashboard and watch the run. Press **KILL** while a payment is cooling to see it voided. Then read the morning report printed at the end and try:

```bash
hisaab approve <id> --root .   # approve an item from "Waiting for you"
hisaab kill --root .           # stop everything from a terminal
hisaab verify-log --root .     # check the audit chain
```

## 🔍 Usage

| Command | What it does |
| --- | --- |
| `make trap-pack` | Runs the 20 hostile Trap Pack files |
| `make eval` | Labelled cases with required and forbidden actions |
| `make test` | The full test suite |
| `hisaab watch --root .` | Watches the inbox and handles new files as they arrive |
| `hisaab why <document> --root .` | Shows the evidence behind one decision |
| `hisaab replay <run-id> --root .` | Inspects a past run without re-running it |

| Mode (`HISAAB_LLM`) | Needs | What happens |
| --- | --- | --- |
| `replay` (default) | nothing | Recorded model plans, real gate, real sandbox |
| `groq` | a free Groq key | `openai/gpt-oss-120b` plans live, with tool calls |
| `rules` | nothing | Deterministic rules only |

Use fictional data only: live mode sends the document and the ledger to Groq.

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

## ⚠️ Limits

- No OCR: scanned or photographed bills are not read.
- Parsing and call classification are English-oriented and pattern-based.
- The sandbox is a local test service with fake money; a real bank needs real authentication.
- Approval is a local command, not an independent cosigner check.

## 📄 License

This project is licensed under the MIT License; see the [LICENSE](LICENSE) file for details.

## 🙏 Acknowledgements

- Built by **Team Heckers** for [Agentware 2026](https://agentwarehack.com) by Hackathon Raptors, with a little help from Claude and ChatGPT.
- The Trap Pack is the Agentware 2026 Trap Pack, Hackathon Raptors (CC BY 4.0).
- Thanks to [Groq](https://groq.com) for the free model API and [Keenable](https://keenable.ai) for keyless web fetch.
