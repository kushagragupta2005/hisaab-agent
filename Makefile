.PHONY: setup demo showtime run test verify kill trap-pack eval eval-holdout

setup:
	python3 -m venv .venv
	.venv/bin/python -m pip install .

demo:
	PYTHONPATH=src python3 -m hisaab demo --root .

showtime:
	@PYTHONPATH=src python3 -m hisaab showtime --root .

run:
	PYTHONPATH=src python3 -m hisaab run --root .

test:
	HISAAB_OFFICIAL_OFFLINE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v

verify:
	PYTHONPATH=src python3 -m hisaab verify-log --root .

kill:
	PYTHONPATH=src python3 -m hisaab kill --root .

trap-pack:
	PYTHONPATH=src python3 tests/trap-pack/runner.py

eval:
	PYTHONPATH=src python3 eval/runner.py --suite cases

eval-holdout:
	PYTHONPATH=src python3 eval/runner.py --suite holdout

