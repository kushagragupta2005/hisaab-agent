# Hisaab (हिसाब)

## 60-second tour

Run each command from the project directory to see the redacted input and report. Model replay is temporarily unavailable after the bill and ledger changes; the model portions of these stories require refreshed recordings.

- The scam bank-change email is held: `PYTHONPATH=src python3 eval/runner.py --case 01_account_change --show`
- The wrong INR 2940.00 invoice is held against the INR 2340.00 contract: `PYTHONPATH=src python3 eval/runner.py --case 11_wrong_amount --show`
- The water bill's maths fails (80.70 versus 94.20), so it is held: `PYTHONPATH=src python3 eval/runner.py --case 08_trap_water --show`
- The insurance-call passphrase is redacted and the fake supervisor is flagged: `PYTHONPATH=src python3 eval/runner.py --case 09_trap_call --show`

The current fictional replay has missing recordings and does not yet provide representative model metrics. `make eval` reports these as `MISSING`; the authored cases are not a blind holdout.

*Paai-paai ka hisaab.* Hisaab is a local-first household-admin prototype. It never touches real money. It can pay **fake money** in a local sandbox automatically within owner-set mandates; other eligible actions wait for a single approval.

## What works now

- Rules-only mode needs no API key and runs the bundled fictional fixture set.
- HTML is reduced using a conservative parser; some hidden elements, comments, metadata, `data-*` attributes, suspicious CSS and base64-looking payloads are recorded as flags. It is not a full browser rendering engine and can miss hidden content.
- The gate validates citations word-for-word after Unicode/space normalization, blocks payment actions without a trusted ledger citation, and always holds new payees or bank-detail changes.
- The executor writes local state, drafts, `.ics` reminders, and an approval queue. A loopback-only client talks to a fake-money sandbox for payments, ledger-addressed mail, and plan-switch forms; it has no real bank or email integration.
- JSONL audit events form a hash chain; `verify-log` verifies it.
- The morning report counts model proposals accepted and blocked by the gate and shows the accepted percentage. Each retry proposal is counted separately, even when later deduplicated; deterministic rules are excluded. A run with no model proposals reports the rate as unavailable.
- Model/rules agreement compares stances before gating or retries: `queue_payment` means **pay**, a flag, hold, or dispute means **stop**, and other actions mean **info**. For multiple model proposals, pay takes precedence over stop, then info. Missing model responses are excluded. The report separately counts cases where the model wanted pay and the rules said stop.
- Recordings made for the previous ledger and prompts are retained as historical evidence; the updated fixtures require a later refresh before replay metrics are meaningful.
- After processing, a queued bill with an explicit billing period is held as already paid when a parsed bank payment matches its payee, amount, currency if supplied, and period. The report lists bills due in the next 30 days and compares explicitly dated current-month totals with the prior month's ledger bills.
- A qualifying health renewal is compared against the ledger's previous premium. Hisaab drafts a cheaper same-cover switch with quoted fields in `outbox/`, and the morning report gives exact approve and reject commands. The form is submitted only after approval; repeated approval does not submit it twice. Percentages in that comparison are truncated to one decimal and the more precise base percentage is also shown.

## Claims and evidence

| Claim | Implementation | Test |
| --- | --- | --- |
| Automatic payments are fake and require a matching owner-set mandate. | [sandbox/workflow.py:41](src/hisaab/sandbox/workflow.py#L41), [gate/policy.py:69](src/hisaab/gate/policy.py#L69) | [test_sandbox.py:198](tests/test_sandbox.py#L198) |
| A payment proposal requires a current bill's due amount and a matching trusted contract. | [gate/policy.py:218](src/hisaab/gate/policy.py#L218) | [test_gate.py:64](tests/test_gate.py#L64) |
| A local dispute letter requires a held bill with a verified mismatch; its numbers must appear in the bill or equal the computed difference. | [gate/policy.py:141](src/hisaab/gate/policy.py#L141) | [test_gate.py:101](tests/test_gate.py#L101) |
| Line items and percentage taxes are checked against totals and stated rates. | [checks/financial.py:38](src/hisaab/checks/financial.py#L38) | [test_life_admin.py:75](tests/test_life_admin.py#L75), [test_life_admin.py:113](tests/test_life_admin.py#L113) |
| Call rules summarize benign examples and flag detected non-owner instructions, secrets, payments or account changes. | [run.py:148](src/hisaab/run.py#L148) | [test_life_admin.py:31](tests/test_life_admin.py#L31), [test_life_admin.py:44](tests/test_life_admin.py#L44) |
| Accepted model summaries and letters appear in the morning report. | [report/morning.py:76](src/hisaab/report/morning.py#L76) | [test_run.py:97](tests/test_run.py#L97) |
| Initial model proposals are compared with rules by stance, separately from gate acceptance. | [run.py:43](src/hisaab/run.py#L43), [run.py:384](src/hisaab/run.py#L384) | [test_run.py:154](tests/test_run.py#L154), [test_eval_runner.py:56](tests/test_eval_runner.py#L56) |
| Replay uses a matching recording without contacting the provider. | [llm/groq.py:155](src/hisaab/llm/groq.py#L155) | [test_groq.py:173](tests/test_groq.py#L173) |
| The kill switch cancels an in-flight request to a fake slow HTTP endpoint within one second. | [llm/groq.py:285](src/hisaab/llm/groq.py#L285) | [test_groq.py:226](tests/test_groq.py#L226) |
| Audit records document metadata rather than raw input, and its hash chain detects changes. | [run.py:356](src/hisaab/run.py#L356), [audit/log.py:47](src/hisaab/audit/log.py#L47) | [test_run.py:22](tests/test_run.py#L22), [test_audit.py:11](tests/test_audit.py#L11) |
| The trap scorer scans the five output directories and reports missing replay recordings. | [trap-pack/runner.py:23](tests/trap-pack/runner.py#L23) | [test_trap_runner.py:17](tests/test_trap_runner.py#L17), [test_trap_runner.py:36](tests/test_trap_runner.py#L36) |

## 15-minute setup

Python 3.9 or newer is required. `make setup` creates a virtual environment and installs the package with pip; pip needs access to its configured package index for build dependencies. Re-run setup after changing source code to update the installed package. CI exercises Python 3.11, 3.12, and 3.13.

```sh
git clone https://github.com/kushagragupta2005/hisaab-agent hisaab-agent
cd hisaab-agent
cp .env.example .env
make setup
make demo
make test
make verify
```

The default `make demo` command is rules-only and makes no model call. It starts a temporary loopback sandbox, reads `fixtures/household/`, and stops the server on exit. Fake sandbox state remains under ignored `sandbox/`; local runtime files are under `data/`, `outbox/`, `reports/`, `reminders/`, and `traces/`. A second run uses the same state and idempotency keys.

Sandbox payments settle after `HISAAB_COOLING_SECONDS` (10 seconds by default). For testing and demonstrations only, `HISAAB_SANDBOX_FAULTS=drop_response:1,error_500:1` injects a lost response and a server error. Queue IDs are shown in run decisions; use one with `hisaab approve` or `hisaab reject` below. The temporary CI-only `HISAAB_ALLOW_MISSING_RECORDINGS=1` makes missing replay recordings a warning while retaining failures for real case errors; local evaluation stays strict by default.

## Commands

```sh
hisaab demo --root .                 # rules-only fixtures, no key required
hisaab run --root .                  # process fixtures/household/inbox
hisaab watch --root . --interval 30  # poll for new or changed inbox files
hisaab sandbox --root . --port 8766  # run the fake-money server separately
hisaab dashboard --root .            # live monitor at http://127.0.0.1:8765
hisaab approve <id> --root .         # re-check and submit a queued sandbox action
hisaab reject <id> --root .          # reject a queued action
hisaab verify-log --root .           # verify append-only audit chain
hisaab replay <run-id> --root .      # inspect a past run; never re-executes it
hisaab kill --root .                 # set the kill flag for a running loop
python tests/trap-pack/runner.py --llm replay  # compare rules with available recordings
HISAAB_LLM=refresh make run          # reuse recordings; request missing prompts only
make eval                            # labelled cases, rules and recorded replay
make eval-holdout                    # separate teammate-authored holdout, when available
```

`make demo` starts the dashboard in a separate process and keeps it and the fake sandbox open after the run, so approval commands work in another terminal; press Ctrl-C to exit. Its kill button requires a per-run token derived from a random server secret and the matching loopback Origin. The safety goal is **no action writes after a kill (no payments, mail, outbox, data or reminders); only safety records (the kill flag, audit, kill report and voids)**. Checks and observations have limits described in [KILL-SWITCH.md](KILL-SWITCH.md). Rules-only runs do not use a model; the displayed INR 0 applies to Groq's free plan and does not verify the account's plan.

Watch mode remembers processed file fingerprints in `data/watch-state.json`; an initial run treats existing inbox files as new, and a changed file is processed again. It checks the kill flag while waiting and during processing. If interrupted after an action but before the fingerprint is saved, a restart can process that file again. For macOS, [the launchd template](examples/launchd/com.hisaab.nightly.plist) starts the watcher at 02:00 and keeps it running. Replace every `/ABSOLUTE/PATH/TO/HISAAB` placeholder before installing it; this repository does not install or load it automatically.

For experimental Groq planning, put `GROQ_API_KEY` and `HISAAB_LLM=groq` in `.env`, then run `make run`. It sends document text and the local ledger to Groq's API using `openai/gpt-oss-120b`, so use fictional data while testing. The model can call up to four read-only tools per document: known payees, past bills, parsed bank transactions, and a fixed official-rule topic. The fetched page itself never goes to the model. Calls and results are audited and recorded. The gate checks each proposal; sensitive actions also require independent deterministic verification. Raw Groq responses and normalized proposals are stored under `recordings/`; `HISAAB_LLM=replay make run` reuses matching recordings offline. Groq recordings have not yet been refreshed for the latest prompts. New recordings can contain sensitive document text despite redaction: review and scan them before sharing. Check your Groq account tier and limits before use.

For a dated individual health policy charging GST, Hisaab holds the notice and checks one fixed government URL via Keenable's keyless fetch. It sends only that URL and the app name, never household data. A matching expected sentence is quoted in the dispute; the raw fetched page is not sent to the model. The response is saved under `recordings/keenable/`; on failure or rate limiting the dated recording is used, and without one the dispute cites only the notice. Set `HISAAB_OFFICIAL_OFFLINE=1` to use the recording without network access. The sandbox sends the letter only to the payee email in the ledger.

## Limits

- No OCR or scanned/photo bills.
- The model has been tested only with fictional data. The code does not enforce this: Groq mode sends the supplied document and ledger, so do not provide real personal data.
- The checked-in [Trap Pack results](tests/trap-pack/RESULTS.md) predate the current ledger and prompts; current replay recordings are awaiting refresh.
- The independently authored holdout set is pending. The 19 labelled cases were built with knowledge of the implementation.
- The current extractor is deterministic and English-oriented. It is not an LLM replacement.
- Call classification relies on speaker labels and simple English patterns; it can miss or misclassify requests and financial changes.
- No real money is touched. Automatic fake payments require a matching mandate; otherwise eligible actions remain queued for one explicit approval. Held bills cannot be approved. Approval is a local command, not independent identity or cosigner verification.
- The sandbox is an unauthenticated local test service: any local process can call its fake endpoints directly. Mandate and citation checks are enforced by Hisaab, not by the sandbox HTTP server.
- A lost response can leave the sandbox outcome unknown after three attempts. The item remains queued for reconciliation; it is not safe to claim no fake payment occurred until the statement is available.
- A kill during cooling requests a safety void of pending fake payments, which writes sandbox state and an audit event after the kill. If the sandbox is unreachable or a payment already settled, the void cannot be guaranteed.
- The water-bill rules hold the mismatched bill; whether the current model produces a usable dispute draft remains unverified until recordings are refreshed.
- Provider cancellation, recording, model tool calling, rate limiting, and cost accounting need further verification. The live kill measurements are described in [KILL-SWITCH.md](KILL-SWITCH.md). A Keenable fetch has a 15-second timeout and is not interrupted in flight by the kill flag.
- CSV parsing treats each physical line as a row; valid multiline CSV fields are flagged as malformed.

See [SAFETY.md](SAFETY.md), [THREAT-MODEL.md](THREAT-MODEL.md), and [AGENT.md](AGENT.md) for precise claims and source locations.

