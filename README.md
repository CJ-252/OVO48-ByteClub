# OVO48-ByteClub
Track 1 - 5 minute 

## Email triage agent

The local command-line app is in [`email-agent/`](./email-agent/). It uses Ollama with `llama3:8b` by default, classifies an email, extracts useful details, and prints a draft for review. It does not connect to a mailbox or send messages.

### Run locally on Windows

1. Install Ollama, then download the model:

   ```powershell
   ollama pull llama3:8b
   ```

2. Install the Python dependency:

   ```powershell
   py -m pip install -r email-agent\requirements.txt
   ```

3. Copy and edit [`example-input.json`](./email-agent/example-input.json), including sender-authentication results when available and your `recipient_context` if you want a reply draft.

4. Run the app:

   ```powershell
   py email-agent\app.py --input email-agent\example-input.json
   ```

Use `--validate-only` to check an input file without calling Ollama. You can also pass `--input -` to read JSON from standard input. The app only connects to a loopback Ollama URL, validates model output against [`output.schema.json`](./email-agent/output.schema.json), retries once if the response is malformed, and rejects drafts for `spam` or `unsure` classifications.

### Try the labeled sample datasets

The three sample datasets contain 12 legitimate creator/business emails, 12 creator-related scams, and 12 spam emails. Run a small six-email sample (two from each dataset) with:

```powershell
py email-agent\app.py --samples
```

Add `--limit 1` to sample one email from each dataset. To evaluate all records in a specific dataset, use `--dataset email-agent\creator_02_scam.json` (and substitute the other dataset names as needed). Add `--validate-only` to check sample data without running the model. Results include each model prediction, expected dataset label, and a confusion matrix. `scam` is compared as `spam` to match the app's three labels. Dataset annotations such as labels, categories, and red flags are kept out of the model input. These examples exercise and evaluate the prompt; they do not train or fine-tune the base model. Marketing preferences are unknown for the sample emails, so promotional messages may appropriately be classified as `unsure`.

### Run the inbox in the browser

```powershell
py email-agent\web_app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). There is nothing to paste or click to start: the server parses every email it finds and a background worker sorts each one with local Ollama (`llama3:8b`). The home page shows three columns: **Brand Deals**, **Phishing** and **Spam** (genuine non-deal mail, such as receipts, sits in a collapsed "Other" section). Each card shows the brand and the offer. Click a card to see a reply draft (brand deals only) at the top, the reasons for the sort, and, scrolling down, the original email. Drafts are never sent, and links are shown as text, not clickable.

- Emails come from `email-agent/inbox/` (drop in `.json` files in the sample-data format; new files are picked up within seconds) plus the bundled sample data. Use `--no-samples` to load only your own inbox.
- Results are cached in `email-agent/.cache/`, so a restart does not re-run the model. The first pass over the 72 sample emails takes a few minutes.
- If Ollama is down, the page says so and retries.
- Option: `--model`, `--port`, `--inbox DIR`, `--classifier-model NAME`. The fine-tuned classifier `llama3:8b-email-classifier` is used automatically when it is installed.

### Keep personal settings in `.env`

Copy [`.env.example`](./.env.example) to `.env` in the repository root and fill it in. `.env` is git-ignored, so your Gmail client ID/secret, Hugging Face token and settings stay out of git. Real environment variables take precedence over the file.

### Connect Gmail (read-only)

The inbox can read your real Gmail instead of the samples. It requests only the `gmail.readonly` scope, so it cannot send, delete or change mail; email text goes to local Ollama only.

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable the **Gmail API**.
2. Under *APIs & Services > OAuth consent screen*, set up an External app in Testing mode and add your Gmail address as a test user.
3. Under *Credentials*, create an **OAuth client ID** of type **Desktop app**, download the JSON, and either copy its `client_id` and `client_secret` into `.env` as `GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET`, or save it as `email-agent/gmail/credentials.json`.
4. Install dependencies and start the app:

   ```powershell
   py -m pip install -r email-agent\requirements.txt
   py email-agent\web_app.py --gmail
   ```

   Your browser opens once for consent; the token is saved to `email-agent/gmail/token.json` (git-ignored). The newest 50 inbox messages are fetched (`--gmail-max`, `--gmail-query` to change) and new mail is picked up every minute. `--gmail` replaces the sample emails. After the first consent, plain `py email-agent\\web_app.py` reconnects automatically (use `--no-gmail` for the samples).

### Train and test the classifier (70/30 split)

The 72 labeled emails are split 70% train / 30% test (stratified by category, fixed seed), so the 22 test emails are never trained on. Score any Ollama model on them:

```powershell
py email-agent\evaluate_classifier.py --model llama3:8b
```

Plain `llama3:8b` scores 18/22 (82%) there. Real training uses `finetune_classifier.py` (needs WSL with Python 3.11/3.12, an NVIDIA GPU with 8+ GiB free, and Hugging Face access to Meta's Llama 3 weights). It trains on the 70%, prints held-out accuracy, and has not yet been run. To train, in WSL: `pip install -r email-agent/training-requirements.txt`, `hf auth login`, `python email-agent/finetune_classifier.py`, then in PowerShell `cd email-agent; ollama create llama3:8b-email-classifier -f Modelfile`. Keep the trained model only if it beats the baseline. With 22 test emails, one email is about 4.5 points, so small differences are noise.

### Tuning the classifier

Ollama cannot train model weights. `py email-agent\build_classifier.py` builds `llama3:8b-email-classifier` from the installed `llama3:8b` by baking labeled sample emails into the model as examples (`--per-category N`). The web app uses that model automatically if it is installed.

Measured on the 72 sample emails (tested on the examples not in the prompt), this did **not** beat plain `llama3:8b`: 3 examples per category tied it (52/60), 6 per category was worse (39/48 vs 42/48). So it is not installed by default; the inbox uses `llama3:8b` alone (about 88% on the samples).

Real weight training (QLoRA) is still available in `finetune_classifier.py`. It needs WSL, an NVIDIA GPU, and Hugging Face access to Meta's Llama 3 weights, and it has not been run.
