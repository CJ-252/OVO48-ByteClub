"""Windows: run the email scan every day at 6:00 AM, even if the page is closed.

  py email-agent\\schedule_daily.py            create the daily 6 AM task
  py email-agent\\schedule_daily.py --remove   delete it

The task runs `web_app.py --scan-once`: it reads your newest Gmail emails, sorts
them with the local model, saves the results, and exits. Your computer must be
on (Ollama running) at 6 AM; if it was off, Windows runs the task when it
next starts.
"""

from __future__ import annotations

import argparse
import subprocess
import sys

import app

TASK_NAME = "CreatorInboxDailyScan"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--remove", action="store_true", help="Delete the scheduled task.")
    parser.add_argument("--time", default="06:00", help="Time of day, 24-hour HH:MM (default 06:00).")
    args = parser.parse_args()
    if sys.platform != "win32":
        print("This script uses Windows Task Scheduler. On macOS/Linux use cron:\n"
              f"  0 6 * * * {sys.executable} {app.AGENT_DIR / 'web_app.py'} --scan-once")
        return 1
    if args.remove:
        command = ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
    else:
        run = f'"{sys.executable}" "{app.AGENT_DIR / "web_app.py"}" --scan-once'
        command = ["schtasks", "/Create", "/TN", TASK_NAME, "/SC", "DAILY", "/ST", args.time,
                   "/TR", run, "/F"]
    result = subprocess.run(command)
    if result.returncode == 0 and not args.remove:
        print(f"Scheduled: the scan runs daily at {args.time}. Remove it with --remove.")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
