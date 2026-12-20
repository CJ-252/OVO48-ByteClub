"""Set up (or change) the Gmail connection. Run: py email-agent\\connect_gmail.py

First run asks for your first and last name (used to sign your reply drafts),
then opens the Google consent page. Credentials come from .env
(GMAIL_CLIENT_ID / GMAIL_CLIENT_SECRET) or email-agent/gmail/credentials.json.
"""

from __future__ import annotations

import argparse
import os
import sys

import app
import envfile
import gmail_source


def ask_name() -> None:
    """Ask for the creator's name once; it is saved in .env."""
    for key, label in (("FIRST_NAME", "First name"), ("LAST_NAME", "Last name")):
        if os.environ.get(key):
            continue
        value = ""
        while not value:
            value = input(f"{label}: ").strip()
        envfile.set_values({key: value})


def connect(read_only: bool = False, switch: bool = False) -> str | None:
    """Ask for a name if needed, connect Gmail, and return the account address."""
    envfile.load_env()
    if switch:
        gmail_source.forget_login()
    print("Setting up: your name signs the reply drafts, then you connect your Gmail.")
    ask_name()
    print("Connect email: your browser will open to sign in to Google...")
    source = gmail_source.GmailSource(max_messages=1, allow_send=not read_only)
    address = source.account_email()
    mode = "read only" if read_only else "read and send replies"
    print(f"Connected to {address} ({mode}).")
    return address


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--read-only", action="store_true", help="Do not request permission to send.")
    parser.add_argument("--switch", action="store_true", help="Forget the saved login and pick another account.")
    args = parser.parse_args()
    try:
        connect(args.read_only, args.switch)
    except app.AgentError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - Google/network errors
        print(f"Could not connect: {error}", file=sys.stderr)
        return 1
    print("Start the inbox with: py email-agent\\web_app.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
