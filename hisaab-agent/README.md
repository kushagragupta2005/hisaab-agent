# Hisaab (हिसाब)

*Paai-paai ka hisaab.* Hisaab is a local-first household-admin agent. It ingests a fictional household inbox, removes unsafe or invisible document content, checks amounts in plain code, then prepares reviewable actions. **It has no payment tool and never moves money.**

## What works now

- Replay mode needs no API key and runs the bundled fictional fixture set.
- HTML is reduced to visible text; hidden elements, comments, metadata, `data-*` attributes, suspicious CSS and base64-looking payloads are recorded as flags, not instructions.
- The gate validates citations word-for-word after Unicode/space normalization, blocks payment actions without a trusted ledger citation, and always holds new payees or bank-detail changes.
- The executor can only write local state, local draft email, local `.ics` reminders, and an approval queue. It has no HTTP or money-transfer capability.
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

The default `make demo` command is explicitly replay mode and makes no model or network call. It reads only `fixtures/household/` and produces local ignored runtime files under `data/`, `outbox/`, `reports/`, `reminders/`, and `traces/`.

## Commands

```sh
hisaab demo --root .                 # fixture replay, no key required
hisaab run --root .                  # process fixtures/household/inbox
hisaab verify-log --root .           # verify append-only audit chain
hisaab replay <run-id> --root .      # inspect a past run; never re-executes it
hisaab kill --root .                 # set the kill flag for a running loop
```

`GROQ_API_KEY` is intended for the **Groq Free plan**. Live provider adapters are deliberately not enabled in this first slice: this avoids a misleading claim that the live demo is operational before the adapter, rate limiter, and cancellation tests exist. Current cost per test run is **$0 on Groq Free, $0 in replay mode**; the included tests and demo use replay mode only.

## Honest limits

- No OCR or scanned/photo bills.
- One fictional household only; do not put real personal data in fixtures.
- The current extractor is deterministic and English-oriented. It is not an LLM replacement.
- The executor creates local drafts and queues only; it cannot send email, fetch a website, or make a payment.
- Kill signalling is implemented for local processing. The promised provider-request cancellation needs the live adapters before it can be truthfully demonstrated.

See [SAFETY.md](SAFETY.md), [THREAT-MODEL.md](THREAT-MODEL.md), and [AGENT.md](AGENT.md) for precise claims and source locations.

