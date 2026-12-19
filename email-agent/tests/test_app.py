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

    def test_rejects_invalid_authentication_result(self) -> None:
        email_input = json.loads(json.dumps(self.example_input))
        email_input["email"]["authentication"]["spf"] = "maybe"

        with self.assertRaisesRegex(app.AgentError, "does not match its schema"):
            app.validate_document(email_input, self.input_schema, "Input")

    def test_rejects_reply_for_spam(self) -> None:
        result = self.valid_result()
        result["classification"]["label"] = "spam"

        with self.assertRaisesRegex(app.AgentError, "not classified as legit"):
            app.parse_and_validate_output(json.dumps(result), self.output_schema)

    def test_rejects_draft_fields_when_reply_is_disabled(self) -> None:
        result = self.valid_result()
        result["reply_draft"]["should_reply"] = False

        with self.assertRaisesRegex(app.AgentError, "disabled draft"):
            app.parse_and_validate_output(json.dumps(result), self.output_schema)

    def test_accepts_valid_review_draft(self) -> None:
        result = self.valid_result()
        parsed = app.parse_and_validate_output(json.dumps(result), self.output_schema)
        self.assertEqual(parsed["reply_draft"]["body"], "Yes, please send the replacement.")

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
        self.assertEqual(output, content)

    def test_rejects_non_local_ollama_url(self) -> None:
        with self.assertRaises(app.AgentError):
            app.require_loopback_url("https://example.com")

    @staticmethod
    def valid_result() -> dict[str, object]:
        return {
            "classification": {
                "label": "legit",
                "confidence": "high",
                "rationale": "The supplied authentication checks passed.",
                "signals": ["SPF, DKIM, and DMARC passed."],
            },
            "extracted_details": {
                "sender_name": "Northstar Store Support",
                "sender_address": "support@northstar.example",
                "claimed_brand": "Northstar Store",
                "subject": "Replacement for case 9042",
                "email_type": "support",
                "summary": "The sender offers a free replacement mug.",
                "request": "Confirm whether to ship the replacement.",
                "key_points": ["Case 9042", "Replacement is free"],
                "dates": [],
                "money": [],
                "order_or_case_reference": "9042",
                "links": [],
            },
            "reply_draft": {
                "should_reply": True,
                "subject": "Re: Replacement for case 9042",
                "body": "Yes, please send the replacement.",
                "review_notes": ["Review before sending."],
            },
        }


if __name__ == "__main__":
    unittest.main()
