# Gmail only sends mail, to pass Google verification

Status: accepted on 2026-12-03. Supersedes ADR 0002 and ADR 0003. Spec: Jira VC-15.

The Google OAuth app is in production, but Google has not verified it. An unverified app shows the "Google has not verified this app" warning. It also has a cap of 100 users. The cap counts each account that grants a sensitive or restricted scope over the life of the project. The cap does not reset, so the course uses it up in one or two terms.

Google verification reviews each requested scope. `gmail.readonly`, `gmail.compose`, and `gmail.modify` are restricted scopes. An app that requests a restricted scope must also pass a CASA third-party security assessment. CASA costs money, takes weeks, and the app must pass it again each year. That cost is too high for a classroom. The course uses Gmail only to send mail. No lesson asks the agent to read mail.

## Decision

- **Scopes.** Google connect requests `openid`, `email`, `profile`, `calendar`, `tasks`, and `gmail.send`. `gmail.send` is a sensitive scope, not a restricted scope. Verification then needs no CASA.
- **One Gmail tool.** `gmail_send_email` stays, with the same name, arguments, and result. It still needs `confirm=true`. The server removes nine Gmail tools: search, thread summary, draft, label list, label changes, label deletion, mark read, mark unread, and trash. Their code stays in git history.
- **Send needs `gmail.send`.** A grant without `gmail.send` gets `missing_scopes` with a `connect_url`. `gmail.compose` is not a fallback. An old grant must connect again. The existing upsert replaces the old grant, so the server no longer holds a scope to read mail.
- **No data change.** The stored grants keep the same schema. No data migration is necessary.
- **Policy.** The `/privacy` page says that the app sends mail when the user asks and agrees, and that it does not read mail. The page and the requested scopes agree, so a Google reviewer can approve the app.

## Considered Options

- **Keep read access to mail and pass CASA**: rejected. CASA is paid, slow, and yearly.
- **Stay unverified**: rejected. The 100-user cap ends the course after one or two terms, and students stop at the warning screen.
- **A second Google project that reads mail, for testing only**: out of scope now. It stays possible later, with the removed code from git history.

## Consequences

- An agent cannot read, search, draft, label, mark, or trash mail. A flow such as "schedule an event, then send mail to tell people" still works.
- Do not add a restricted Gmail scope back without a plan for CASA. A restricted scope makes verification need CASA again.
- `GLOSSARY.md` no longer has the terms Message, Thread, User Label, User Label deletion, System Label, Unread, and Trash.
