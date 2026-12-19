from __future__ import annotations

import json
import sys
import tempfile
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen


APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import app
import triage
import web_app


def email_record(record_id: str, subject: str) -> dict[str, object]:
    return {
        "id": record_id,
        "label": "legitimate",  # must never reach the model
        "sender_display_name": "Hannah (Lumora)",
        "sender_address": "hannah@lumora.invalid",
        "reply_to": None,
        "subject": subject,
        "body": "We would like to sponsor you.",
        "links": [],
        "attachments": [],
        "auth_results": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
    }


def fake_result(category: str) -> dict[str, object]:
    deal = category == "brand_deal"
    return {
        "category": category,
        "confidence": "high",
        "brand": "Lumora",
        "offer": "$650 for one Reel",
        "summary": "A sponsorship.",
        "reasons": ["Sender matches brand"],
        "reply_subject": "Re: Partnership" if deal else None,
        "reply_body": "Thanks, interested.\n[Your name]" if deal else None,
    }


class InboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        (root / "mail.json").write_text(
            json.dumps([email_record("A1", "Partnership"), email_record("A2", "Win!")]),
            encoding="utf-8",
        )
        self.inbox = web_app.Inbox(
            [(root, "*.json")], "m", app.DEFAULT_OLLAMA_URL, None, root / "cache.json"
        )
        self.inbox.scan()

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_emails_are_analyzed_automatically_and_cached(self) -> None:
        sent = []

        def fake_analyze(email_input, *args, **kwargs):
            sent.append(email_input)
            return fake_result("brand_deal" if len(sent) == 1 else "spam")

        with patch.object(triage, "analyze", side_effect=fake_analyze):
            for email_id in list(self.inbox.order):
                self.inbox.process_one(email_id)

        self.assertNotIn("legitimate", json.dumps(sent))  # labels are not sent
        view = self.inbox.list_view()
        self.assertEqual(view["status"]["analyzed"], 2)
        self.assertEqual([e["category"] for e in view["emails"]], ["brand_deal", "spam"])
        detail = self.inbox.detail_view(view["emails"][0]["id"])
        self.assertEqual(detail["reply_subject"], "Re: Partnership")
        self.assertIn("sponsor", detail["email"]["body"])

        reloaded = web_app.Inbox(
            self.inbox.sources, "m", app.DEFAULT_OLLAMA_URL, None, self.inbox.cache_path
        )
        reloaded.scan()
        self.assertEqual(len(reloaded.results), 2)  # served from cache

    def test_failures_are_reported_and_retried_later(self) -> None:
        with patch.object(triage, "analyze", side_effect=app.AgentError("Ollama down")):
            self.inbox.process_one(self.inbox.order[0])
        status = self.inbox.list_view()["status"]
        self.assertEqual(status["failed"], 1)
        self.assertEqual(status["errors"], ["Ollama down"])
        self.assertEqual(self.inbox._next_pending(), self.inbox.order[1])


class TriageTests(unittest.TestCase):
    def test_non_deals_never_keep_a_draft_and_placeholders_become_null(self) -> None:
        result = fake_result("brand_deal")
        result.update(category="phishing", offer="none")
        cleaned = triage.clean(result)
        self.assertIsNone(cleaned["offer"])
        self.assertIsNone(cleaned["reply_body"])
        self.assertIsNone(cleaned["reply_subject"])

    def test_interleave_round_robins(self) -> None:
        self.assertEqual(
            triage.interleave([[{"n": 1}, {"n": 2}], [{"n": 3}]]),
            [{"n": 1}, {"n": 3}, {"n": 2}],
        )


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        (root / "mail.json").write_text(
            json.dumps([email_record("A1", "Partnership")]), encoding="utf-8"
        )
        inbox = web_app.Inbox(
            [(root, "*.json")], "m", app.DEFAULT_OLLAMA_URL, None, root / "c.json"
        )
        inbox.scan()
        with patch.object(triage, "analyze", return_value=fake_result("brand_deal")):
            inbox.process_one(inbox.order[0])
        cls.email_id = inbox.order[0]
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.make_handler(inbox))
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.directory.cleanup()

    def test_home_page_and_assets_are_served_with_strict_csp(self) -> None:
        with urlopen(self.base) as response:
            page = response.read().decode("utf-8")
            csp = response.headers["Content-Security-Policy"]
        self.assertIn("Creator Inbox", page)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        for path in ("/app.js", "/style.css"):
            with urlopen(self.base + path) as response:
                self.assertEqual(response.status, 200)

    def test_api_lists_and_details_emails(self) -> None:
        with urlopen(f"{self.base}/api/emails") as response:
            data = json.loads(response.read())
        self.assertEqual(data["emails"][0]["brand"], "Lumora")
        self.assertEqual(data["status"]["analyzed"], 1)
        with urlopen(f"{self.base}/api/emails/{self.email_id}") as response:
            detail = json.loads(response.read())
        self.assertEqual(detail["email"]["authentication"]["spf"], "pass")
        self.assertTrue(detail["reply_body"])

    def test_unknown_email_and_path_return_404(self) -> None:
        for path in ("/api/emails/nope", "/secret"):
            with self.assertRaises(HTTPError) as caught:
                urlopen(self.base + path)
            self.assertEqual(caught.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
