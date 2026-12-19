"""Read-only Gmail connection for the local inbox.

Uses Google's OAuth "installed app" flow with the read-only scope, so this code
cannot send, delete, label, or modify mail. The token stays on this computer.
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import re
from email.utils import getaddresses, parseaddr
from pathlib import Path
from typing import Any

import app
import triage


SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
GMAIL_DIR = app.AGENT_DIR / "gmail"
CREDENTIALS_PATH = GMAIL_DIR / "credentials.json"
TOKEN_PATH = GMAIL_DIR / "token.json"
MAX_BODY_CHARS = 8000
URL_PATTERN = re.compile(r"https?://[^\s<>\"')\]]+")
AUTH_PATTERN = re.compile(r"\b(spf|dkim|dmarc)=(\w+)", re.IGNORECASE)


def _header(headers: list[dict[str, str]], name: str) -> str | None:
    for header in headers:
        if header.get("name", "").lower() == name.lower():
            return header.get("value")
    return None


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode(
        "utf-8", errors="replace"
    )


def _html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style).*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def _walk_parts(payload: dict[str, Any]):
    yield payload
    for part in payload.get("parts", []) or []:
        yield from _walk_parts(part)


def extract_body(payload: dict[str, Any]) -> tuple[str, list[dict[str, str | None]]]:
    """Plain-text body (HTML stripped if needed) and the real link targets."""
    plain, markup = [], []
    for part in _walk_parts(payload):
        data = (part.get("body") or {}).get("data")
        if not data or part.get("filename"):
            continue
        if part.get("mimeType") == "text/plain":
            plain.append(_decode(data))
        elif part.get("mimeType") == "text/html":
            markup.append(_decode(data))
    links: dict[str, str | None] = {}
    for source in markup:  # anchors reveal where the visible text really goes
        for url, text in re.findall(r'(?is)<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', source):
            if url.startswith("http"):
                links.setdefault(html.unescape(url), _html_to_text(text) or None)
    body = "\n".join(plain).strip() or "\n".join(_html_to_text(m) for m in markup)
    for url in URL_PATTERN.findall(body):
        links.setdefault(url, None)
    link_list = [{"display_text": text, "actual_url": url} for url, text in links.items()]
    return body[:MAX_BODY_CHARS], link_list[:25]


def message_to_record(message: dict[str, Any]) -> dict[str, Any]:
    """Convert a Gmail API message (format=full) to the app's record format."""
    payload = message.get("payload", {})
    headers = payload.get("headers", [])
    name, address = parseaddr(_header(headers, "From") or "")
    reply_to = _header(headers, "Reply-To")
    reply_address = getaddresses([reply_to])[0][1] if reply_to else None
    auth = {
        key.lower(): value.lower()
        for key, value in AUTH_PATTERN.findall(
            " ".join(
                h["value"]
                for h in headers
                if h.get("name", "").lower() == "authentication-results"
            )
        )
    }
    body, links = extract_body(payload)
    attachments = [
        {"filename": part["filename"], "type": part.get("mimeType")}
        for part in _walk_parts(payload)
        if part.get("filename")
    ]
    return {
        "id": message["id"],
        "sender_display_name": name or None,
        "sender_address": address or None,
        "reply_to": reply_address or None,
        "subject": _header(headers, "Subject"),
        "body": body or message.get("snippet", ""),
        "links": links,
        "attachments": attachments,
        "auth_results": {k: auth.get(k, "none") for k in ("spf", "dkim", "dmarc")},
    }


class GmailSource:
    """Fetches recent inbox messages; each message is downloaded only once."""

    def __init__(self, max_messages: int = 50, query: str = "in:inbox") -> None:
        self.max_messages = max_messages
        self.query = query
        self.service = self._connect()
        self.fetched: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _connect() -> Any:
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as error:
            raise app.AgentError(
                "Gmail support needs: py -m pip install -r email-agent\\requirements.txt"
            ) from error

        credentials = None
        if TOKEN_PATH.exists():
            credentials = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
        if not credentials or not credentials.valid:
            if credentials and credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
            else:
                client_id = os.environ.get("GMAIL_CLIENT_ID")
                client_secret = os.environ.get("GMAIL_CLIENT_SECRET")
                if client_id and client_secret:
                    flow = InstalledAppFlow.from_client_config(
                        {
                            "installed": {
                                "client_id": client_id,
                                "client_secret": client_secret,
                                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                                "token_uri": "https://oauth2.googleapis.com/token",
                                "redirect_uris": ["http://localhost"],
                            }
                        },
                        SCOPES,
                    )
                elif CREDENTIALS_PATH.exists():
                    flow = InstalledAppFlow.from_client_secrets_file(
                        str(CREDENTIALS_PATH), SCOPES
                    )
                else:
                    raise app.AgentError(
                        "Gmail is not set up: put GMAIL_CLIENT_ID and "
                        "GMAIL_CLIENT_SECRET in .env (see .env.example) or save "
                        f"{CREDENTIALS_PATH}."
                    )
                credentials = flow.run_local_server(port=0)  # opens your browser
            TOKEN_PATH.write_text(credentials.to_json(), encoding="utf-8")
        return build("gmail", "v1", credentials=credentials, cache_discovery=False)

    def emails(self) -> list[dict[str, Any]]:
        listing = (
            self.service.users()
            .messages()
            .list(userId="me", q=self.query, maxResults=self.max_messages)
            .execute()
        )
        ids = [m["id"] for m in listing.get("messages", [])]
        for message_id in ids:
            if message_id in self.fetched:
                continue
            message = (
                self.service.users()
                .messages()
                .get(userId="me", id=message_id, format="full")
                .execute()
            )
            record = message_to_record(message)
            email_input = triage.record_to_input(record, message_id)
            self.fetched[message_id] = {
                "id": hashlib.sha256(f"gmail:{message_id}".encode()).hexdigest()[:16],
                "source": "Gmail",
                "input": email_input,
                "links": email_input["email"]["links"],
                "attachments": email_input["email"]["attachments"],
            }
        return [self.fetched[i] for i in ids]
