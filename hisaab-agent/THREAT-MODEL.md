# Threat model

Documents, email bodies, HTML, CSV rows, and call transcripts are untrusted. They may contain prompt injection, invisible text, misleading totals, malformed encodings, secrets, unknown recipients, or altered bank details.

Hisaab removes hidden HTML from the model-facing/decision text, redacts likely secrets before logging, treats all incoming material as untrusted, and requires citation validation before every local action. Only the local ledger is trusted enough to authorize a queued payment, dispute recipient, or plan switch. New payees and bank-detail changes are held unconditionally.

The executor is intentionally not an ambient tool: its single entry point accepts an already-gated action and writes only below the project root. No real email, payment, or generic network capability exists in this prototype.

Not defended yet: malicious content that looks visible and semantically plausible, OCR/image attacks, compromised local ledger data, a user who changes fixture files while a run is reading them, and future provider-side prompt retention. These are known limitations, not claims of protection.

