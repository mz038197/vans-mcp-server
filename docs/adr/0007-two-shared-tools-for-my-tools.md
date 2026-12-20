# Two shared tools reach every student's My Tools, off by default

Status: accepted on 2026-12-20. Vans agreed to the design in a comment on Jira VC-333. Amends ADR 0005: the two new Local Tools are offered only to the accounts on a list. vcstage ADR 0006 and VansPod ADR 0019 record the other two parts of the path.

Each student makes different tools in a VCStage project. The students of a class share one MCP server in Agent Builder, and a tool here is fixed in the code. So this service adds two Local Tools that are the same for everybody, and the student's own computer answers what the real tools are.

## Decision

- **`list_my_tools` and `use_my_tool`.** `use_my_tool` takes `tool_name`, for example `order_snack`, and `values`, an object. Tool names and value names are English. The Chinese names come from VCStage. Both also take `device`, with the same rules as `read_file`. This service does not check the tool name or the values. VCStage does.
- **The answer of VCStage is the `result`.** A tool that fails, or a name that does not exist, is still `ok: true` at the relay. Inside `result`, VCStage says `ok: false`. The relay does the same for a `bash` command with a non-zero exit code. The relay passes on only `error` and `message` of a failed reply, so the list of existing tools would be lost there.
- **Off by default, with a list of accounts.** The setting `MY_TOOLS_TESTERS` holds the accounts that get the two tools, each as key kind and user id, for example `classroom:1234`. When it is empty or missing, nobody gets them. For all other accounts, `tools/list` is the same as before, and a call gets the same "Unknown tool" answer as a name that does not exist. The check runs on each request with the identity from the Key Check, on both `/mcp` and `/mcp-oauth`.
- **No text about the two tools in the server instructions.** Every account reads the same instructions.
- **Usage.** `mcp_usage` records `list_my_tools` or `use_my_tool`. It does not record the student's tool name or values. `success` means that VCStage answered, not that the student's tool worked.

## The same call twice

Agent Builder has the setting `max_retries` for an MCP server, 3 by default. Its documents do not say what it repeats. An App also has `reflect_retry_max_retries`, which may make the agent call again with a new request id. A repeated `order_snack` (登記點心) would order two snacks. First we measure. If the platform repeats a call, we do these steps, and not only a shorter wait:

1. If the repeated call has the same request id in the same session, answer with the first result.
2. If not, a call is a repeat when the Owner, the Device, the tool and the values are equal, and the first call still runs or its answer did not reach the platform. Join the first call, or give its result. Do not run the tool again. When the first answer did reach the platform, an equal call is a new call, so a student can order two.
3. `max_retries` = 0 on the platform only helps. It changes all tools of this MCP server, and an admin must set it.

Step 2 needs this service to see that the platform closed the connection. Test that first. Step 2 also has two limits. Two equal calls at the same moment become one. A restart of this service forgets the first call.

A late first run is also possible. If the platform stops waiting before the student decides, the student can still approve the call, and the tool runs. Today the relay sends `cancel` only after 300 seconds. When the limit of the platform is measured, make the 300 seconds shorter than that limit, as ADR 0005 says. Then VansPod closes the question in time.

## Considered Options

- **A different tool list for each student**: rejected for now. The platform documents do not say when the platform reads the list again, or with which student's authorization. The list would also be empty when the student's computer is off.
- **Only the words "in test" in the tool description**: rejected. Each agent would still see the tools, and could use them.
- **A separate test service on Fly**: rejected. It needs its own secrets, router credential and OAuth setup.

## Consequences

- We tried the account list on 2026-12-20 in a temporary test, which is not in the repo, with FastMCP 3.4.4 and the code of this service: the list of the other accounts did not change, on both entries.
- We do not know if Agent Builder keeps one tool list for a whole Space. If it does, other students could see the two names after a tester loads the list. A call from them still gets "Unknown tool". Then use a separate Space for the test, with its own MCP server entry on its own path, so the list of the class never has the two names.
- A merge into `main` deploys this service after its Tests run passes, and drops every Device connection for a moment (ADR 0005). Merge only after Vans agrees, and when no class runs.
- The 300 seconds of ADR 0005 are enough when no other approval waits first: 2 minutes for the student and 30 seconds for the tool. The limit of Agent Builder is still not measured.
- `docs/device-relay-protocol.md` must describe the two new calls and the new error `vcstage_not_running` in the same PR as the code. `README.md` and ADR 0005 ("All tools are offered on both") must change there too.
