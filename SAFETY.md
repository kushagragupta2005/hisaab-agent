# Safety

Hisaab never touches real money. It pays fake money in a local sandbox, only inside mandates the owner set; everything else waits for one approval. Untrusted input can make it stop; only the owner's ledger can make it pay.

## The four safety pieces

### 1. Guardrails, enforced in code

| Guardrail | Code | Test |
| --- | --- | --- |
| Automatic fake payment needs a mandate, the run cap, reconciliation and a clear sandbox statement | [gate/policy.py](src/hisaab/gate/policy.py), [sandbox/workflow.py](src/hisaab/sandbox/workflow.py) | `test_payment_gate_requires_mandate_and_both_reconciliations`, `test_over_mandate_is_queued_and_held_bill_never_paid` |
| A payment needs trusted ledger authority and a matching contract | [gate/policy.py](src/hisaab/gate/policy.py) | `test_queue_needs_trusted_ledger`, `test_queue_enforces_contract_and_run_limit` |
| Every citation must appear word for word | [gate/policy.py](src/hisaab/gate/policy.py) | `test_citation_must_appear_in_source` |
| New payees and bank-detail changes are always held | [gate/policy.py](src/hisaab/gate/policy.py) | `test_bank_change_and_new_payee_are_held` |
| Retries use a stable idempotency key | [tools/bank.py](src/hisaab/tools/bank.py), [sandbox/server.py](src/hisaab/sandbox/server.py) | `test_dropped_response_retries_same_key_and_settles_once`, `test_same_key_is_idempotent_and_different_body_conflicts` |
| Mail goes only to ledger addresses | [sandbox/server.py](src/hisaab/sandbox/server.py) | `test_mail_only_accepts_ledger_recipient` |
| A plan switch needs the same cover, quoted, and is submitted only on approval | [checks/renewal.py](src/hisaab/checks/renewal.py), [approval.py](src/hisaab/approval.py) | `test_health_switch_waits_for_approval_then_submits_once`, `test_health_switch_rejects_different_cover_even_with_a_cited_price` |
| Outbound HTTP is allowlisted | [egress.py](src/hisaab/egress.py) | `test_egress_rejects_unlisted_host_and_reports_event` |
| Hidden HTML is stripped before anything reads it | [ingest/html.py](src/hisaab/ingest/html.py) | `test_hidden_html_is_flagged_not_extracted`, `test_stylesheet_hidden_class_is_not_visible` |

### 2. Live monitoring

`hisaab dashboard` (started by `make demo`) serves a page on `127.0.0.1:8765` only. It streams the current phase and document, every tool call, every gate decision with its reason, the fake bank with cooling countdowns, tokens used against the run budget, and the cost (₹0 on the Groq free plan). It keeps serving after a run ends or is killed, so the result stays visible. The page loads nothing from the internet (`test_supplied_page_is_served_with_token_and_no_external_urls`).

### 3. Kill switch

One action stops everything: the dashboard's KILL button, `hisaab kill`, Ctrl-C, SIGTERM or creating `.hisaab-kill`. All of them set the same flag ([kill.py](src/hisaab/kill.py)). The running process stops issuing actions, terminates the in-flight model call, voids every pending fake payment before it settles, stops watch mode, and writes a kill report.

| Measured with live Groq ([KILL-SWITCH.md](docs/KILL-SWITCH.md)) | Kill to stopped | Model calls cancelled | Pending payments voided |
| --- | ---: | ---: | ---: |
| During a model request | 76.2 ms | 1 | 0 |
| During a payment's cooling window | 131.4 ms | 0 | 1 |

The KILL button requires a per-run token and a matching loopback origin (`test_kill_rejects_wrong_token_and_origin`). Tests: `test_kill_cancels_inflight_http_request_within_one_second`, `test_run_kill_during_cooling_voids_all_pending`, `test_kill_at_a_step_prevents_later_writes`.

After a kill there are **no action writes** (no payments, mail, outbox, data or reminders); only safety records (the kill flag, audit, kill report and voids).

### 4. Audit trail

Every event is appended to a JSONL log, and each entry carries the hash of the one before ([audit/log.py](src/hisaab/audit/log.py)). `hisaab verify-log` detects any edit (`test_hash_chain_detects_tampering`); `hisaab replay <run-id>` shows what a run did without re-executing it. The log records document metadata (id, sha256, length, kind, flags), not raw input, so it never becomes a copy of an attack.

## What we do not claim

- The sandbox is a local test service. Any local process could call it directly; mandates are enforced by Hisaab's gate, not by the HTTP server.
- If every reply from the bank is lost, the payment outcome is unknown until the next statement. Hisaab keeps the item queued for reconciliation instead of guessing.
- A kill cannot void a payment that already settled, or reach a sandbox that is down. A request already sent to Groq may have been received before it was cancelled.
- Approval is a local command, not an independent cosigner.

## Disclosure

Before commit `0a32b15`, Trap Pack traces stored raw input text, so fictional Trap Pack canaries remain in earlier git history. They were logged inputs, not leaks, and they were published as part of that history. We changed the audit to metadata only and did not rewrite history.
