# OVO48-ByteClub
Track 1 - 5 minute 

## Email triage agent

The local command-line app is in [`email-agent/`](./email-agent/). It uses Ollama with `qwen2.5:0.5b` by default, classifies an email, extracts useful details, and prints a draft for review. It does not connect to a mailbox or send messages.

### Run locally on Windows

1. Install Ollama, then download the model:

   ```powershell
   ollama pull qwen2.5:0.5b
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

Add `--limit 1` to sample one email from each dataset. To evaluate all records in a specific dataset, use `--dataset email-agent\creator_02_scam.json` (and substitute the other dataset names as needed). Add `--validate-only` to check sample data without running the model. Results include each model prediction, expected dataset label, and a confusion matrix. `scam` is compared as `spam` to match the app's three labels. Dataset annotations such as labels, categories, and red flags are kept out of the model input. These examples exercise and evaluate the prompt; they do not train or fine-tune the Qwen model. Marketing preferences are unknown for the sample emails, so promotional messages may appropriately be classified as `unsure`.

For a balanced review set with `legit`, `spam`/scam, and `unsure` labels, run:

```powershell
py email-agent\app.py --dataset email-agent\creator_mixed_review.json
```

This curated 12-email set has three `legit`, six `spam`/scam, and three `unsure` examples. The `unsure` cases include plausible outreach with missing sender-authentication evidence and promotional mail without known recipient preferences. The review reasons and source-example IDs are metadata only; they are not sent to the model.
