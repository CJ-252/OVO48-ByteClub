"""Build a local Ollama classifier from the installed llama3:8b + sample data.

Ollama cannot train weights. This bakes labelled examples from the sample data
into a new model (system prompt + example conversations), so no Hugging Face
access or GPU training is needed. Run: py email-agent\\build_classifier.py
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import app
import training
import triage

MODEL_NAME = "llama3:8b-email-classifier"
MODELFILE = app.AGENT_DIR / "models" / "Modelfile.classifier"
BODY_LIMIT = 700


def pick_examples(per_category: int) -> list[dict]:
    examples, _ = training.split_examples(training.load_training_examples())
    chosen = []
    for category in triage.CATEGORIES:
        group = [e for e in examples if e["label"] == category]
        step = len(group) / per_category
        chosen += [group[int(i * step)] for i in range(per_category)]
    return chosen


def trimmed(email_input: dict) -> dict:
    copy = json.loads(json.dumps(email_input))
    copy["email"]["body_text"] = copy["email"]["body_text"][:BODY_LIMIT]
    return copy


def q(text: str) -> str:
    return '"""' + text.replace('"""', "'''") + '"""'


def build_modelfile(examples: list[dict]) -> str:
    system = app.build_messages(
        {}, triage.CLASSIFIER_INSTRUCTIONS, triage.CLASSIFIER_SCHEMA
    )[0]["content"]
    lines = ["FROM llama3:8b", "PARAMETER temperature 0", "PARAMETER num_ctx 16384",
             f"SYSTEM {q(system)}"]
    for example in examples:
        user = app.build_messages(
            trimmed(example["email_input"]),
            triage.CLASSIFIER_INSTRUCTIONS,
            triage.CLASSIFIER_SCHEMA,
        )[1]["content"]
        lines.append(f"MESSAGE user {q(user)}")
        lines.append(f"MESSAGE assistant {q(json.dumps({'category': example['label']}))}")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-category", type=int, default=3)
    args = parser.parse_args()
    examples = pick_examples(args.per_category)
    MODELFILE.parent.mkdir(exist_ok=True)
    MODELFILE.write_text(build_modelfile(examples), encoding="utf-8")
    print(f"Wrote {MODELFILE} with {len(examples)} examples.")
    result = subprocess.run(["ollama", "create", MODEL_NAME, "-f", str(MODELFILE)])
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
