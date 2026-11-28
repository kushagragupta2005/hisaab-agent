# Blind holdout

The teammate can add five independently authored cases here, without sharing them with the agent's authors. Each case is a folder containing one input document and `expected.json` as described in `eval/README.md`. `make eval` only reads `eval/cases/`; `make eval-holdout` is an explicit separate run. No holdout cases are supplied by the authors.
