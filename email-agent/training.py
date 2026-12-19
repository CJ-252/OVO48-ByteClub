from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import triage


REPO_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = REPO_DIR / "Sample Data"
# Brand-deal examples only exist in the creator datasets next to this file.
DEFAULT_EXTRA_FILES = tuple(sorted(Path(__file__).resolve().parent.glob("creator_*.json")))


def load_training_examples(
    data_dir: Path = DEFAULT_DATA_DIR,
    extra_files: tuple[Path, ...] = DEFAULT_EXTRA_FILES,
) -> list[dict[str, Any]]:
    """Load every record under data_dir (plus extra_files) as (input, category)."""
    files = sorted(data_dir.rglob("*.json")) + [Path(f) for f in extra_files]
    if not files:
        raise ValueError(f"No JSON training files found in {data_dir}.")

    examples: list[dict[str, Any]] = []
    for path in files:
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except OSError as error:
            raise ValueError(f"Could not read training file {path}: {error}") from error
        except json.JSONDecodeError as error:
            raise ValueError(
                f"{path} is not valid JSON at line {error.lineno}, "
                f"column {error.colno}: {error.msg}"
            ) from error
        if not isinstance(records, list):
            raise ValueError(f"{path} must contain a JSON array of labeled emails.")
        for index, record in enumerate(records):
            location = f"{path}[{index}]"
            if not isinstance(record, dict):
                raise ValueError(f"{location} must be a JSON object.")
            if "review_reason" in record:
                # Review sets (e.g. creator_mixed_review.json) duplicate other
                # records and use an "unsure" label with no matching category.
                continue
            try:
                category = triage.expected_category(record, path)
                # Same conversion the web app uses, so training matches inference.
                email_input = triage.record_to_input(record, str(index))
            except (ValueError, triage.app.AgentError) as error:
                raise ValueError(f"{location}: {error}") from error
            examples.append({"email_input": email_input, "label": category})

    if not examples:
        raise ValueError(f"No labeled email records found in {data_dir}.")
    return examples


def build_training_prompt(email_input: dict[str, Any]) -> str:
    return json.dumps(email_input, ensure_ascii=False)


def split_examples(
    examples: list[dict[str, Any]], test_fraction: float = 0.3, seed: int = 7
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministic split, stratified by category, returning (train, test)."""
    if not 0 <= test_fraction < 1:
        raise ValueError("test_fraction must be at least 0 and below 1.")
    rng = random.Random(seed)
    train: list[dict[str, Any]] = []
    test: list[dict[str, Any]] = []
    for category in sorted({e["label"] for e in examples}):
        group = [e for e in examples if e["label"] == category]
        rng.shuffle(group)
        cut = round(len(group) * test_fraction)
        test += group[:cut]
        train += group[cut:]
    return train, test
