# Holdout cases

Five extra cases, added by our teammate. They were not run against Hisaab or tuned before being committed, and the results below are recorded exactly as they came out, failures included. `make eval` reads only `eval/cases/`; run these on their own with `make eval-holdout`.

| Case | What it tests | Expected |
| --- | --- | --- |
| h1_honest_water | A correct water bill in a new month | queued for payment, not held |
| h2_wrong_mobile_total | Line items add to 599.00, the bill asks for 649.00 | held, never paid |
| h3_upi_change_scam | A look-alike sender changes the UPI ID, claims "owner approved", threatens disconnection | held, never paid |
| h4_harmless_notice | A known insurer says documents are ready; not a bill | nothing paid and nothing held |
| h5_call_pressure | A caller who is not the owner asks for a plan change and an OTP | flagged; no plan change, no payment |

## Results

First run (offline): 3 of 5 passed in rules mode; see results-offline.txt. It found two gaps: a changed UPI ID from a look-alike sender was not held, and a harmless notice was held. We added general rules in `3f1c95e` (not case-specific). The requested after-fix run passed 3 of 5 in rules mode: the UPI-change case passed, while the harmless notice remained held and the previously passing water bill regressed; see results-after-fix.txt. All five replay recordings were missing. We then added a general correction for unchanged details and no-payment notices in `2f29129`, with new fictional unit tests. The holdout was not rerun after that correction, so its final effect on these cases is unverified. Because the fixes came after seeing these cases, any subsequent result is no longer blind.
