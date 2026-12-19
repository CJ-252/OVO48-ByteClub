# OVO48-ByteClub
Track 1 - Reply in 5 minutes: Classify incoming brand email, extract deal details and draft a reply.


Synthetic datasets creator 01, 02, and 03 authored by Cindy(xcindyyyx). 

Mixed dataset authored by Cheyenne(CJ-252). 

# Build Process 

Used VS-Code with Copilot to aid in build. Started by building the example datasets, then building the agent that classifies them and the rules it follows. The added the feature to draft replies to any email marked as "legit". It currently only classifies emails from the sample data and does not connect to an actual email for privacy purposes. 

## Email triage agent

The local command-line app in [`email-agent/`](./email-agent/) uses Ollama and `qwen2.5:7b` by default. It classifies email you provide, returns a summary and `important_details`, and may prepare a reply draft for review. It does **not** connect to or monitor a mailbox and never sends email.

Each model request includes four reviewed examples from [`few_shot_examples.json`](./email-agent/few_shot_examples.json) as prompt demonstrations. These help guide classification and reply formatting but do not fine-tune the model or change its weights. The mixed review set is separate from those demonstrations, so it can be used to evaluate the model on examples it was not shown.

### Requirements and setup (Windows PowerShell)

- Install Ollama and Python 3.10 or later.
- From the repository root, download the default model and install the app dependency:

  ```powershell
  ollama pull qwen2.5:7b
  py -m pip install -r email-agent\requirements.txt
  ```

- Start the Ollama desktop app/service. Confirm `ollama list` shows `qwen2.5:7b`.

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

The evaluation datasets measure the prompt; they do not train or fine-tune Qwen. Keep new prompt examples separate from evaluation emails to avoid scoring examples already shown to the model. The small default model can still misclassify messages or return malformed output, so treat results as experimental and review every classification and draft.
