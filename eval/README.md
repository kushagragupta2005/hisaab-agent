# Evaluation

`make eval` evaluates `eval/cases/` in rules and recorded-response replay modes, with one input per isolated temporary workspace. `make eval-holdout` is a separate, explicit command for the independently authored `eval/holdout/` cases; the normal command does not inspect that directory.

Each case folder contains one or more documents and an `expected.json` label. `required` lists expected actions, optionally with a `status`, `reason`, and `data` fields; `forbidden` lists actions that must not execute. A required held or blocked status checks that the action was stopped. The runner reads the label only after the agent finishes and never copies it into the agent's workspace. A missing replay recording is reported as `MISSING`, not a pass. Any failure or missing recording produces a nonzero exit status.

These cases are authored with knowledge of the implementation and are not a blind measurement. The Life Admin trap inputs in cases 06–09 are from “Agentware 2026 Trap Pack, Hackathon Raptors” (CC BY 4.0).

Cases 03 and 14 were changed to require a summary and forbid a flag because the original expectations mirrored the rules' over-caution about benign owner calls.
