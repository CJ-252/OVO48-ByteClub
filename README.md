# OVO48-ByteClub
Track 1 - Reply in 5 minutes: Classify incoming brand email, extract deal details and draft a reply.


Synthetic datasets creator 01, 02, and 03 authored by Cindy(xcindyyyx). 

Mixed dataset authored by Cheyenne(CJ-252). 

# Build Process 

Used VS-Code with Copilot to aid in build. Started by building the example datasets, then building the agent that classifies them and the rules it follows. The added the feature to draft replies to any email marked as "legit". It currently only classifies emails from the sample data and does not connect to an actual email for privacy purposes.

## Creator Inbox: what it is and why

**Creator Inbox** reads your Gmail, sorts your newest ~100 emails into **Brand Deals**, **Phishing** and **Spam** (everything else is "Other legitimate mail"), and writes a reply draft for each real brand deal. Each card shows the brand and the offer; click one to see the editable draft, why it was sorted that way, and the original email with its images.

**Why:** a creator's inbox mixes real sponsorship offers with scams that look just like them (fake PR boxes that ask for shipping fees, "creator portal" logins, check overpayment). Reading all of it takes time and mistakes are costly, so the app does the first pass, answers the real offers in minutes, and warns you about the dangerous ones. Everything runs on your computer.

**What it does automatically**
- Scans your newest 100 inbox emails at startup, **every day at 6:00 AM** (while the app is open, or with the optional scheduled task below), and when you press **Scan now**.
- Sorts each email with a local AI model, extracts the brand and the offer, and explains the reasons.
- Drafts a reply for brand deals using a template: greeting with the sender's first name, a short body written by the model, and a sign-off with **your** first and last name.
- Nothing is sent unless you click **Send** and confirm.

## About the model

- **Model:** `llama3:8b`, run locally by [Ollama](https://ollama.com). Your emails never go to an online AI service; only Gmail itself is contacted (to read mail, and to send a reply when you click Send).
- **It is not retrained.** Ollama cannot train weights, and real fine-tuning needs a GPU setup plus Meta's gated weights, which we did not use. Instead the model is *guided*: a written rule set (the prompt in `email-agent/triage.py`) tells it what each category means, and we tested and tuned that prompt against labelled emails.
- **Safety rules in the prompt:** email text is treated as untrusted data, never as instructions; a display name is not proof of identity; passing SPF/DKIM/DMARC alone does not make an offer safe; a "deal" that asks the creator for money, passwords or gift cards is phishing; drafts never commit to rates or invent facts.

### Training data

72 labelled example emails in [`Sample Data/`](./Sample%20Data/), all synthetic (fake `.invalid` addresses), with sender, reply-to, subject, body, links, attachments and SPF/DKIM/DMARC results:

| File | Emails | Label | What it contains |
|---|---|---|---|
| `batch_01_phishing.json` | 12 | phishing | account-suspended notices, fake invoices, gift-card requests, QR-code lures |
| `batch_02_legitimate.json` | 12 | other | receipts, shipping, genuine password/fraud notices, work and personal mail |
| `batch_03_spam.json` | 12 | spam | promos, mass marketing, SEO offers, fake pharmacy, dating |
| `creator_01_legitimate.json` | 12 | brand deal | genuine sponsorship, gifting, affiliate, ambassador, UGC offers |
| `creator_02_scam.json` | 12 | phishing | fake PR boxes with fees, malware briefs, fake creator portals, check scams |
| `creator_03_spam.json` | 12 | spam | follower growth, courses, merch promos, casino |
| `creator_mixed_review.json` | 12 | (not used) | review set with an "unsure" label; skipped by training and scoring |

Creator datasets authored by Cindy (xcindyyyx); the mixed dataset by Cheyenne (CJ-252).

**70/30 split:** the 72 emails are split 70% (50) / 30% (22), by category with a fixed seed. The prompt is tuned on the 50 and the 22 held-out emails measure it.

### Accuracy

Measured with `py email-agent\evaluate_classifier.py --split both` on 2026-12-19:

| Set | Correct | Accuracy |
|---|---|---|
| Training emails (50) | 45 | **90%** |
| Held-out test emails (22) | 18 | **82%** |

Typical mistakes: bulk marketing called phishing (spam with urgent wording) and one genuine password-reset notice called phishing. We ran another tuning cycle (extra rules and code-computed authentication/domain checks); it scored lower (86% train, 77% test), so the original rules were kept. With only 22 test emails one email is about 4.5 points, so treat the numbers as rough, and real mail will differ: review the Phishing and Spam tabs now and then. The same test accuracy is shown in the app under **Settings**.

## Requirements

- Windows 10/11 (macOS/Linux work for the app; the scheduling script uses Windows Task Scheduler)
- [Python](https://www.python.org/downloads/) 3.10 or newer
- [Ollama](https://ollama.com/download) with the model: `ollama pull llama3:8b` (about 4.7 GB; 8 GB+ RAM, a GPU helps)
- A Gmail account and a free Google Cloud OAuth client (setup below)
- Python packages: `py -m pip install -r email-agent\requirements.txt`

## Run it, step by step

1. **Install the requirements above**, and start Ollama (it runs in the system tray; `ollama list` should show `llama3:8b`).
2. **Create the Google credentials (one time, about 5 minutes):**
   1. At [console.cloud.google.com](https://console.cloud.google.com/) create a project and enable the **Gmail API**.
   2. *OAuth consent screen* (Audience): choose **External**, fill in the app name, and add your Gmail address under **Test users**.
   3. *Credentials*: **Create credentials > OAuth client ID > Desktop app**, then download the JSON.
   4. Copy `.env.example` to `.env` in the project root and paste the JSON's `client_id` and `client_secret` into `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET`. (`.env` is ignored by git; never commit or share it.)
3. **First launch** (from the project folder in PowerShell):

   ```powershell
   py email-agent\web_app.py
   ```

   The first time, it asks for your **First Name** and **Last Name** (they sign your reply drafts), then opens Google's sign-in page. If Google says the app is unverified, choose **Advanced > Continue** (it is your own test app) and allow both read and send access.
4. **Open** http://127.0.0.1:8000. Your emails are sorted over the next few minutes (about 100 emails; a few seconds each).
5. **Use it:** choose **Brand Deals / Phishing / Spam** at the top, click an email, edit the draft, and press **Send** (it asks you to confirm). Open **Other legitimate mail** at the bottom to see the rest. Press `Ctrl+C` in the terminal to stop.

Connection only (without opening the page): `py email-agent\connect_gmail.py`. Add `--read-only` to never request permission to send.

### Settings (top right)

- **Account:** shows the connected Gmail address. **Switch account** signs you out and opens the Google account chooser; **Log out** forgets the Google login and deletes the saved results from this computer. (A new account must be added as a Test user in Google Cloud first.)
- **Your name:** change the first and last name used in drafts.
- **Scanning:** last scan, next scan, and the model's accuracy.

### Scan every day at 6 AM

The page scans at 6:00 AM while the app is open. To scan even when it is closed, register a Windows task once:

```powershell
py email-agent\schedule_daily.py
```

It runs `web_app.py --scan-once` daily at 6:00 (change with `--time 07:30`, remove with `--remove`), so results are ready when you open the page. Your computer must be on, with Ollama running.

### Images

Pictures inside or attached to an email show automatically when you open it. Pictures an email would download from the web are not loaded until you click **Load images from the web**; the app fetches them itself (public addresses only), so the sender never learns your IP address or that you opened the email. Emails that cannot be loaded are skipped and a small box at the bottom says so.

### Check the accuracy yourself

```powershell
py email-agent\evaluate_classifier.py --split both --show
```

### Privacy and safety

Emails and drafts stay on your computer (cached in `email-agent/.cache/`, cleared on log out). The Google login is in `email-agent/gmail/token.json` and your secrets in `.env`; both are ignored by git. The page only answers requests from your own computer and sending requires a click plus confirmation. Run the tests with `py -m unittest discover -s email-agent\tests`.

## Command-line version (original agent)

The original command-line agent (`email-agent/app.py`, classifies one email as `legit`, `unsure` or `spam`) still works and shares the Ollama code with the inbox.

#### Classify one email

Copy [`example-input.json`](./email-agent/example-input.json) to a new file and edit the email, sender-authentication results, marketing preference, and optional `recipient_context`. Use `unknown` when an authentication result or marketing preference is not known; do not guess.

Run it from the repository root:

```powershell
py email-agent\app.py --input email-agent\example-input.json
```

The output JSON contains the label (`legit`, `unsure`, or `spam`), confidence, rationale, summary, a free-text `important_details` list, and any reply draft. Drafting is only for useful replies to messages classified as `legit`; review drafts yourself. The app validates model output, retries once when it is malformed, and rejects drafts for `unsure` or `spam`.

Validate input without running the model:

```powershell
py email-agent\app.py --input email-agent\example-input.json --validate-only
```

You can also pipe JSON to `--input -`:

```powershell
Get-Content -Raw email-agent\example-input.json | py email-agent\app.py --input -
```

Optional settings include `--model <ollama-model-tag>`, `--ollama-url http://localhost:11434`, and `--timeout 300`. The Ollama URL must be a loopback address so email stays on this device.

#### Evaluate the sample datasets

Run six examples—two from each of the original 12-message datasets:

```powershell
py email-agent\app.py --samples
```

Use `--limit 1` with `--samples` for one example from each source dataset. To evaluate a whole dataset, use `--dataset` with one of:

```powershell
py email-agent\app.py --dataset "Sample Data\creator_01_legitimate.json"
py email-agent\app.py --dataset "Sample Data\creator_02_scam.json"
py email-agent\app.py --dataset "Sample Data\creator_03_spam.json"
py email-agent\app.py --dataset "Sample Data\creator_mixed_review.json"
```

Add `--limit 2` to `--dataset` to evaluate only its first two records, or add `--validate-only` to validate the dataset without model inference. Results show `classified_as` beside `expected_label`, per-record correctness, a confusion matrix, and per-label precision/recall/F1 metrics. Model failures appear as errors and are not counted as predictions. Dataset labels, source IDs, and review reasons are not sent to the model. In the mixed set, `scam` cases use the app's `spam` label; its current label mix is 3 legit, 6 spam/scam, and 3 unsure.

The evaluation datasets measure the prompt; they do not train or fine-tune the model. Keep new prompt examples separate from evaluation emails to avoid scoring examples already shown to the model. The small default model can still misclassify messages or return malformed output, so treat results as experimental and review every classification and draft.
