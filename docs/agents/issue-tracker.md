# Issue tracker: Jira

Issues and specs for this repo live in a Jira project. Use the [`jira`](https://github.com/ankitpokhrel/jira-cli) CLI for all operations. The code and pull requests stay on GitHub.

## Project settings

- **Project**: the default project of the user's `jira init`. Each user has their own site and project, so this doc names neither. Run every command without `-p`, and it uses that project. In this doc, `<KEY>` is that project's key: the prefix of every issue key, such as `<KEY>-123`. To read it, run `sed -n '/^project:/,/^[a-z]/s/^ *key: //p' "${JIRA_CONFIG_FILE:-$HOME/.config/.jira/.config.yml}"`.
- **Repo label for this repo**: `vans-mcp-server`, the full name from the Home Repo's `AGENTS.md` repo list.
- **Issue type for a spec**: `Story`
- **Issue type for a ticket under a spec**: `Subtask`
- **Issue type for a standalone issue**: `Task`. A bug report, a request, and a wayfinder ticket use this type.
- **Issue type for a wayfinder map**: `Epic`
- **Statuses**: `To Do` → `In Progress` → `In Review` → `Done`, also the board's four columns. Jira changes a status by a workflow transition, so use these exact names.
- **Won't-fix resolution**: `Won't Do`

The user runs `jira init` and holds the API token (`JIRA_API_TOKEN`). Ask the user when authentication fails; leave the token alone.

## Hierarchy

The issue types form three levels, the same as Jira's own:

```
Epic             wayfinder map
 ├─ Task         wayfinder ticket (a decision), all at one level
 └─ Story        spec, from /to-spec
     └─ Subtask  ticket, from /to-tickets
```

- A spec that comes from a wayfinder map is a child of that map's `Epic`. Any other spec is a `Story` with no parent.
- A ticket from `/to-tickets` is always a `Subtask` of its spec. Jira refuses any other type under a `Story`.
- Every other issue is a `Task` with no parent.
- The board is a Kanban board with no sprints and no backlog. A new spec and its tickets start in `To Do` and show on the board at once.

## Repo labels

One Jira project holds the issues of many repos, so each issue names the repos it changes. The repo name is the full name from the Home Repo's `AGENTS.md` repo list, such as `vans_coding_router` or `VansPod`.

- **Ticket** (`Subtask`) and **standalone issue** (`Task`): add one label with the name of the repo that the work changes, and start the body with `**Repo: <repo>.**`. This is the repo where the code changes, not the repo where the session runs.
- **Spec** (`Story`): add one label for each repo that its tickets change.
- **Wayfinder map and tickets**: no repo label. They carry only `wayfinder:` labels.
- The summary has no repo prefix; the label shows on the board card.

## Ticket lifecycle

The agents move each ticket (`Subtask`) and standalone issue (`Task`) through the statuses themselves, with no status move left to the user. The user only merges the PR (see step 4):

1. **Start**: before any other work, the agent that takes the ticket assigns it to the user (`jira issue assign <KEY>-123 "$(jira me)"`) and moves it to `In Progress`. With `/implement-spec`, each implementer subagent does this for its own ticket.
2. **Finish the work**: when the code is written and its tests pass, the same agent posts a comment with what it did and the branch or commit, then moves the ticket to `In Review`.
3. **Review**: when every ticket of the spec is `In Review`, `/code-review` runs on the integration branch, and its fixes land.
4. **Done**: a ticket moves to `Done` only after the user merges the PR into the default branch. Until the merge, each ticket stays in `In Review`. After the merge, the commander moves each ticket to `Done`. For a spec, the commander then closes the spec (see **Close the spec**). Work with no code-review step, such as one ticket through `/implement`, runs `/code-review` on its branch before it opens the PR.

Jira closes work only through these transitions. A pull request never closes a Jira issue, so `/implement-spec` treats this tracker as one that does not close work through PRs. A PR title carries the Jira key only to link the two.

## Conventions

An issue is named by its key, such as `<KEY>-123`. Write the key in full, never a bare number or `#123`.

- **Create an issue**: `jira issue create -t <type> -s "<summary>" -l <label> --no-input --template -` with the body on stdin from a heredoc. The command prints the new issue's URL, and the key is its last path part. `jira` converts a Markdown body to Jira format. Pick `<type>` from **Hierarchy** and the repo labels from **Repo labels** above.
- **Read an issue**: `jira issue view <KEY>-123 --plain --comments 50`. Use `--raw` for JSON. A user can give an issue as its key or its URL; the key is the URL's last path part.
- **List issues**: `jira issue list -l <label> --plain --no-truncate --columns key,summary,status,labels,assignee`. Add `-s "<status>"` to filter by status, or `-q '<JQL>'` for any other filter. `jira` adds its own `ORDER BY`, so a `-q` query must not contain one; use `--order-by <field>` instead. The search index lags a few seconds behind a write, so a list run right after a write can show the old state. To check one issue right after a write, use **Read an issue**.
- **List a spec's tickets**: `jira issue list -q 'parent = <STORY-KEY>' --plain --no-truncate --columns key,summary,status,assignee`. Read each ticket for its blocking links to build the task graph.
- **Make an issue a child of a parent**: `jira issue create ... -P <PARENT-KEY>`. Under a `Story`, use `-t Subtask`. In a company-managed project where `-P` refuses an `Epic`, run `jira epic add <EPIC-KEY> <CHILD-KEY>` after the create.
- **Blocking**: Jira's native **Blocks** issue link, the canonical, UI-visible representation. Add it with `jira issue link <BLOCKER-KEY> <CHILD-KEY> Blocks`: the blocker comes first, and the child then shows "is blocked by <BLOCKER-KEY>". A ticket is unblocked when every blocker is in `In Review` or in the Done status category. A blocker in `In Review` counts, because its ticket stays there until the user merges the PR (see **Ticket lifecycle**).
- **Count open blockers**: `jira issue list -q 'issue in linkedIssues("<CHILD-KEY>", "is blocked by") AND status != "In Review" AND statusCategory != Done' --plain --no-headers --columns key`. "No result found" (exit code 1) means the ticket is startable.
- **Move an issue**: `jira issue move <KEY>-123 "<status>"`, with a status from **Project settings**.
- **Comment on an issue**: `jira issue comment add <KEY>-123 --no-input --template -` with the body on stdin.
- **Apply / remove labels**: `jira issue edit <KEY>-123 -l <label> --no-input </dev/null` adds a label; `-l -<label>` (a leading minus) removes one. Keep `</dev/null` (Bash): without `--body`, `jira issue edit` reads a new description from stdin, also with `--no-input`, and waits forever.
- **Close**: post the explanation as a comment, then `jira issue move <KEY>-123 "Done"`. For a won't-fix close, add `-R "Won't Do"` with the project's won't-fix resolution name, and keep the `wontfix` label.
- **Close the spec**: after you close a `Subtask`, wait a few seconds for the search index, then run `jira issue list -q 'parent = <STORY-KEY> AND statusCategory != Done' --plain --no-headers --columns key`. When it prints "No result found", every ticket is done: post a comment that lists the closed tickets, then `jira issue move <STORY-KEY> "Done"`.

## Pull requests as a triage surface

**PRs as a request surface: no.** Pull requests live on GitHub, not in Jira, so `/triage` reads issues from Jira only.

The Jira GitHub integration links a branch or a PR to an issue when its name or title has the issue key. Use these names:

- **Feature branch**: `feature/<feature>`, with no key. The spec does not exist yet when this branch is created.
- **Ticket branch**: start the name with the ticket key, for example `<KEY>-124-add-login`.
- **Branch for a standalone issue**: start the name with the issue key, for example `<KEY>-130-fix-typo`.
- **PR title**: start the title with the spec key, or with the issue key for a standalone issue. For example: `<KEY>-123 Add login`.

## When a skill says "publish to the issue tracker"

Create a Jira issue, with the type from **Hierarchy** above.

## When a skill says "fetch the relevant ticket"

Read it as in **Read an issue** above. For a spec, also run **List a spec's tickets**.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single parent issue with **child** issues as tickets. **Ticket lifecycle** does not apply here: a wayfinder ticket goes straight from claimed to `Done`.

- **Map**: one `Epic` labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `jira issue create -t Epic -l wayfinder:map ...`.
- **Child ticket**: a `Task` under the map (see **Make an issue a child of a parent**), with a `wayfinder:<type>` label (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: see **Blocking** under Conventions.
- **Frontier query**: `jira issue list -q 'parent = <MAP-KEY> AND type = "Task" AND statusCategory != Done AND assignee is EMPTY' --order-by rank --reverse --plain --no-headers --columns key,summary`, then drop each ticket with an open blocker (see **Count open blockers**). The first one left wins. The type filter keeps a spec `Story` under the map off the frontier.
- **Claim**: `jira issue assign <KEY>-123 "$(jira me)"`, the session's first write.
- **Resolve**: comment the answer, move the ticket to `Done`, then append a context pointer (gist + key) to the map's Decisions-so-far with `jira issue edit <MAP-KEY> --no-input --body "<new body>"`.
