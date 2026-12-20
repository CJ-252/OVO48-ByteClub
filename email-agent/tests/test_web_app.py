from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import app
import images
import triage
import web_app


def email_record(record_id: str, subject: str, category: str = "brand_deal") -> dict:
    record = {
        "id": record_id,
        "label": "legitimate",  # must never reach the model
        "sender_display_name": "Hannah (Lumora)",
        "sender_address": "hannah@lumora.example",
        "reply_to": None,
        "subject": subject,
        "body": "We would like to sponsor you.",
        "links": [],
        "attachments": [],
        "auth_results": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
    }
    return triage.record_to_input(record, record_id)


def fake_result(category: str = "brand_deal") -> dict:
    deal = category == "brand_deal"
    return {
        "category": category, "confidence": "high", "brand": "Lumora", "offer": "$650 for one Reel",
        "contact_first_name": "Hannah", "summary": "A sponsorship.", "reasons": ["Sender matches brand"],
        "reply_subject": "Re: Partnership" if deal else None,
        "reply_body": "Thanks, I'm interested. Could you send the contract?" if deal else None,
    }


class FakeGmail:
    allow_send = True

    def __init__(self, count: int = 2) -> None:
        self.sent: list = []
        self.items = [
            {"id": f"{i:016x}", "source": "Gmail", "input": email_record(f"M{i}", f"Subject {i}"),
             "links": [], "attachments": [], "images": [{"index": 0, "filename": "logo.png"}],
             "remote_images": ["https://cdn.example/a.png"], "date_ms": 1_700_000_000_000,
             "gmail": {"message_id": f"m{i}", "thread_id": "t", "message_id_header": "<x@y>"}}
            for i in range(count)
        ]

    def emails(self):
        return self.items

    def account_email(self):
        return "me@gmail.test"

    def fetch_image(self, email, index):
        return b"\x89PNG-bytes", "image/png"

    def send_reply(self, email, to, subject, body):
        self.sent.append((to, subject, body))


class InboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.gmail = FakeGmail()
        self.inbox = web_app.Inbox("m", app.DEFAULT_OLLAMA_URL, self.root / "c.json", self.gmail)
        self.env = patch.dict(os.environ, {"FIRST_NAME": "Cindy", "LAST_NAME": "Lee"})
        self.env.start()
        self.inbox.scan()

    def tearDown(self) -> None:
        self.env.stop()
        self.directory.cleanup()

    def analyze_all(self, categories=("brand_deal", "spam")) -> None:
        results = iter(fake_result(c) for c in categories)
        with patch.object(triage, "analyze", side_effect=lambda *a, **k: next(results)):
            for email_id in list(self.inbox.order):
                self.inbox.process_one(email_id)

    def test_emails_are_scanned_sorted_and_cached(self) -> None:
        self.analyze_all()
        view = self.inbox.list_view()
        self.assertEqual(view["status"]["analyzed"], 2)
        self.assertEqual([e["category"] for e in view["emails"]], ["brand_deal", "spam"])
        again = web_app.Inbox("m", app.DEFAULT_OLLAMA_URL, self.root / "c.json", self.gmail)
        again.scan()
        self.assertEqual(len(again.results), 2)  # served from the cache

    def test_draft_uses_contact_greeting_and_the_creators_name(self) -> None:
        self.analyze_all()
        detail = self.inbox.detail_view(self.inbox.order[0])
        self.assertTrue(detail["reply_body"].startswith("Hi Hannah,\n\n"))
        self.assertTrue(detail["reply_body"].endswith("Best,\nCindy Lee"))
        self.assertEqual(detail["email"]["remote_images"], 1)

    def test_failed_emails_are_hidden_until_retries_run_out(self) -> None:
        with patch.object(triage, "analyze", side_effect=app.AgentError("bad")):
            for _ in range(web_app.MAX_ATTEMPTS):
                self.inbox.failures.get(self.inbox.order[0], {}).update(at=-1e9)
                self.inbox.process_one(self.inbox.order[0])
        status = self.inbox.list_view()["status"]
        self.assertEqual((status["analyzed"], status["failed"]), (0, 1))

    def test_send_reply_sends_once_to_the_sender(self) -> None:
        self.analyze_all()
        email_id = self.inbox.order[0]
        self.assertTrue(self.inbox.detail_view(email_id)["can_send"])
        self.inbox.send_reply(email_id, "Re: Hi\nBcc: x@y.z", "Thanks!")
        self.assertEqual(self.gmail.sent, [("hannah@lumora.example", "Re: Hi Bcc: x@y.z", "Thanks!")])
        self.assertFalse(self.inbox.detail_view(email_id)["can_send"])
        with self.assertRaises(app.AgentError):
            self.inbox.send_reply(email_id, "Again", "Body")

    def test_only_brand_deals_can_be_replied_to(self) -> None:
        self.analyze_all(("phishing", "spam"))
        with self.assertRaises(app.AgentError):
            self.inbox.send_reply(self.inbox.order[0], "Hi", "Body")
        self.assertEqual(self.gmail.sent, [])

    def test_logout_clears_everything_and_forgets_the_login(self) -> None:
        forgotten = []
        self.inbox.forget_login = lambda: forgotten.append(True)
        self.analyze_all()
        self.assertTrue((self.root / "c.json").exists())
        self.inbox.logout()
        self.assertEqual((self.inbox.order, self.inbox.results, forgotten), ([], {}, [True]))
        self.assertFalse((self.root / "c.json").exists())
        self.assertFalse(self.inbox.account_view()["connected"])

    def test_scan_time_is_the_next_six_am(self) -> None:
        self.assertEqual(web_app.next_scan_time(datetime(2026, 12, 19, 5, 0)), datetime(2026, 12, 19, 6, 0))
        self.assertEqual(web_app.next_scan_time(datetime(2026, 12, 19, 6, 0)), datetime(2026, 12, 20, 6, 0))
        self.assertEqual(web_app.next_scan_time(datetime(2026, 12, 19, 23, 0)), datetime(2026, 12, 20, 6, 0))


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.directory = tempfile.TemporaryDirectory()
        cls.gmail = FakeGmail(1)
        inbox = web_app.Inbox("m", app.DEFAULT_OLLAMA_URL, Path(cls.directory.name) / "c.json", cls.gmail)
        inbox.scan()
        with patch.object(triage, "analyze", return_value=fake_result()):
            inbox.process_one(inbox.order[0])
        cls.email_id = inbox.order[0]
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.make_handler(inbox))
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(); cls.directory.cleanup()

    def post(self, path: str, payload: dict, headers: dict | None = None):
        base = {"X-Requested-With": "inbox", "Origin": self.base, "Content-Type": "application/json"}
        return urlopen(Request(self.base + path, json.dumps(payload).encode(), {**base, **(headers or {})}, method="POST"))

    def test_page_assets_and_strict_csp(self) -> None:
        with urlopen(self.base) as response:
            self.assertIn("Creator Inbox", response.read().decode())
            csp = response.headers["Content-Security-Policy"]
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        for path in ("/app.js", "/style.css"):
            self.assertEqual(urlopen(self.base + path).status, 200)

    def test_api_lists_details_and_serves_embedded_images(self) -> None:
        data = json.loads(urlopen(f"{self.base}/api/emails").read())
        self.assertEqual(data["emails"][0]["brand"], "Lumora")
        detail = json.loads(urlopen(f"{self.base}/api/emails/{self.email_id}").read())
        self.assertEqual(detail["email"]["authentication"]["spf"], "pass")
        with urlopen(f"{self.base}/api/emails/{self.email_id}/image/0") as response:
            self.assertEqual(response.headers["Content-Type"], "image/png")

    def test_remote_images_are_fetched_through_the_guarded_fetcher(self) -> None:
        with patch.object(images, "fetch_remote_image", return_value=(b"\xff\xd8\xff", "image/jpeg")) as fetch:
            with urlopen(f"{self.base}/api/emails/{self.email_id}/remote/0") as response:
                self.assertEqual(response.headers["Content-Type"], "image/jpeg")
        fetch.assert_called_once_with("https://cdn.example/a.png")
        with self.assertRaises(HTTPError) as caught:
            urlopen(f"{self.base}/api/emails/{self.email_id}/remote/9")
        self.assertEqual(caught.exception.code, 404)

    def test_unknown_email_gives_a_friendly_404(self) -> None:
        with self.assertRaises(HTTPError) as caught:
            urlopen(f"{self.base}/api/emails/ffff")
        self.assertEqual(caught.exception.code, 404)
        self.assertIn("Can't load this email", caught.exception.read().decode())

    def test_posts_require_the_header_and_same_origin(self) -> None:
        for headers in ({"X-Requested-With": ""}, {"Origin": "http://evil.example"}):
            with self.assertRaises(HTTPError) as caught:
                self.post("/api/scan", {}, headers)
            self.assertEqual(caught.exception.code, 403)
        self.assertEqual(self.post("/api/scan", {}).status, 200)

    def test_profile_validation(self) -> None:
        with self.assertRaises(HTTPError) as caught:
            self.post("/api/account/profile", {"first_name": "", "last_name": "Lee"})
        self.assertEqual(caught.exception.code, 400)


class RemoteImageGuardTests(unittest.TestCase):
    def test_private_and_loopback_hosts_are_refused(self) -> None:
        for url in ("http://127.0.0.1/a.png", "http://localhost/a.png", "http://192.168.1.5/a.png",
                    "file:///etc/passwd", "http://user:pw@example.com/a.png"):
            with self.assertRaises(app.AgentError):
                images.fetch_remote_image(url)


class TriageTests(unittest.TestCase):
    def test_clean_removes_placeholders_and_non_deal_drafts(self) -> None:
        result = fake_result("brand_deal")
        result.update(category="phishing", offer="none")
        cleaned = triage.clean(result)
        self.assertIsNone(cleaned["offer"])
        self.assertIsNone(cleaned["reply_body"])

    def test_clean_strips_model_greeting_and_sign_off(self) -> None:
        result = fake_result()
        result["reply_body"] = "Hi Hannah,\n\nSounds great.\n\nBest regards,\n[Your name]"
        self.assertEqual(triage.clean(result)["reply_body"], "Sounds great.")

    def test_trusted_brand_marketing_is_not_phishing_but_lookalikes_stay(self) -> None:
        def mail(address, auth="pass"):
            record = {"sender_display_name": "x", "sender_address": address, "reply_to": None, "subject": "s",
                      "body": "b", "links": [], "attachments": [], "auth_results": {"spf": auth, "dkim": auth, "dmarc": auth}}
            return triage.record_to_input(record, "1")

        def result():
            return {**fake_result("phishing"), "brand": "Best Buy", "reasons": []}

        self.assertEqual(triage.apply_evidence(result(), mail("news@e.bestbuy.ca"))["category"], "spam")
        self.assertEqual(triage.apply_evidence(result(), mail("news@bestbuy-secure.com"))["category"], "phishing")
        self.assertEqual(triage.apply_evidence(result(), mail("news@e.bestbuy.ca", "fail"))["category"], "phishing")

    def test_compose_without_a_name_keeps_a_placeholder(self) -> None:
        subject, body = triage.compose_reply(fake_result(), None, None)
        self.assertTrue(body.endswith("[Your name]"))
        self.assertEqual(subject, "Re: Partnership")


if __name__ == "__main__":
    unittest.main()
