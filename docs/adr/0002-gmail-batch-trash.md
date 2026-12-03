# Gmail trash batches under one confirm; other deletes stay single

Status: superseded by [ADR 0006](0006-gmail-only-sends-mail.md) on 2026-12-03. The Gmail tools that this ADR describes are removed. Keep this ADR as a record. Do not follow it.

Calendar and Tasks still delete one id per confirm. Gmail trash takes `message_ids` (max 25) and one `confirm=true` covers the set, because inbox triage is "search then act on the result list." That is a breaking change: `message_id` is gone. Partial failures are returned per id; they are not rolled back.
