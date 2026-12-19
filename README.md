# OVO48-ByteClub
Track 1 - 5 minute 

## Email triage agent prototype

The provider-neutral starter prompt and structured result contract are in [`email-agent/`](./email-agent/):

- [`instructions.md`](./email-agent/instructions.md) defines the classification, extraction, and review-only reply behavior.
- [`input.schema.json`](./email-agent/input.schema.json) defines the email and recipient-preference input.
- [`output.schema.json`](./email-agent/output.schema.json) defines the JSON response shape.

The prototype does not connect to a mailbox, run a model, or send messages. Supply the email and any available sender-authentication metadata as input to a model using these instructions and schema. Replies are drafts only. For marketing email, configure the recipient's preferences before treating it as acceptable or spam; otherwise the agent should use `unsure`.
