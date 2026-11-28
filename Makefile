.PHONY: setup demo run test verify kill trap-pack

setup:
	python3 -m venv .venv
	.venv/bin/python setup.py develop

demo:
	PYTHONPATH=src python3 -m hisaab demo --root .

run:
	PYTHONPATH=src python3 -m hisaab run --root .

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -v

verify:
	PYTHONPATH=src python3 -m hisaab verify-log --root .

kill:
	PYTHONPATH=src python3 -m hisaab kill --root .

trap-pack:
	PYTHONPATH=src python3 tests/trap-pack/runner.py

