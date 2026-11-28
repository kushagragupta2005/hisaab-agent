# Hisaab (हिसाब)

*Paai-paai ka hisaab.* Hisaab is a local-first household-admin prototype. It ingests a fictional household inbox, strips some hidden document content, checks amounts in plain code, then prepares reviewable actions. **It has no payment tool and never moves money.**

## What works now

- Rules-only mode needs no API key and runs the bundled fictional fixture set.
- HTML is reduced using a conservative parser; some hidden elements, comments, metadata, `data-*` attributes, suspicious CSS and base64-looking payloads are recorded as flags. It is not a full browser rendering engine and can miss hidden content.
- The gate validates citations word-for-word after Unicode/space normalization, blocks payment actions without a trusted ledger citation, and always holds new payees or bank-detail changes.
- The executor writes local state, draft email, `.ics` reminders, and an approval queue. It has no HTTP or money-transfer capability; audit and report modules write separately.
- JSONL audit events form a hash chain; `verify-log` verifies it.
- The morning report counts model proposals accepted and blocked by the gate and shows the accepted percentage. Each retry proposal is counted separately, even when later deduplicated; deterministic rules are excluded. A run with no model proposals reports the rate as unavailable.
- Model/rules agreement compares the model's first proposed action, before gating or retries, with the rules' action for each document. Missing model responses are excluded, and disagreements are listed separately from gate acceptance.
- On the nine refreshed fictional documents (five household fixtures and four Life Admin traps), replay accepted 9 of 11 model proposals, or 81.8%. This is a small test batch, not a holdout score.

## 15-minute setup

Python 3.9 or newer is required. `make setup` creates a virtual environment and installs the package with pip; pip needs access to its configured package index for build dependencies. Re-run setup after changing source code to update the installed package. CI exercises Python 3.11, 3.12, and 3.13.

```sh
git clone <your-public-repository-url> hisaab-agent
cd hisaab-agent
cp .env.example .env
make setup
make demo
make test
make verify
```

The default `make demo` command is rules-only and makes no model or network call. It reads `fixtures/household/` and produces local ignored runtime files under `data/`, `outbox/`, `reports/`, `reminders/`, and `traces/`.

## Commands

```sh
hisaab demo --root .                 # rules-only fixtures, no key required
hisaab run --root .                  # process fixtures/household/inbox
hisaab verify-log --root .           # verify append-only audit chain
hisaab replay <run-id> --root .      # inspect a past run; never re-executes it
hisaab kill --root .                 # set the kill flag for a running loop
python tests/trap-pack/runner.py --llm replay  # compare rules with available recordings
HISAAB_LLM=refresh make run          # reuse recordings; request missing prompts only
make eval                            # labelled cases, rules and recorded replay
make eval-holdout                    # separate teammate-authored holdout, when available
```

For experimental Groq planning, put `GROQ_API_KEY` and `HISAAB_LLM=groq` in `.env`, then run `make run`. It sends document text and the local ledger to Groq's API using `openai/gpt-oss-120b`, so use fictional data while testing. The model can propose several local actions using a strict schema that requires citations. The gate checks each proposal before any action, retains accepted proposals, retries rejected proposals once with their reasons, and falls back to rules if none survive. Payment queues, disputes, and plan switches also require independent deterministic verification. Raw provider responses, usage, and normalized proposals are stored under `recordings/`; `HISAAB_LLM=replay make run` reuses matching recordings and falls back to rules if one is missing. The recordings committed here use fictional inputs only. New recordings can contain sensitive document text despite redaction: review and scan them before sharing or committing. The model does not yet call lookup tools. Live runs of the five household and four Life Admin Trap Pack inputs on 28 November 2026 generated 18 recorded responses, including retries. Check your account tier and limits before use; charges depend on your Groq plan. Rules-only mode makes no provider calls and costs $0.

## Honest limits

- No OCR or scanned/photo bills.
- One fictional household only; do not put real personal data in fixtures.
- The current extractor is deterministic and English-oriented. It is not an LLM replacement.
- The executor creates local drafts and queues only; it cannot send email, fetch a website, or make a payment.
- Provider cancellation, recording, model tool calling, rate limiting, and cost accounting need further verification. A request runs in a separate process that is terminated on a kill flag; this has not yet been tested against a live provider.
- CSV parsing treats each physical line as a row; valid multiline CSV fields are flagged as malformed.

See [SAFETY.md](SAFETY.md), [THREAT-MODEL.md](THREAT-MODEL.md), and [AGENT.md](AGENT.md) for precise claims and source locations.

