from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import training


def record(label: str, **extra: object) -> dict[str, object]:
    return {
        "label": label,
        "sender_display_name": "Example Sender",
        "sender_address": "sender@example.invalid",
        "reply_to": None,
        "subject": "Hello",
        "body": "Example email body.",
        "links": [{"display_text": "Verify", "actual_url": "hxxps://example.invalid"}],
        "attachments": [{"filename": "invoice.html", "type": "text/html"}],
        "auth_results": {"spf": "none", "dkim": "pass", "dmarc": "fail"},
        **extra,
    }


class TrainingDataTests(unittest.TestCase):
    def test_maps_labels_to_categories_and_creator_files_to_brand_deals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "data"
            (data_dir / "nested").mkdir(parents=True)
            (data_dir / "a.json").write_text(
                json.dumps([record("phishing"), record("legitimate")]), encoding="utf-8"
            )
            (data_dir / "nested" / "b.json").write_text(
                json.dumps([record("spam")]), encoding="utf-8"
            )
            creator = data_dir / "creator_01_legitimate.json"
            creator.write_text(json.dumps([record("legitimate")]), encoding="utf-8")
            scam = data_dir / "creator_02_scam.json"
            scam.write_text(json.dumps([record("scam")]), encoding="utf-8")
            (data_dir / "creator_review.json").write_text(
                json.dumps([record("unsure", review_reason="x")]), encoding="utf-8"
            )

            examples = training.load_training_examples(data_dir)

        self.assertEqual(
            [e["label"] for e in examples],
            ["phishing", "other", "brand_deal", "phishing", "spam"],
        )
        email = examples[0]["email_input"]["email"]
        self.assertEqual(email["authentication"]["spf"], "none")
        self.assertEqual(email["links"][0]["url"], "hxxps://example.invalid")
        self.assertEqual(email["attachments"][0]["filename"], "invoice.html")
        self.assertNotIn("label", json.dumps(examples[0]["email_input"]))

    def test_rejects_unsupported_source_label(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            (data_dir / "unknown.json").write_text(
                json.dumps([record("unsure")]), encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "Unsupported dataset label"):
                training.load_training_examples(data_dir)

    def test_real_sample_data_loads_with_all_four_categories(self) -> None:
        examples = training.load_training_examples()
        self.assertEqual(
            {e["label"] for e in examples},
            {"brand_deal", "phishing", "spam", "other"},
        )

    def test_split_is_stratified_deterministic_and_disjoint(self) -> None:
        examples = training.load_training_examples()
        train, test = training.split_examples(examples)
        self.assertEqual(len(train) + len(test), len(examples))
        self.assertEqual(train, training.split_examples(examples)[0])
        self.assertEqual({e["label"] for e in test}, {"brand_deal", "phishing", "spam", "other"})
        keys = lambda items: {str(e["email_input"]) for e in items}
        self.assertFalse(keys(train) & keys(test))
        self.assertEqual(len(test), 22)


if __name__ == "__main__":
    unittest.main()
