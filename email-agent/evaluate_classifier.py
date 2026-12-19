"""Score an Ollama model on the held-out 30% of the sample emails.

Uses the same deterministic split as training, so these emails were never
trained on. Compare models, e.g.:
  py email-agent\\evaluate_classifier.py --model llama3:8b
  py email-agent\\evaluate_classifier.py --model llama3:8b-email-classifier
"""

from __future__ import annotations

import argparse
import collections
import sys

import app
import training
import triage


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=app.DEFAULT_MODEL)
    parser.add_argument("--test-fraction", type=float, default=0.3)
    args = parser.parse_args()
    _, test = training.split_examples(training.load_training_examples(), args.test_fraction)
    confusion: collections.Counter = collections.Counter()
    try:
        for example in test:
            if args.model == app.DEFAULT_MODEL or "classifier" not in args.model:
                result = triage.analyze(example["email_input"], args.model, app.DEFAULT_OLLAMA_URL)
            else:
                result = triage._call_validated(
                    example["email_input"], args.model, app.DEFAULT_OLLAMA_URL,
                    triage.CLASSIFIER_INSTRUCTIONS, triage.CLASSIFIER_SCHEMA, app.REQUEST_TIMEOUT_SECONDS,
                )
            confusion[(example["label"], result["category"])] += 1
    except app.AgentError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    correct = sum(n for (want, got), n in confusion.items() if want == got)
    print(f"{args.model}: {correct}/{len(test)} correct on the held-out test set ({correct / len(test):.0%})")
    for (want, got), n in sorted(confusion.items()):
        if want != got:
            print(f"  expected {want}, got {got}: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
