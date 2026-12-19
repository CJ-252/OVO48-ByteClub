"""Gmail connection for the local inbox.

Uses Google's OAuth "installed app" flow. Reading uses the read-only scope;
sending replies (only on an explicit click in the UI) uses the send-only scope,
which cannot read, delete, or modify mail. The token stays on this computer.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import threading
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from pathlib import Path
from typing import Any

import app
import triage


SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_DIR = app.AGENT_DIR / "gmail"
CREDENTIALS_PATH = GMAIL_DIR / "credentials.json"
TOKEN_PATH = GMAIL_DIR / "token.json"
# Raster formats only: SVG can carry scripts, so it is never shown.
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
MAX_IMAGES = 12
MAX_IMAGE_BYTES = 10_000_000
MAX_BODY_CHARS = 16000  # about 4k tokens; fits the model's 8k context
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


# Invisible characters marketing emails use as hidden preview-text padding.
INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u2028-\u202f\u205f-\u2064\u3164\ufeff\uffa0]")


def clean_text(text: str) -> str:
    """Decode leftover HTML entities (even double-escaped) and drop invisible padding."""
    for _ in range(2):
        text = html.unescape(text)
    text = INVISIBLE.sub("", text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style).*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", markup)
    return clean_text(re.sub(r"<[^>]+>", " ", markup))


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
    body = clean_text("\n".join(plain)) or "\n".join(_html_to_text(m) for m in markup)
    for url in URL_PATTERN.findall(body):
        links.setdefault(url, None)
    link_list = [{"display_text": text, "actual_url": url} for url, text in links.items()]
    return body[:MAX_BODY_CHARS], link_list[:25]


def remote_image_urls(payload: dict[str, Any]) -> list[str]:
    """http(s) images the HTML body would load from the web (not 1-pixel trackers)."""
    urls: list[str] = []
    for part in _walk_parts(payload):
        data = (part.get("body") or {}).get("data")
        if data and part.get("mimeType") == "text/html" and not part.get("filename"):
            for tag in re.findall(r"(?is)<img\b[^>]*>", _decode(data)):
                match = re.search(r'(?is)\bsrc\s*=\s*["\']?(https?://[^"\'\s>]+)', tag)
                size = re.search(r'(?is)\b(?:width|height)\s*=\s*["\']?(\d+)', tag)
                if match and not (size and int(size.group(1)) <= 2):
                    url = html.unescape(match.group(1))
                    if url not in urls:
                        urls.append(url)
    return urls[:MAX_IMAGES]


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
    images = []
    for part in _walk_parts(payload):
        body_info = part.get("body") or {}
        if part.get("mimeType") in IMAGE_TYPES and (
            body_info.get("attachmentId") or body_info.get("data")
        ):
            if body_info.get("size", 0) <= MAX_IMAGE_BYTES and len(images) < MAX_IMAGES:
                images.append(
                    {
                        "index": len(images),
                        "filename": part.get("filename") or f"image-{len(images) + 1}",
                        "mime": part["mimeType"],
                        "attachment_id": body_info.get("attachmentId"),
                        "data": body_info.get("data"),
                    }
                )
    return {
        "images": images,
        "remote_images": remote_image_urls(payload),
        "date_ms": int(message["internalDate"]) if str(message.get("internalDate", "")).isdigit() else None,
        "thread_id": message.get("threadId"),
        "message_id_header": _header(headers, "Message-ID"),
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

    def __init__(
        self, max_messages: int = 100, query: str = "in:inbox", allow_send: bool = True
    ) -> None:
        self.max_messages = max_messages
        self.query = query
        self.allow_send = allow_send
        self.service = self._connect(SCOPES + ([SEND_SCOPE] if allow_send else []))
        self.fetched: dict[str, dict[str, Any]] = {}
        self._address: str | None = None
        # The Google client (httplib2) is not thread-safe; one request at a time.
        self._lock = threading.RLock()

    def _account_email(self) -> str | None:
        if self._address is None:
            try:
                self._address = self.service.users().getProfile(userId="me").execute()["emailAddress"]
            except Exception:  # noqa: BLE001 - shown as unknown
                return None
        return self._address

    @staticmethod
    def _connect(scopes: list[str]) -> Any:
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
            granted = set(json.loads(TOKEN_PATH.read_text(encoding="utf-8")).get("scopes") or [])
            # A token saved before sending was enabled needs a fresh consent.
            if set(scopes) <= granted:
                credentials = Credentials.from_authorized_user_file(str(TOKEN_PATH), scopes)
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
                        scopes,
                    )
                elif CREDENTIALS_PATH.exists():
                    flow = InstalledAppFlow.from_client_secrets_file(
                        str(CREDENTIALS_PATH), scopes
                    )
                else:
                    raise app.AgentError(
                        "Gmail is not set up: put GMAIL_CLIENT_ID and "
                        "GMAIL_CLIENT_SECRET in .env (see .env.example) or save "
                        f"{CREDENTIALS_PATH}."
                    )
                credentials = flow.run_local_server(port=0, prompt="select_account consent")
            TOKEN_PATH.write_text(credentials.to_json(), encoding="utf-8")
        return build("gmail", "v1", credentials=credentials, cache_discovery=False)

    def _emails(self) -> list[dict[str, Any]]:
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
                "images": record["images"],
                "remote_images": record["remote_images"],
                "date_ms": record["date_ms"],
                "gmail": {
                    "message_id": message_id,
                    "thread_id": record["thread_id"],
                    "message_id_header": record["message_id_header"],
                },
            }
        return [self.fetched[i] for i in ids]

    def _send_reply(self, email: dict[str, Any], to: str, subject: str, body: str) -> None:
        """Send a threaded reply. Only called after an explicit click in the UI."""
        if not self.allow_send:
            raise app.AgentError("Sending is disabled (read-only mode).")
        meta = email["gmail"]
        message = EmailMessage()
        message["To"] = to
        message["Subject"] = subject
        if meta.get("message_id_header"):
            message["In-Reply-To"] = meta["message_id_header"]
            message["References"] = meta["message_id_header"]
        message.set_content(body)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        request_body: dict[str, Any] = {"raw": raw}
        if meta.get("thread_id"):
            request_body["threadId"] = meta["thread_id"]
        try:
            self.service.users().messages().send(userId="me", body=request_body).execute()
        except Exception as error:  # noqa: BLE001 - API/network failures
            raise app.AgentError(f"Gmail could not send the message: {error}") from error

    def _fetch_image(self, email: dict[str, Any], index: int) -> tuple[bytes, str]:
        """Download one embedded or attached image of a message (bytes, mime type)."""
        try:
            image = email["images"][index]
        except (IndexError, TypeError, KeyError) as error:
            raise app.AgentError("No such image.") from error
        data = image["data"]
        if not data:
            try:
                data = (
                    self.service.users()
                    .messages()
                    .attachments()
                    .get(userId="me", messageId=email["gmail"]["message_id"], id=image["attachment_id"])
                    .execute()["data"]
                )
            except Exception as error:  # noqa: BLE001 - API/network failures
                raise app.AgentError(f"Could not load the image: {error}") from error
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)), image["mime"]


def _locked(name: str):
    inner = getattr(GmailSource, f"_{name}")

    def method(self, *args, **kwargs):
        with self._lock:
            return inner(self, *args, **kwargs)

    method.__name__ = name
    method.__doc__ = inner.__doc__
    return method


for _name in ("account_email", "emails", "send_reply", "fetch_image"):
    setattr(GmailSource, _name, _locked(_name))


def forget_login() -> None:
    """Delete the saved Google login so the next connection asks again."""
    TOKEN_PATH.unlink(missing_ok=True)
