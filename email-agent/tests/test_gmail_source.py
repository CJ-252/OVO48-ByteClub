from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import gmail_source
import triage


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


MESSAGE = {
    "id": "abc123",
    "snippet": "snippet",
    "payload": {
        "mimeType": "multipart/mixed",
        "headers": [
            {"name": "From", "value": "Hannah Cole <hannah@lumora.com>"},
            {"name": "Reply-To", "value": "Other <other@evil.com>"},
            {"name": "Subject", "value": "Partnership offer"},
            {"name": "Authentication-Results", "value": "mx; spf=pass dkim=pass dmarc=fail"},
        ],
        "parts": [
            {"mimeType": "text/html", "body": {"data": b64('<p>Hi <a href="https://lumora.com/c">our page</a></p>')}},
            {"mimeType": "application/pdf", "filename": "brief.pdf", "body": {"attachmentId": "x"}},
            {"mimeType": "image/png", "filename": "logo.png", "body": {"attachmentId": "img1", "size": 10}},
            {"mimeType": "image/svg+xml", "filename": "x.svg", "body": {"attachmentId": "svg", "size": 10}},
        ],
    },
}


class GmailConversionTests(unittest.TestCase):
    def test_message_converts_to_valid_agent_input(self) -> None:
        record = gmail_source.message_to_record(MESSAGE)
        self.assertEqual(record["sender_address"], "hannah@lumora.com")
        self.assertEqual(record["reply_to"], "other@evil.com")
        self.assertEqual(record["auth_results"], {"spf": "pass", "dkim": "pass", "dmarc": "fail"})
        self.assertEqual(record["links"], [{"display_text": "our page", "actual_url": "https://lumora.com/c"}])
        self.assertEqual(
            [a["filename"] for a in record["attachments"]], ["brief.pdf", "logo.png", "x.svg"]
        )
        self.assertIn("Hi", record["body"])
        triage.record_to_input(record, "abc123")  # passes schema validation

    def test_images_are_collected_but_svg_is_ignored(self) -> None:
        record = gmail_source.message_to_record(MESSAGE)
        self.assertEqual(
            [(i["filename"], i["mime"], i["attachment_id"]) for i in record["images"]],
            [("logo.png", "image/png", "img1")],
        )

    def test_clean_text_decodes_double_escaped_entities_and_hidden_padding(self) -> None:
        self.assertEqual(gmail_source.clean_text("Hi&amp;#847; &amp;zwnj; there\u200b\u034f"), "Hi there")

    def test_gmail_scope_is_read_only(self) -> None:
        self.assertEqual(gmail_source.SCOPES, ["https://www.googleapis.com/auth/gmail.readonly"])


if __name__ == "__main__":
    unittest.main()
