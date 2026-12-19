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

Use `--validate-only` to check an input file without calling Ollama. You can also pass `--input -` to read JSON from standard input. The app only connects to a loopback Ollama URL, validates model output against [`output.schema.json`](./email-agent/output.schema.json), and rejects drafts for `spam` or `unsure` classifications.
