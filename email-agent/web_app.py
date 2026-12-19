"""Local inbox in the browser: emails are parsed and sorted automatically.

A background worker scans the inbox, runs each new email through the local
Ollama model, and caches the results. The page polls for progress, so nothing
needs to be pasted or submitted.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.request import ProxyHandler, build_opener

import app
import envfile
import triage


HOST = "127.0.0.1"
WEB_DIR = app.AGENT_DIR / "web"
DEFAULT_INBOX = app.AGENT_DIR / "inbox"
DEFAULT_CACHE = app.AGENT_DIR / ".cache" / "triage.json"
SAMPLE_DIR = app.AGENT_DIR.parent / "Sample Data"
DEFAULT_CLASSIFIER = "llama3:8b-email-classifier"
RESCAN_SECONDS = 10
GMAIL_POLL_SECONDS = 60
RETRY_SECONDS = 30
MAX_ATTEMPTS = 3
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


class Inbox:
    """Holds emails and analysis results; a worker thread fills in the results."""

    def __init__(
        self,
        sources: list[tuple[Path, str]],
        model: str,
        base_url: str,
        classifier_model: str | None,
        cache_path: Path,
        gmail: Any = None,
    ) -> None:
        self.gmail = gmail
        self.gmail_emails: list[dict[str, Any]] = []
        self.gmail_error: str | None = None
        self.last_gmail_poll = float("-inf")
        self.sources = sources
        self.model = model
        self.base_url = base_url
        self.classifier_model = classifier_model
        self.cache_path = cache_path
        self.lock = threading.Lock()
        self.emails: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.results: dict[str, dict[str, Any]] = {}
        self.failures: dict[str, dict[str, Any]] = {}
        self.parse_errors: list[str] = []
        self.current: str | None = None
        self.stop = threading.Event()
        self.cache = self._load_cache()

    # -- cache -------------------------------------------------------------
    def _load_cache(self) -> dict[str, Any]:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.cache_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.cache), encoding="utf-8")
            temporary.replace(self.cache_path)
        except OSError as error:
            print(f"Warning: could not write cache: {error}", file=sys.stderr)

    # -- scanning ----------------------------------------------------------
    def scan(self) -> None:
        groups: list[list[dict[str, Any]]] = []
        errors: list[str] = []
        for source, pattern in self.sources:
            files = sorted(source.glob(pattern)) if source.is_dir() else []
            for path in files:
                try:
                    groups.append(triage.load_inbox_file(path))
                except app.AgentError as error:
                    errors.append(str(error))
        if self.gmail is not None:
            if time.monotonic() - self.last_gmail_poll >= GMAIL_POLL_SECONDS:
                self.last_gmail_poll = time.monotonic()
                try:
                    self.gmail_emails = self.gmail.emails()
                    self.gmail_error = None
                except Exception as error:  # noqa: BLE001 - network/API failures
                    self.gmail_error = f"Gmail: {error}"
            if self.gmail_error:
                errors.append(self.gmail_error)
            groups.insert(0, self.gmail_emails)
        ordered = triage.interleave(groups)
        with self.lock:
            self.parse_errors = errors
            self.emails = {email["id"]: email for email in ordered}
            self.order = [email["id"] for email in ordered]
            for email_id in self.order:
                key = triage.content_key(
                    self.emails[email_id]["input"], self.model, self.classifier_model
                )
                self.emails[email_id]["key"] = key
                if key in self.cache:
                    self.results[email_id] = triage.clean(self.cache[key])

    def _next_pending(self) -> str | None:
        now = time.monotonic()
        with self.lock:
            for email_id in self.order:
                if email_id in self.results:
                    continue
                failure = self.failures.get(email_id)
                if failure and (
                    failure["attempts"] >= MAX_ATTEMPTS
                    or now - failure["at"] < RETRY_SECONDS
                ):
                    continue
                return email_id
        return None

    def process_one(self, email_id: str) -> None:
        with self.lock:
            email = self.emails[email_id]
            self.current = email_id
        try:
            result = triage.analyze(
                email["input"], self.model, self.base_url, self.classifier_model
            )
        except app.AgentError as error:
            with self.lock:
                previous = self.failures.get(email_id, {"attempts": 0})
                self.failures[email_id] = {
                    "attempts": previous["attempts"] + 1,
                    "at": time.monotonic(),
                    "error": str(error),
                }
                self.current = None
            return
        with self.lock:
            self.results[email_id] = result
            self.cache[email["key"]] = result
            self.failures.pop(email_id, None)
            self.current = None
            self._save_cache()

    def run(self) -> None:
        last_scan = 0.0
        while not self.stop.is_set():
            if time.monotonic() - last_scan >= RESCAN_SECONDS:
                self.scan()
                last_scan = time.monotonic()
            email_id = self._next_pending()
            if email_id is None:
                self.stop.wait(1)
            else:
                self.process_one(email_id)

    # -- views for the API -------------------------------------------------
    def summary_item(self, email_id: str) -> dict[str, Any]:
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
            "has_draft": result["reply_body"] is not None,
        }

    def list_view(self) -> dict[str, Any]:
        with self.lock:
            done = [self.summary_item(i) for i in self.order if i in self.results]
            failed = {i: f for i, f in self.failures.items() if i in self.emails}
            errors = sorted({f["error"] for f in failed.values()})[:3]
            return {
                "status": {
                    "total": len(self.order),
                    "analyzed": len(done),
                    "analyzing": self.current is not None,
                    "failed": len(failed),
                    "errors": errors,
                    "parse_errors": self.parse_errors[:3],
                    "model": self.model,
                    "classifier": self.classifier_model,
                },
                "emails": done,
            }

    def detail_view(self, email_id: str) -> dict[str, Any] | None:
        with self.lock:
            if email_id not in self.emails or email_id not in self.results:
                return None
            email = self.emails[email_id]
            fields = email["input"]["email"]
            return {
                **self.summary_item(email_id),
                "reasons": self.results[email_id]["reasons"],
                "reply_subject": self.results[email_id]["reply_subject"],
                "reply_body": self.results[email_id]["reply_body"],
                "email": {
                    "from_name": fields["from_name"],
                    "from_address": fields["from_address"],
                    "reply_to": fields["reply_to"],
                    "subject": fields["subject"],
                    "body": fields["body_text"],
                    "authentication": fields["authentication"],
                    "links": email["links"],
                    "attachments": email["attachments"],
                    "source": email["source"],
                },
            }


def installed_models(base_url: str) -> set[str] | None:
    """Names of the models installed in Ollama, or None if it is unreachable."""
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(f"{app.require_loopback_url(base_url)}/api/tags", timeout=5) as r:
            data = json.loads(r.read().decode("utf-8"))
        return {m["name"] for m in data.get("models", [])}
    except Exception:  # noqa: BLE001 - any failure just means "not available"
        return None


def make_handler(inbox: Inbox) -> type[BaseHTTPRequestHandler]:
    class RequestHandler(BaseHTTPRequestHandler):
        server_version = "LocalEmailInbox/2.0"

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in STATIC_FILES:
                name, content_type = STATIC_FILES[path]
                try:
                    body = (WEB_DIR / name).read_bytes()
                except OSError:
                    self.send_error(500, "Missing web asset")
                    return
                self._send(200, body, content_type)
            elif path == "/api/emails":
                self._send_json(200, inbox.list_view())
            elif path.startswith("/api/emails/"):
                detail = inbox.detail_view(path.rsplit("/", 1)[1])
                if detail is None:
                    self._send_json(404, {"error": "Email not found or not analyzed yet."})
                else:
                    self._send_json(200, detail)
            else:
                self.send_error(404)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            self._send(
                status,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

    return RequestHandler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local email inbox with automatic triage.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    parser.add_argument("--model", default=os.environ.get("OLLAMA_MODEL", app.DEFAULT_MODEL))
    parser.add_argument(
        "--classifier-model",
        default=None,
        help=f"Fine-tuned classifier (default: {DEFAULT_CLASSIFIER} if installed).",
    )
    parser.add_argument(
        "--inbox", type=Path, default=DEFAULT_INBOX, help="Folder of email .json files."
    )
    parser.add_argument(
        "--no-samples",
        action="store_true",
        help="Do not also load the bundled sample emails.",
    )
    parser.add_argument(
        "--gmail",
        action="store_true",
        help="Read your real Gmail inbox (read-only); skips the sample emails.",
    )
    parser.add_argument(
        "--no-gmail", action="store_true", help="Ignore Gmail even if it is set up."
    )
    parser.add_argument("--gmail-max", type=int, default=int(os.environ.get("GMAIL_MAX", 50)), help="Newest N messages.")
    parser.add_argument("--gmail-query", default=os.environ.get("GMAIL_QUERY", "in:inbox"), help="Gmail search query.")
    return parser


def main(argv: list[str] | None = None) -> int:
    envfile.load_env()
    args = build_parser().parse_args(argv)
    if not 1 <= args.port <= 65535:
        print("Error: --port must be between 1 and 65535.", file=sys.stderr)
        return 2

    base_url = app.DEFAULT_OLLAMA_URL
    models = installed_models(base_url)
    if models is None:
        print("Warning: Ollama is not reachable; emails will wait until it is.")
    elif not any(name.split(":")[0:2] == args.model.split(":")[0:2] for name in models):
        print(f"Warning: model {args.model} is not installed. Run: ollama pull {args.model}")
    classifier = args.classifier_model
    if classifier is None and models and DEFAULT_CLASSIFIER in models:
        classifier = DEFAULT_CLASSIFIER

    sources = [(args.inbox, "*.json")]
    gmail = None
    import gmail_source

    if args.gmail or (not args.no_gmail and gmail_source.TOKEN_PATH.exists()):

        try:
            gmail = gmail_source.GmailSource(args.gmail_max, args.gmail_query)
        except app.AgentError as error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
    if not args.no_samples and gmail is None:
        sources += [(SAMPLE_DIR, "*.json"), (app.AGENT_DIR, "creator_*.json")]
    args.inbox.mkdir(parents=True, exist_ok=True)
    inbox = Inbox(sources, args.model, base_url, classifier, DEFAULT_CACHE, gmail)
    inbox.scan()
    threading.Thread(target=inbox.run, daemon=True).start()

    try:
        server = ThreadingHTTPServer((HOST, args.port), make_handler(inbox))
    except OSError as error:
        print(f"Could not start the local web app: {error}", file=sys.stderr)
        return 1
    print(f"Inbox running at http://{HOST}:{args.port}/  (Ctrl+C to stop)")
    print(f"Model: {args.model}; classifier: {classifier or 'none'}; emails: {len(inbox.order)}")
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
