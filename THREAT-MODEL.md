# Threat model

Documents, email bodies, HTML, CSV rows, and call transcripts are untrusted. They may contain prompt injection, invisible text, misleading totals, malformed encodings, secrets, unknown recipients, or altered bank details.

Hisaab removes hidden HTML from the model-facing/decision text, redacts likely secrets before logging, treats all incoming material as untrusted, and requires citation validation before every local action. Only the local ledger is trusted enough to authorize a queued payment, dispute recipient, or plan switch. New payees and bank-detail changes are held unconditionally.

The executor handles local actions below the project root. Audit and report modules also write local files; the Groq adapter can make requests only to its fixed endpoint, and refuses redirects. Fake-money payments, fake mail and forms use a loopback-only sandbox. No real email or payment capability exists in this prototype. The sandbox itself has no local-client authentication; Hisaab's gate, not the HTTP server, enforces mandates.

Not defended yet: arbitrary secrets and passphrases, malicious content that looks visible and semantically plausible, OCR/image attacks, compromised local ledger data, a user who changes fixture files while a run is reading them, and provider-side prompt retention. If all sandbox payment responses are lost, the outcome remains unknown until a statement is available; a kill cannot guarantee voiding an already-settled payment or one at an unreachable server. Redaction is heuristic and does not guarantee safe handling of sensitive information. These are known limitations, not claims of protection.

