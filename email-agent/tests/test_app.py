from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import app


class EmailAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.input_schema = app.load_json_file(APP_DIR / "input.schema.json")
        cls.output_schema = app.load_json_file(APP_DIR / "output.schema.json")
        cls.example_input = app.load_json_file(APP_DIR / "example-input.json")

    def test_example_input_matches_schema(self) -> None:
        app.validate_document(self.example_input, self.input_schema, "Input")

    def test_dataset_records_are_mapped_without_label_annotations(self) -> None:
        dataset = app.load_dataset(str(APP_DIR / "creator_02_scam.json"))
        record = dataset[0]
        mapped = app.dataset_record_to_input(record)

        self.assertEqual(len(dataset), 12)
        self.assertEqual(app.normalize_dataset_label(record["label"]), "spam")
        self.assertNotIn("label", mapped)
        self.assertNotIn("red_flags", mapped)
        self.assertNotIn("difficulty", mapped)
        self.assertEqual(mapped["email"]["authentication"]["spf"], "fail")
        self.assertEqual(
            mapped["email"]["links"][0]["url"],
            record["links"][0]["actual_url"],
        )

    def test_all_three_sample_datasets_load_with_expected_labels(self) -> None:
        datasets = {
            "creator_01_legitimate.json": "legit",
            "creator_02_scam.json": "spam",
            "creator_03_spam.json": "spam",
        }
        for filename, expected_label in datasets.items():
            with self.subTest(filename=filename):
                records = app.load_dataset(str(APP_DIR / filename))
                self.assertEqual(len(records), 12)
                self.assertTrue(
                    all(
                        app.normalize_dataset_label(record["label"]) == expected_label
                        for record in records
                    )
                )

    def test_sample_mode_selects_examples_from_each_dataset(self) -> None:
        records, filenames = app.load_sample_records(sample_count=2)

        self.assertEqual(len(filenames), 3)
        self.assertEqual(len(records), 6)
        self.assertEqual(
            [app.normalize_dataset_label(record["label"]) for record in records],
            ["legit", "legit", "spam", "spam", "spam", "spam"],
        )

    def test_dataset_evaluation_reports_normalized_labels(self) -> None:
        records = app.load_dataset(str(APP_DIR / "creator_02_scam.json"))[:1]
        with patch.object(
            app, "analyze_email", return_value={"label": "spam"}
        ):
            result = app.evaluate_dataset(
                records,
                model="qwen2.5:0.5b",
                base_url="http://localhost:11434",
                timeout=1,
            )

        self.assertEqual(result["scored"], 1)
        self.assertEqual(result["accuracy"], 1.0)
        self.assertEqual(result["confusion_matrix"]["spam"]["spam"], 1)

    def test_rejects_invalid_authentication_result(self) -> None:
        email_input = json.loads(json.dumps(self.example_input))
        email_input["email"]["authentication"]["spf"] = "maybe"

        with self.assertRaisesRegex(app.AgentError, "does not match its schema"):
            app.validate_document(email_input, self.input_schema, "Input")

    def test_rejects_reply_for_spam(self) -> None:
        result = self.valid_result()
        result["label"] = "spam"

        with self.assertRaisesRegex(app.AgentError, "not classified as legit"):
            app.parse_and_validate_output(json.dumps(result), self.output_schema)

    def test_rejects_draft_fields_when_reply_is_disabled(self) -> None:
        result = self.valid_result()
        result["should_reply"] = False

        with self.assertRaisesRegex(app.AgentError, "disabled draft"):
            app.parse_and_validate_output(json.dumps(result), self.output_schema)

    def test_accepts_valid_review_draft(self) -> None:
        result = self.valid_result()
        parsed = app.parse_and_validate_output(json.dumps(result), self.output_schema)
        self.assertEqual(parsed["reply_body"], "Yes, please send the replacement.")

    def test_analyze_email_retries_once_when_model_output_is_invalid(self) -> None:
        invalid_output = json.dumps({"classification": {}})
        valid_output = json.dumps(self.valid_result())
        with patch.object(
            app, "call_ollama", side_effect=[invalid_output, valid_output]
        ) as call_ollama:
            result = app.analyze_email(
                self.example_input,
                model="qwen2.5:0.5b",
                base_url="http://localhost:11434",
            )

        self.assertEqual(result["label"], "legit")
        self.assertEqual(call_ollama.call_count, 2)
        self.assertIn("correction", call_ollama.call_args.kwargs)

    def test_ollama_request_uses_selected_model_and_output_schema(self) -> None:
        content = json.dumps(self.valid_result())
        response_body = json.dumps({"message": {"content": content}}).encode("utf-8")
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = response_body
        opener = Mock()
        opener.open.return_value = response

        with patch.object(app, "build_opener", return_value=opener):
            output = app.call_ollama(
                email_input=self.example_input,
                model="qwen2.5:0.5b",
                base_url="http://localhost:11434",
                instructions="Test instructions",
                output_schema=self.output_schema,
            )

        request = opener.open.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model"], "qwen2.5:0.5b")
        self.assertEqual(payload["format"], self.output_schema)
        self.assertIn("Output JSON Schema", payload["messages"][0]["content"])
        self.assertEqual(output, content)

    def test_default_model_is_llama3_8b(self) -> None:
        args = app.build_parser().parse_args(["--input", "-"])
        self.assertEqual(args.model, "llama3:8b")

    def test_classifier_disagreement_suppresses_reply_for_spam(self) -> None:
        result = self.valid_result()
        result["label"] = "legit"

        combined = app.combine_classifier_result(result, "spam")

        self.assertEqual(combined["label"], "spam")
        self.assertEqual(combined["confidence"], "low")
        self.assertFalse(combined["should_reply"])
        self.assertIsNone(combined["reply_subject"])
        self.assertIsNone(combined["reply_body"])
        app.validate_document(combined, self.output_schema, "Combined model response")

    def test_classifier_does_not_override_base_model_uncertainty(self) -> None:
        result = self.valid_result()
        result["label"] = "unsure"

        combined = app.combine_classifier_result(result, "legit")

        self.assertEqual(combined["label"], "unsure")
        self.assertEqual(combined["confidence"], "low")

    def test_analyze_email_uses_classifier_before_base_model(self) -> None:
        content = json.dumps(self.valid_result())
        with (
            patch.object(app, "classify_email", return_value="spam") as classifier,
            patch.object(app, "call_ollama", return_value=content),
        ):
            result = app.analyze_email(
                self.example_input,
                "llama3:8b",
                "http://localhost:11434",
                classifier_model="llama3:8b-email-classifier",
            )

        classifier.assert_called_once_with(
            self.example_input,
            "llama3:8b-email-classifier",
            "http://localhost:11434",
            timeout=app.REQUEST_TIMEOUT_SECONDS,
        )
        self.assertEqual(result["label"], "spam")
        self.assertFalse(result["should_reply"])

    def test_rejects_non_local_ollama_url(self) -> None:
        with self.assertRaises(app.AgentError):
            app.require_loopback_url("https://example.com")

    @staticmethod
    def valid_result() -> dict[str, object]:
        return {
            "label": "legit",
            "confidence": "high",
            "rationale": "The supplied authentication checks passed.",
            "summary": "The sender offers a free replacement mug.",
            "important_details": [
                "Claimed brand: Northstar Store",
                "Case reference: 9042",
                "The replacement is free.",
            ],
            "should_reply": True,
            "reply_subject": "Re: Replacement for case 9042",
            "reply_body": "Yes, please send the replacement.",
        }


if __name__ == "__main__":
    unittest.main()
