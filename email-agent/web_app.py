"""Local inbox in the browser.

Your newest Gmail emails (about 100) are scanned at startup, every day at
6:00 AM while this program is running, and whenever you press "Scan now". Each
email is sorted by a local model (llama3:8b through Ollama) into Brand Deals,
Phishing, Spam or other mail, and brand deals get a reply draft. Emails and
drafts never leave your computer except when you click Send.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import app
import envfile
import images
import triage

HOST = "127.0.0.1"
WEB_DIR = app.AGENT_DIR / "web"
CACHE_PATH = app.AGENT_DIR / ".cache" / "triage.json"
ACCURACY_PATH = app.AGENT_DIR / "accuracy.json"
SCAN_HOUR = 6
RETRY_SECONDS = 30
MAX_ATTEMPTS = 3
MAX_POST_BYTES = 100_000
ADDRESS_PATTERN = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def next_scan_time(now: datetime) -> datetime:
    """The next 6:00 AM after `now`."""
    scheduled = now.replace(hour=SCAN_HOUR, minute=0, second=0, microsecond=0)
    return scheduled if scheduled > now else scheduled + timedelta(days=1)


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


class Inbox:
    """Emails, analysis results, the Gmail connection, and the background worker."""

    def __init__(
        self,
        model: str,
        base_url: str,
        cache_path: Path,
        gmail: Any = None,
        connect: Callable[[], Any] | None = None,
        forget_login: Callable[[], None] = lambda: None,
    ) -> None:
        self.model, self.base_url = model, base_url
        self.cache_path = cache_path
        self.sent_path = cache_path.with_name("sent.json")
        self.gmail = gmail
        self.connect_factory = connect
        self.forget_login = forget_login
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.scan_due = threading.Event()
        self.connecting = False
        self.connect_error: str | None = None
        self.scan_error: str | None = None
        self.last_scan: datetime | None = None
        self.next_scan = next_scan_time(datetime.now())
        self.emails: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.results: dict[str, dict[str, Any]] = {}
        self.failures: dict[str, dict[str, Any]] = {}
        self.current: str | None = None
        self.cache = read_json(cache_path)
        self.sent = read_json(self.sent_path)
        self.sending: set[str] = set()
        self.image_cache: dict[tuple, tuple[bytes, str]] = {}
        if gmail is not None:
            self.scan_due.set()

    # -- profile -----------------------------------------------------------
    @staticmethod
    def profile() -> tuple[str, str]:
        return os.environ.get("FIRST_NAME", ""), os.environ.get("LAST_NAME", "")

    # -- scanning ----------------------------------------------------------
    def scan(self) -> None:
        """Fetch the newest emails from Gmail (new ones are downloaded once)."""
        if self.gmail is None:
            return
        try:
            fetched = self.gmail.emails()
        except Exception as error:  # noqa: BLE001 - network / Google API errors
            with self.lock:
                self.scan_error = f"Could not read Gmail: {error}"
            return
        with self.lock:
            self.scan_error = None
            self.emails = {email["id"]: email for email in fetched}
            self.order = [email["id"] for email in fetched]
            for email_id in self.order:
                email = self.emails[email_id]
                email["key"] = triage.content_key(email["input"], self.model)
                if email["key"] in self.cache:
                    self.results[email_id] = triage.apply_evidence(
                        triage.clean(json.loads(json.dumps(self.cache[email["key"]]))), email["input"]
                    )
            self.last_scan = datetime.now()

    def _next_pending(self) -> str | None:
        now = time.monotonic()
        with self.lock:
            for email_id in self.order:
                if email_id in self.results:
                    continue
                failure = self.failures.get(email_id)
                if failure and (
                    failure["attempts"] >= MAX_ATTEMPTS or now - failure["at"] < RETRY_SECONDS
                ):
                    continue
                return email_id
        return None

    def process_one(self, email_id: str) -> None:
        with self.lock:
            email = self.emails[email_id]
            self.current = email_id
        try:
            result = triage.analyze(email["input"], self.model, self.base_url)
        except app.AgentError as error:
            with self.lock:
                attempts = self.failures.get(email_id, {"attempts": 0})["attempts"] + 1
                self.failures[email_id] = {"attempts": attempts, "at": time.monotonic(), "error": str(error)}
                self.current = None
            return
        with self.lock:
            self.results[email_id] = result
            self.cache[email["key"]] = result
            self.failures.pop(email_id, None)
            self.current = None
            self._write(self.cache_path, self.cache)

    @staticmethod
    def _write(path: Path, data: dict[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data), encoding="utf-8")
            temporary.replace(path)
        except OSError as error:
            print(f"Warning: could not write {path.name}: {error}", file=sys.stderr)

    def request_scan(self) -> None:
        self.scan_due.set()

    def run(self) -> None:
        while not self.stop.is_set():
            if datetime.now() >= self.next_scan:
                self.next_scan = next_scan_time(datetime.now())
                self.scan_due.set()
            if self.scan_due.is_set():
                self.scan_due.clear()
                self.scan()
            email_id = self._next_pending()
            if email_id is None:
                self.stop.wait(1)
            else:
                self.process_one(email_id)

    # -- account -----------------------------------------------------------
    def connect_async(self, switch: bool = False) -> None:
        """Sign in (opens the browser). With switch=True, forget the old login first."""
        with self.lock:
            if self.connecting or self.connect_factory is None:
                return
            self.connecting = True
            self.connect_error = None

        def work() -> None:
            try:
                if switch:
                    self.clear_data()
                    self.forget_login()
                gmail = self.connect_factory()
                with self.lock:
                    self.gmail = gmail
                self.scan_due.set()
            except Exception as error:  # noqa: BLE001 - sign-in failures are shown in the UI
                with self.lock:
                    self.connect_error = str(error)
            finally:
                with self.lock:
                    self.connecting = False

        threading.Thread(target=work, daemon=True).start()

    def clear_data(self) -> None:
        """Forget this account's emails, results and sent log (also on disk)."""
        with self.lock:
            self.gmail = None
            self.emails, self.order, self.results, self.failures = {}, [], {}, {}
            self.cache, self.sent, self.image_cache = {}, {}, {}
            self.last_scan = None
            for path in (self.cache_path, self.sent_path):
                path.unlink(missing_ok=True)

    def logout(self) -> None:
        self.clear_data()
        self.forget_login()

    def account_view(self) -> dict[str, Any]:
        first, last = self.profile()
        accuracy = read_json(ACCURACY_PATH)
        with self.lock:
            gmail = self.gmail
            return {
                "connected": gmail is not None,
                "email": gmail.account_email() if gmail is not None else None,
                "can_connect": self.connect_factory is not None,
                "connecting": self.connecting,
                "error": self.connect_error or self.scan_error,
                "first_name": first,
                "last_name": last,
                "last_scan": self.last_scan.strftime("%b %d, %I:%M %p") if self.last_scan else None,
                "next_scan": self.next_scan.strftime("%b %d, %I:%M %p"),
                "accuracy": accuracy.get("test"),
                "accuracy_model": accuracy.get("model"),
                "accuracy_date": accuracy.get("date"),
                "model": self.model,
            }

    # -- views -------------------------------------------------------------
    def _summary(self, email_id: str) -> dict[str, Any]:
        email = self.emails[email_id]["input"]["email"]
        result = self.results[email_id]
        return {
            "id": email_id,
            "category": result["category"],
            "confidence": result["confidence"],
            "brand": result["brand"],
            "offer": result["offer"],
            "summary": result["summary"],
            "subject": email["subject"],
            "from_name": email["from_name"],
            "from_address": email["from_address"],
            "date_ms": self.emails[email_id].get("date_ms"),
            "has_draft": result["reply_body"] is not None,
        }

    def list_view(self) -> dict[str, Any]:
        with self.lock:
            done = [self._summary(i) for i in self.order if i in self.results]
            failed = [
                i for i, f in self.failures.items()
                if i in self.emails and f["attempts"] >= MAX_ATTEMPTS
            ]
            return {
                "status": {
                    "connected": self.gmail is not None,
                    "connecting": self.connecting,
                    "total": len(self.order),
                    "analyzed": len(done),
                    "analyzing": self.current is not None,
                    "failed": len(failed),
                    "scanning": self.scan_due.is_set(),
                },
                "emails": done,
            }

    def detail_view(self, email_id: str) -> dict[str, Any] | None:
        first, last = self.profile()
        with self.lock:
            if email_id not in self.emails or email_id not in self.results:
                return None
            email = self.emails[email_id]
            fields = email["input"]["email"]
            result = self.results[email_id]
            recipient = fields["reply_to"] or fields["from_address"]
            composed = triage.compose_reply(result, first or None, last or None)
            can_send = bool(
                self.gmail is not None
                and getattr(self.gmail, "allow_send", False)
                and composed
                and recipient
                and ADDRESS_PATTERN.match(recipient)
                and email_id not in self.sent
            )
            return {
                **self._summary(email_id),
                "can_send": can_send,
                "send_to": recipient,
                "sent": self.sent.get(email_id),
                "reasons": result["reasons"],
                "reply_subject": composed[0] if composed else None,
                "reply_body": composed[1] if composed else None,
                "email": {
                    "from_name": fields["from_name"],
                    "from_address": fields["from_address"],
                    "reply_to": fields["reply_to"],
                    "subject": fields["subject"],
                    "body": fields["body_text"],
                    "authentication": fields["authentication"],
                    "links": email["links"],
                    "attachments": email["attachments"],
                    "images": [
                        {"index": i["index"], "filename": i["filename"]}
                        for i in email.get("images", [])
                    ],
                    "remote_images": len(email.get("remote_images", [])),
                },
            }

    # -- images ------------------------------------------------------------
    def image(self, email_id: str, index: int, remote: bool = False) -> tuple[bytes, str]:
        with self.lock:
            email = self.emails.get(email_id)
            gmail = self.gmail
        if email is None or gmail is None:
            raise app.AgentError("No such image.")
        key = (email_id, index, remote)
        if key not in self.image_cache:
            if remote:
                try:
                    url = email.get("remote_images", [])[index]
                except IndexError as error:
                    raise app.AgentError("No such image.") from error
                self.image_cache[key] = images.fetch_remote_image(url)
            else:
                self.image_cache[key] = gmail.fetch_image(email, index)
            if len(self.image_cache) > 60:
                self.image_cache.pop(next(iter(self.image_cache)))
        return self.image_cache[key]

    # -- sending -----------------------------------------------------------
    def send_reply(self, email_id: str, subject: str, body: str) -> dict[str, Any]:
        """Send the (possibly edited) draft. Only called from an explicit click."""
        subject, body = re.sub(r"[\r\n]+", " ", subject).strip(), body.strip()
        if not subject or not body or len(body) > 20_000:
            raise app.AgentError("The reply needs a subject and a body under 20,000 characters.")
        detail = self.detail_view(email_id)
        if detail is None or not detail["can_send"]:
            raise app.AgentError("This email cannot be replied to from here.")
        with self.lock:
            if email_id in self.sending or email_id in self.sent:
                raise app.AgentError("A reply is already being sent or was sent.")
            self.sending.add(email_id)
            email, gmail = self.emails[email_id], self.gmail
        try:
            gmail.send_reply(email, detail["send_to"], subject, body)
            record = {"to": detail["send_to"], "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            with self.lock:
                self.sent[email_id] = record
                self._write(self.sent_path, self.sent)
            return record
        finally:
            with self.lock:
                self.sending.discard(email_id)


def make_handler(inbox: Inbox) -> type[BaseHTTPRequestHandler]:
    class RequestHandler(BaseHTTPRequestHandler):
        server_version = "LocalEmailInbox/3.0"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

        def _host_ok(self) -> bool:
            port = self.server.server_port
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                self.send_error(403, "Bad host")  # blocks DNS rebinding
                return False
            return True

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                "connect-src 'self'; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            self._send(
                status,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def do_GET(self) -> None:
            if not self._host_ok():
                return
            path = self.path.split("?", 1)[0]
            if path in STATIC_FILES:
                name, content_type = STATIC_FILES[path]
                try:
                    self._send(200, (WEB_DIR / name).read_bytes(), content_type)
                except OSError:
                    self.send_error(500, "Missing web asset")
            elif path == "/api/emails":
                self._json(200, inbox.list_view())
            elif path == "/api/account":
                self._json(200, inbox.account_view())
            elif match := re.fullmatch(r"/api/emails/([0-9a-f]+)/(image|remote)/(\d+)", path):
                try:
                    data, mime = inbox.image(match[1], int(match[3]), remote=match[2] == "remote")
                except app.AgentError:
                    self.send_error(404)
                    return
                self._send(200, data, mime)
            elif match := re.fullmatch(r"/api/emails/([0-9a-f]+)", path):
                detail = inbox.detail_view(match[1])
                if detail is None:
                    self._json(404, {"error": "Can't load this email."})
                else:
                    self._json(200, detail)
            else:
                self.send_error(404)

        def _read_body(self) -> dict[str, Any] | None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= MAX_POST_BYTES:
                    return None
                data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                return data if isinstance(data, dict) else None
            except (ValueError, UnicodeDecodeError):
                return None

        def do_POST(self) -> None:
            if not self._host_ok():
                return
            if (
                self.headers.get("X-Requested-With") != "inbox"
                or self.headers.get("Origin") != f"http://{self.headers['Host']}"
            ):
                self._json(403, {"error": "Cross-site requests are not allowed."})
                return
            payload = self._read_body()
            if payload is None:
                self._json(400, {"error": "Invalid request."})
                return
            if match := re.fullmatch(r"/api/emails/([0-9a-f]+)/send", self.path):
                subject, body = payload.get("subject"), payload.get("body")
                if not isinstance(subject, str) or not isinstance(body, str):
                    self._json(400, {"error": "Send needs a subject and a body."})
                    return
                try:
                    self._json(200, {"sent": inbox.send_reply(match[1], subject, body)})
                except app.AgentError as error:
                    self._json(400, {"error": str(error)})
            elif self.path == "/api/account/profile":
                first, last = payload.get("first_name"), payload.get("last_name")
                if not all(isinstance(v, str) and 0 < len(v.strip()) <= 60 for v in (first, last)):
                    self._json(400, {"error": "Enter a first and last name."})
                    return
                envfile.set_values({"FIRST_NAME": first, "LAST_NAME": last})
                self._json(200, inbox.account_view())
            elif self.path == "/api/account/switch":
                inbox.connect_async(switch=True)
                self._json(200, inbox.account_view())
            elif self.path == "/api/account/connect":
                inbox.connect_async()
                self._json(200, inbox.account_view())
            elif self.path == "/api/account/logout":
                inbox.logout()
                self._json(200, inbox.account_view())
            elif self.path == "/api/scan":
                inbox.request_scan()
                self._json(200, inbox.list_view()["status"])
            else:
                self.send_error(404)

    return RequestHandler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local Gmail inbox with automatic triage.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    parser.add_argument("--model", default=os.environ.get("OLLAMA_MODEL", app.DEFAULT_MODEL))
    parser.add_argument(
        "--read-only",
        action="store_true",
        default=os.environ.get("GMAIL_READ_ONLY", "").lower() in {"1", "true", "yes"},
        help="Do not request permission to send replies (no Send button).",
    )
    parser.add_argument(
        "--gmail-max",
        type=int,
        default=int(os.environ.get("GMAIL_MAX", 100)),
        help="How many of the newest emails to scan (default 100).",
    )
    parser.add_argument("--gmail-query", default=os.environ.get("GMAIL_QUERY", "in:inbox"))
    parser.add_argument(
        "--scan-once",
        action="store_true",
        help="Scan and sort the emails, then exit (used by the 6 AM scheduled task).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    envfile.load_env()
    args = build_parser().parse_args(argv)
    if not 1 <= args.port <= 65535:
        print("Error: --port must be between 1 and 65535.", file=sys.stderr)
        return 2

    import connect_gmail
    import gmail_source

    def make_source() -> Any:
        return gmail_source.GmailSource(
            args.gmail_max, args.gmail_query, allow_send=not args.read_only
        )

    if sys.stdin.isatty() and not args.scan_once:
        # First launch: ask for the name and connect Gmail before the page opens.
        try:
            if not gmail_source.TOKEN_PATH.exists():
                connect_gmail.connect(args.read_only)
            else:
                connect_gmail.ask_name()
        except (EOFError, KeyboardInterrupt):
            print("\nSkipped setup; use Settings in the page instead.")
        except Exception as error:  # noqa: BLE001 - the user can retry from the page
            print(f"Gmail setup did not finish: {error}", file=sys.stderr)

    gmail = None
    if gmail_source.TOKEN_PATH.exists():
        try:
            gmail = make_source()
        except Exception as error:  # noqa: BLE001 - revoked or expired login
            print(f"Could not use the saved Gmail login: {error}", file=sys.stderr)

    inbox = Inbox(
        args.model, app.DEFAULT_OLLAMA_URL, CACHE_PATH, gmail, make_source, gmail_source.forget_login
    )

    if args.scan_once:
        if gmail is None:
            print("Not connected. Run: py email-agent\\connect_gmail.py", file=sys.stderr)
            return 1
        inbox.scan()
        while (email_id := inbox._next_pending()) is not None:
            inbox.process_one(email_id)
        print(f"Scanned {len(inbox.order)} emails; {len(inbox.results)} sorted.")
        return 0

    threading.Thread(target=inbox.run, daemon=True).start()
    try:
        server = ThreadingHTTPServer((HOST, args.port), make_handler(inbox))
    except OSError as error:
        print(f"Could not start the local web app: {error}", file=sys.stderr)
        return 1
    print(f"Inbox running at http://{HOST}:{args.port}/  (Ctrl+C to stop)")
    print(f"Model: {args.model}. Next automatic scan: {inbox.next_scan:%b %d, %I:%M %p}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        inbox.stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
