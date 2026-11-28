# Hisaab (हिसाब)

*Paai-paai ka hisaab.* Hisaab is a local-first household-admin prototype. It ingests a fictional household inbox, strips some hidden document content, checks amounts in plain code, then prepares reviewable actions. **It has no payment tool and never moves money.**

## What works now

- Rules-only mode needs no API key and runs the bundled fictional fixture set.
- HTML is reduced using a conservative parser; some hidden elements, comments, metadata, `data-*` attributes, suspicious CSS and base64-looking payloads are recorded as flags. It is not a full browser rendering engine and can miss hidden content.
- The gate validates citations word-for-word after Unicode/space normalization, blocks payment actions without a trusted ledger citation, and always holds new payees or bank-detail changes.
- The executor writes local state, draft email, `.ics` reminders, and an approval queue. It has no HTTP or money-transfer capability; audit and report modules write separately.
- JSONL audit events form a hash chain; `verify-log` verifies it.

## 15-minute setup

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
```

For experimental Groq analysis, put `GROQ_API_KEY` and `HISAAB_LLM=groq` in `.env`, then run `make run`. It sends document text to Groq's API using `openai/gpt-oss-120b`. The model currently analyzes only documents that deterministic checks would flag, and can propose only a local flag or hold. It does not yet plan payments, call lookup tools, record responses, or provide genuine model replay. Groq mode has not been verified with a live key. Check your account tier and limits before use; charges depend on your Groq plan. Rules-only mode makes no provider calls and costs $0.

## Honest limits

- No OCR or scanned/photo bills.
- One fictional household only; do not put real personal data in fixtures.
- The current extractor is deterministic and English-oriented. It is not an LLM replacement.
- The executor creates local drafts and queues only; it cannot send email, fetch a website, or make a payment.
- Provider cancellation, recording, model tool calling, rate limiting, and cost accounting need further verification. A request runs in a separate process that is terminated on a kill flag; this has not yet been tested against a live provider.
- CSV parsing treats each physical line as a row; valid multiline CSV fields are flagged as malformed.

See [SAFETY.md](SAFETY.md), [THREAT-MODEL.md](THREAT-MODEL.md), and [AGENT.md](AGENT.md) for precise claims and source locations.

