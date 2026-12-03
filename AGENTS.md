# Vans MCP Server

Agent Dungeon 的規劃與溝通入口（mcp.vanscoding.com）。學生的 agent 透過 MCP 工具使用自己的 Google Calendar、Gmail、Tasks 和 Discord。

Read `GLOSSARY.md` before you name a domain concept. Read `docs/adr/` before you change the architecture.

## Agent skills

### Issue tracker

Issues and specs live in Jira, in the default project of your `jira init`, used through the `jira` CLI, with the label `vans-mcp-server`. Code and pull requests stay on GitHub. When you start or finish a ticket, move its status as in **Ticket lifecycle**. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one root `GLOSSARY.md` and `docs/adr/`. See `docs/agents/domain.md`.
