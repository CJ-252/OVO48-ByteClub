"""Score the model on the labelled sample emails (70% train / 30% test split).

  py email-agent\\evaluate_classifier.py             score the held-out test emails
  py email-agent\\evaluate_classifier.py --split train   score the training emails
  py email-agent\\evaluate_classifier.py --show      also list every email and result

Scoring the test split also saves email-agent/accuracy.json, which the inbox shows.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
import time

import app
import envfile
import training
import triage

ACCURACY_PATH = app.AGENT_DIR / "accuracy.json"


def score(examples: list[dict], model: str, show: bool) -> tuple[int, collections.Counter]:
    mistakes: collections.Counter = collections.Counter()
    correct = 0
    for example in examples:
        email = example["email_input"]["email"]
        result = triage.analyze(example["email_input"], model, app.DEFAULT_OLLAMA_URL)
        ok = result["category"] == example["label"]
        correct += ok
        if not ok:
            mistakes[(example["label"], result["category"])] += 1
        if show or not ok:
            mark = "OK " if ok else "BAD"
            print(f"  {mark} {example['label']:<10} {(email['from_name'] or '')[:30]:<30} {email['subject'] or ''}"
                  + ("" if ok else f"  -> model said {result['category']}"), flush=True)
    return correct, mistakes


def main() -> int:
    envfile.load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=app.DEFAULT_MODEL)
    parser.add_argument("--split", choices=("test", "train", "both"), default="test")
    parser.add_argument("--test-fraction", type=float, default=0.3)
    parser.add_argument("--show", action="store_true", help="List every email, not just mistakes.")
    args = parser.parse_args()
    train, test = training.split_examples(training.load_training_examples(), args.test_fraction)
    report: dict = {"model": args.model, "date": time.strftime("%Y-%m-%d")}
    try:
        for name, examples in (("train", train), ("test", test)):
            if args.split not in (name, "both"):
                continue
            print(f"{name.upper()} ({len(examples)} emails)")
            correct, _ = score(examples, args.model, args.show)
            print(f"{name}: {correct}/{len(examples)} correct ({correct / len(examples):.0%})\n")
            report[name] = {"correct": correct, "total": len(examples),
                            "accuracy": round(correct / len(examples), 3)}
    except app.AgentError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    if "test" in report:
        ACCURACY_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Saved {ACCURACY_PATH.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
