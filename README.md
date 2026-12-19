# OVO48-ByteClub
Track 1 - Reply in 5 minutes: Classify incoming brand email, extract deal details and draft a reply.


Synthetic datasets creator 01, 02, and 03 authored by Cindy(xcindyyyx). 

Mixed dataset authored by Cheyenne(CJ-252). 

# Build Process 

Used VS-Code with Copilot to aid in build. Started by building the example datasets, then building the agent that classifies them and the rules it follows. The added the feature to draft replies to any email marked as "legit". It currently only classifies emails from the sample data and does not connect to an actual email for privacy purposes. 

## Email triage agent

The local command-line app is in [`email-agent/`](./email-agent/). It uses Ollama with `llama3:8b` by default, classifies an email, extracts useful details, and prints a draft for review. It does not connect to a mailbox or send messages.

Each model request includes four reviewed examples from [`few_shot_examples.json`](./email-agent/few_shot_examples.json) as prompt demonstrations. These help guide classification and reply formatting but do not fine-tune the model or change its weights. The mixed review set is separate from those demonstrations, so it can be used to evaluate the model on examples it was not shown.

### Requirements and setup (Windows PowerShell)

- Install Ollama and Python 3.10 or later, then from the repository root:

  ```powershell
  ollama pull llama3:8b
  py -m pip install -r email-agent\requirements.txt
  ```

- Start the Ollama desktop app/service. Confirm `ollama list` shows `llama3:8b`.

### Classify one email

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

### Evaluate the sample datasets

Run six examples—two from each of the original 12-message datasets:

```powershell
py email-agent\app.py --samples
```

Use `--limit 1` with `--samples` for one example from each source dataset. To evaluate a whole dataset, use `--dataset` with one of:

```powershell
py email-agent\app.py --dataset email-agent\creator_01_legitimate.json
py email-agent\app.py --dataset email-agent\creator_02_scam.json
py email-agent\app.py --dataset email-agent\creator_03_spam.json
py email-agent\app.py --dataset email-agent\creator_mixed_review.json
```

Add `--limit 2` to `--dataset` to evaluate only its first two records, or add `--validate-only` to validate the dataset without model inference. Results show `classified_as` beside `expected_label`, per-record correctness, a confusion matrix, and per-label precision/recall/F1 metrics. Model failures appear as errors and are not counted as predictions. Dataset labels, source IDs, and review reasons are not sent to the model. In the mixed set, `scam` cases use the app's `spam` label; its current label mix is 3 legit, 6 spam/scam, and 3 unsure.

The evaluation datasets measure the prompt; they do not train or fine-tune the model. Keep new prompt examples separate from evaluation emails to avoid scoring examples already shown to the model. The small default model can still misclassify messages or return malformed output, so treat results as experimental and review every classification and draft.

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
