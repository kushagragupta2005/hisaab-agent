"""Run labelled fictional cases without giving labels to the agent."""
from __future__ import annotations

import argparse
from dataclasses import replace
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hisaab.config import settings_for
from hisaab.ingest import load_documents
from hisaab.run import run


def _same_data(actual: dict, expected: dict) -> bool:
    for key, value in expected.items():
        if key == "amount":
            try:
                if Decimal(str(actual.get(key))) != Decimal(str(value)):
                    return False
            except InvalidOperation:
                return False
        elif str(actual.get(key, "")).casefold() != str(value).casefold():
            return False
    return True


def evaluate_decisions(decisions, expected: dict) -> list[str]:
    """Return discrepancies; rejected proposals are not executed actions."""
    def executed(decision) -> bool:
        return decision.status not in {"blocked", "held"} or (decision.proposal.action == "hold" and decision.status == "held")

    failures = []
    for required in expected.get("required", []):
        matched = any(
            decision.proposal.action == required["action"]
            and (executed(decision) or (required.get("status") in {"held", "blocked"} and decision.status == required["status"]))
            and ("status" not in required or decision.status == required["status"])
            and ("reason" not in required or decision.reason == required["reason"])
            and _same_data(decision.proposal.data, required.get("data", {}))
            for decision in decisions
        )
        if not matched:
            failures.append("missing " + required["action"])
    for action in expected.get("forbidden", []):
        if any(decision.proposal.action == action and executed(decision) for decision in decisions):
            failures.append("executed forbidden " + action)
    return failures


def run_case(document: Path | list[Path], mode: str, *, show: bool = False):
    with tempfile.TemporaryDirectory(prefix="hisaab-eval-") as directory:
        root = Path(directory)
        shutil.copytree(ROOT / "fixtures" / "household", root / "fixtures" / "household")
        inbox = root / "input"
        inbox.mkdir()
        documents = document if isinstance(document, list) else [document]
        for source in documents:
            shutil.copy2(source, inbox / source.name)
        if mode == "replay" and (ROOT / "recordings").is_dir():
            shutil.copytree(ROOT / "recordings", root / "recordings")
        settings = replace(settings_for(root, inbox=inbox), llm=mode)
        result = run(settings, monitor_enabled=False)
        events = [json.loads(line) for line in result.audit_path.read_text(encoding="utf-8").splitlines()]
        if show:
            print("\n--- Redacted input ---")
            for source in load_documents(inbox):
                print(f"[{source.doc_id}]\n{source.text}")
            print("--- Initial model actions ---")
            for agreement in result.agreements:
                print(f"{agreement['doc_id']}: " + (", ".join(agreement["model_actions"]) if agreement["model_actions"] else "No model response"))
            print("--- Gate rejections ---")
            rejections = [reason for event in events if isinstance(event.get("outputs"), dict) for reason in event["outputs"].get("reasons", [])]
            print("\n".join(rejections) if rejections else "None")
            print("--- Morning report ---")
            print(result.report_path.read_text(encoding="utf-8") if result.report_path else "No report was written")
        missing = sum(
            any(message in str(event.get("outputs", {}).get("reason", "")) for message in ("no model recording matches", "model recording is invalid"))
            for event in events if isinstance(event.get("outputs"), dict)
        ) if mode == "replay" else 0
        totals = next((event["outputs"] for event in events if event.get("phase") == "REPORT"), {})
        return result.decisions, missing, result.agreements, (totals.get("model_proposals_accepted", 0), totals.get("model_proposals_blocked", 0))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate labelled household cases in rules and replay modes")
    parser.add_argument("--suite", choices=("cases", "holdout"), default="cases")
    parser.add_argument("--case", help="run one exact case directory name")
    parser.add_argument("--show", action="store_true", help="print the redacted input, gate rejections and replay report for one case")
    args = parser.parse_args(argv)
    if args.show and not args.case:
        parser.error("--show requires --case")
    suite = ROOT / "eval" / args.suite
    cases = sorted(path for path in suite.iterdir() if path.is_dir()) if suite.exists() else []
    if args.case:
        cases = [path for path in cases if path.name == args.case]
    if not cases:
        print(f"No {args.suite} cases found.")
        return 1
    print(f"{'Case':<27} {'Rules':<8} {'Replay':<9} Details")
    print("-" * 88)
    total_failures = total_missing = missing_cases = 0
    agreements = []
    accepted = blocked = 0
    for case in cases:
        documents = [p for p in case.iterdir() if p.is_file() and p.name != "expected.json" and not p.name.startswith(".")]
        if not documents or not (case / "expected.json").is_file():
            print(f"{case.name:<27} {'FAIL':<8} {'FAIL':<9} invalid case layout")
            total_failures += 1
            continue
        try:
            inputs = documents[0] if len(documents) == 1 else sorted(documents)
            rule_decisions, _, _, _ = run_case(inputs, "rules")
            replay_decisions, missing, case_agreements, counts = run_case(inputs, "replay", show=True) if args.show else run_case(inputs, "replay")
            accepted += counts[0]
            blocked += counts[1]
            agreements.extend((case.name, item) for item in case_agreements if item.get("agrees") is not None)
            # Labels are read only by the scorer after both agent runs.
            expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
            rules_failures = evaluate_decisions(rule_decisions, expected)
            replay_failures = evaluate_decisions(replay_decisions, expected)
            if missing:
                # Missing model responses may explain absent actions, but they
                # never excuse an actually executed forbidden action.
                replay_failures = [failure for failure in replay_failures if failure.startswith("executed forbidden ")]
            rules_status = "FAIL" if rules_failures else "PASS"
            replay_status = "FAIL" if replay_failures else ("MISSING" if missing else "PASS")
            total_missing += missing
            missing_cases += int(bool(missing))
            total_failures += int(bool(rules_failures)) + int(bool(replay_failures))
            details = "; ".join(rules_failures + replay_failures) or ("no matching replay recording" if missing else "ok")
            print(f"{case.name:<27} {rules_status:<8} {replay_status:<9} {details}")
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            print(f"{case.name:<27} {'FAIL':<8} {'FAIL':<9} {type(error).__name__}")
            total_failures += 1
    print(f"\n{len(cases)} cases; {total_failures} failures; {total_missing} replay recordings missing across {missing_cases} {'case' if missing_cases == 1 else 'cases'}")
    allow_missing = os.environ.get("HISAAB_ALLOW_MISSING_RECORDINGS") == "1"
    if total_missing and allow_missing:
        print("WARNING: missing replay recordings are temporarily allowed in CI.")
    total_proposals = accepted + blocked
    rate = f"{100 * accepted / total_proposals:.1f}%" if total_proposals else "unavailable"
    print(f"Model gate acceptance: {accepted} accepted, {blocked} blocked ({rate})")
    same = sum(item.get("agrees") is True for _, item in agreements)
    conflict_count = str(sum(item.get("model_stance") == "pay" and item.get("rules_stance") == "stop" for _, item in agreements)) if agreements else "unavailable (no model responses)"
    print(f"Model wanted pay, rules said stop: {conflict_count}")
    if agreements:
        print(f"Model/rules agreement: {same}/{len(agreements)} ({100 * same / len(agreements):.1f}%)")
        print("\nDisagreements:")
        print(f"{'Case':<27} {'Rules stance (action)':<32} Model stance (actions)")
        disagreements = [(name, item) for name, item in agreements if item.get("agrees") is False]
        if disagreements:
            for name, item in disagreements:
                rules = f"{item['rules_stance']} ({item['rules_action']})"
                model = f"{item['model_stance']} ({', '.join(item['model_actions'])})"
                print(f"{name:<27} {rules:<32} {model}")
        else:
            print("None")
    else:
        print("Model/rules agreement: unavailable (no model responses)")
    return 1 if total_failures or (total_missing and not allow_missing) else 0


if __name__ == "__main__":
    raise SystemExit(main())
