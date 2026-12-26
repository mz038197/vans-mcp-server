# Each My Tool is on the tool list of its student, and two shared tools are the fallback

Status: the two shared tools were accepted on 2026-12-20. Vans agreed to them in a comment on Jira VC-333. Vans agreed to the part "My Tools on the list" on 2026-12-21, also on Jira VC-333. On 2026-12-22, Vans agreed on Jira VC-442 that every account gets the two shared tools. Before that, only the accounts in the setting `MY_TOOLS_TESTERS` got them. Amends ADR 0005: this ADR adds two Local Tools for every account, and Listed My Tools for the accounts on a list. vcstage ADR 0006 and VansPod ADR 0019 record the other two parts of the path.

Each student makes different tools in a VCStage project. The students of a class share one MCP server in Agent Builder, and a built-in tool here is fixed in the code. So this service adds two Local Tools that are the same for everybody, and the student's own computer answers what the real tools are.

With two shared tools, the agent must first think of `list_my_tools`. In a local test on 2026-12-20, it used the right tool 5 times out of 6. The other time, it used `tasks_create_task` for a note and did not look at the list. Vans agreed on 2026-12-20 that each My Tool is also a tool of its own on the list, with the student's own purpose and values. The two shared tools stay as the fallback.

## Decision: the two shared tools

- **`list_my_tools` and `use_my_tool`.** `use_my_tool` takes `tool_name`, for example `order_snack`, and `values`, an object. Tool names and value names are English. The Chinese names come from VCStage. Both also take `device`, with the same rules as `read_file`. This service does not check the tool name or the values. VCStage does.
- **The answer of VCStage is the `result`.** A tool that fails, or a name that does not exist, is still `ok: true` at the relay. Inside `result`, VCStage says `ok: false`. The relay does the same for a `bash` command with a non-zero exit code. The relay passes on only `error` and `message` of a failed reply, so the list of existing tools would be lost there.
- **For every account.** Each account that passes the Key Check has the two tools on its list and can call them, on both `/mcp` and `/mcp-oauth`. This is the same as for `read_file`. There is no setting that turns them off.
- **No text about the two tools in the server instructions.** The instructions do not name `read_file` or `bash` either. The descriptions of the two tools say how to use them.
- **Usage.** `mcp_usage` records `list_my_tools` or `use_my_tool`. It does not record the student's tool name or values. `success` means that VCStage answered, not that the student's tool worked.

## Decision: My Tools on the list

A Listed My Tool is one My Tool as its own entry in `tools/list`. "Built-in tool" here means a tool that is fixed in the code of this service. The steps to test this on the platform, and when to turn it off, are in `docs/my-tools-on-the-list.md`.

### Who gets them

- **Its own switch.** The setting `MY_TOOLS_DIRECT` holds the accounts that get Listed My Tools, each as key kind and user id, for example `classroom:1234`. When it is empty or missing, nobody gets Listed My Tools, and this service does not read the list of any computer by itself. The setting does not change the two shared tools, so an account on the list has both. Then `list_my_tools` can find a new tool that the platform does not show yet.
- **Only the tools of the Owner.** On each request, this service takes the Owner from the Key Check, on both `/mcp` and `/mcp-oauth`. A list shows only tools from the computers of this Owner. A call goes only to a Device of this Owner, also when the platform shows the name to another student.

### Names

- **The prefix `my_`.** The tool `order_snack` is `my_order_snack` on the list. This service removes one prefix before it passes the call on.
- **No built-in tool has a name that starts with `my_`.** This is also a rule for each built-in tool that we add later. So a student's tool cannot hide a built-in tool or pass for one.
- **A Listed My Tool never has a version.** With the same name, FastMCP uses the tool with the highest version, so a version could replace a built-in tool.

### What the agent reads

- **The description** has three parts: `學生自己做的工具：登記點心`, then the purpose that the student wrote, then fixed rules. A tool with no purpose does not have the second part. A broken tool also has the reason, before the purpose. The rules say: ask the user for a missing value, the student must approve the call, read `result.ok`, and do not try again after a failure.
- **The values** become a JSON Schema: text is `string`, integer is `integer`, decimal is `number`, and yes_no is `boolean`. The Chinese label is the description of the value. Required values are in `required`.
- **Limits.** The Chinese name has at most 40 characters, the purpose 500, each label 100, and the reason of a broken tool 300. Longer text is cut. Control characters and line breaks become spaces.
- **Not on the list:** a tool whose listed name is longer than 64 characters, a tool with more than 20 values, a tool with a value name longer than 64 characters, a tool that has a name or a value name with other characters than English letters, digits and `_`, a tool with two equal value names, and a tool that this service cannot read. One entry that a model does not accept could stop all tools of the agent. `list_my_tools` still shows these tools.
- **At most 20 tools for one Owner,** also with several computers. A name that several computers have is one entry. It comes from a connected computer if there is one, and then from the newest answer. If that computer has the tool but it cannot be on the list, there is no entry. Tools that can be used come first, in the order of their names. Broken tools come after them. So a broken tool never takes the place of a tool that works.
- **A broken tool stays on the list** when there is a place. Its description says `現在不能用`, with the file, the line and the reason, so the agent can tell the student. A call to it runs nothing, because VCStage refuses it.

### Where the list comes from

- **Ask the computer, and wait 2 seconds at most.** For each `tools/list`, this service sends `list_my_tools` to all connected Devices of the Owner at the same time. If a Device does not answer in 2 seconds, or its answer is an error, this service uses the last list of that computer. A late answer, up to 12 seconds, still updates the last list.
- **With no connected Device, do not wait.** This service uses the last lists at once.
- **One question at a time for each Device.** A second `tools/list` waits for the same answer. When that question is already older than 2 seconds, it does not wait.
- **Ask when a Device connects.** Then there is a last list before the platform asks for one. No question goes to a Device before its `welcome`.
- **The last lists are only in memory.** A last list belongs to one Owner and one computer name, so another Class Session never gets it. A restart of this service deletes all of them.
- **Keep a last list for 12 hours** after its last valid answer. This is one school day with the preparation before it, and a list from the daytime is gone the next morning. A longer time has little use for a class: a Classroom API Key of the next Class Session has another Owner. A Personal API Key keeps its Owner, so there no new Class Session ends the list.
- **Keep at most 200 last lists, and 5 for one Owner.** When there is no place, the one with the oldest valid answer goes. 200 is four classes of 40 students, and 40 more. One last list keeps at most 20 tools, with the same order and limits as above. So it has at most about 88,000 characters. That is about 190 KB as Chinese text in Python. It also keeps the names of at most 200 tools, about 13 KB for English names, so that a call finds the right computer for a tool that is not on the list. So 200 lists have about 41 MB of Chinese text, or about 66 MB with emoji in each text. This service does not know the tools after the first 200 of a computer. The machine has 512 MB. The limit of 5 stops one student from filling the space.

### How a call runs

- **A call does not read the list first.** This service sends `use_my_tool` with the name without the prefix and all given values. VCStage checks them. So a call from an old list is safe. For a deleted tool, a missing value, an unknown value or a wrong type, VCStage answers in Chinese and runs nothing. When the values still fit, the tool runs as it is now on the computer. The question to the student in VansPod does not change.
- **A call of a built-in tool never asks a student's computer for its list.** This is also true for an unknown name. FastMCP asks each source of tools during a call, and the MCP SDK reads the whole list when it does not know a name. So during `tools/call`, the source of Listed My Tools answers only names with the prefix, gives an empty list, and asks no computer.
- **Which computer.** There is no `device` argument, because a student's value can have the same name. This service looks at the last lists of all computers of the Owner, also those that are not connected now:
  - One connected computer has the tool: the call goes there.
  - Two or more connected computers have it: nothing runs. The answer asks the student to leave only one of them connected (`my_tool_on_several_devices`).
  - Only computers that are not connected have it: nothing runs, and no other computer gets the call. The answer names the computer and says how to open VansPod and VCStage there (`my_tool_device_offline`).
  - No last list has it: with exactly one connected Device, the call goes there, and VCStage answers. With more, nothing runs, and the answer says to read the tool list again (`my_tool_not_on_list`). With none, the answer is `no_device`.

### The MCP SDK and its shared memory

- **`strict_input_validation` stays off.** The code sets it to `False`, so an environment variable cannot turn it on. The SDK keeps one memory of tools by name for all accounts. With this setting on, it checks the values of one student against the tool of another student with the same name.
- **A Listed My Tool has no output schema.** The SDK takes that schema from the same memory.
- **The shared memory does not keep Listed My Tools.** This service removes them after each list. If it did not, they would stay until a restart, and the limit of 200 would not help.

### Records

- **`mcp_usage` records a call as `my_tool_direct`.** It does not record the name or the values of the student's tool. The list that this service reads by itself is not in `mcp_usage`.
- **The service log has one line for each `tools/list` that this service answers for an account on the list:** the user id, the number of Listed My Tools, the time, and if one of them came from a last list. We need it to see how often the platform reads the list. It has no tool names. FastMCP 3.4.4 already hides the SDK warning that would show the name.
- **The list that this service reads by itself is not in the Remote Agent Log.** The log of VansPod keeps 200 entries, and a platform that reads the list often would push the real calls out. The `call` frame has the mark `list_refresh: true`. VansPod leaves out only a `list_my_tools` call with this mark. A `list_my_tools` call of the agent has no mark, and each `use_my_tool` call is always in the log. An older VansPod ignores the mark and only logs more.

### Tests that hold these rules

The code has one test for each of these rules, and each refusal also has a similar case that passes:

1. A call of a built-in tool and a call of an unknown name send no frame to a connected Device, also when the memory of the SDK is empty. `tools/list` does send one.
2. No Listed My Tool has a version. A student's tool with the name of a built-in tool does not change the built-in tool.
3. `strict_input_validation` is `False`, also when the environment variable is `true`. Two students with the same tool name and other values both get their own call through.
4. No built-in tool has a name that starts with `my_`.
5. Each account sees and calls only its own tools, on both entries, also with many lists at the same time.
6. With the switch off, the list is the same as before, a call with the prefix gets "Unknown tool", and the two shared tools work.
7. With no Device, the last list comes at once. With a slow Device, it comes after 2 seconds. It is gone after 12 hours. The 201st list and the 6th list of one Owner push the oldest one out.
8. A tool that only a disconnected computer has does not run on another computer.
9. 20 tools that work and 1 broken tool: the broken one is not on the list. 19 and 1: it is the last one.
10. The memory of the SDK has no Listed My Tool after a list.
11. Only the list that this service reads by itself has the mark `list_refresh`. A `list_my_tools` call of the agent and each `use_my_tool` call do not have it. In VansPod: a marked `list_my_tools` is not in the log, one with no mark is, and a `use_my_tool` with the mark is.

## The same call twice

Agent Builder has the setting `max_retries` for an MCP server, 3 by default. Its documents do not say what it repeats. An App also has `reflect_retry_max_retries`, which may make the agent call again with a new request id. A repeated `order_snack` (登記點心) would order two snacks. First we measure. If the platform repeats a call, we do these steps, and not only a shorter wait:

1. If the repeated call has the same request id in the same session, answer with the first result.
2. If not, a call is a repeat when the Owner, the Device, the tool and the values are equal, and the first call still runs or its answer did not reach the platform. Join the first call, or give its result. Do not run the tool again. When the first answer did reach the platform, an equal call is a new call, so a student can order two.
3. `max_retries` = 0 on the platform only helps. It changes all tools of this MCP server, and an admin must set it.

Step 2 needs this service to see that the platform closed the connection. Test that first. Step 2 also has two limits. Two equal calls at the same moment become one. A restart of this service forgets the first call.

A late first run is also possible. If the platform stops waiting before the student decides, and this service does not see that, the student can still approve the call, and the tool runs. When the platform closes the MCP session, drops the TCP connection of the call, or sends `notifications/cancelled`, this service sees it, and the relay sends `cancel` at once (VC-395). If this service does not see it, the relay sends `cancel` for a call of the agent only after 300 seconds. When the limit of the platform is measured, make the 300 seconds shorter than that limit, as ADR 0005 says. Then VansPod closes the question in time.

A Listed My Tool has the same risk, because it uses the same path. These steps apply to it too.

## Considered Options

- **Only the two shared tools**: rejected. The agent must think of `list_my_tools` first, and it does not always do this.
- **The same name as the function, `order_snack`**: possible. A student would then see the same name in the code and in the agent. But this service must leave out each tool with the name of a built-in tool, and a new built-in tool could hide a student's tool later.
- **VansPod sends the list when a tool changes**: rejected. It needs a new part in VansPod that watches VCStage. The question at each `tools/list` gives the same result.
- **Send `notifications/tools/list_changed`**: not now. We found nothing about it in the platform documents.
- **An empty list when the computer is off**: rejected. The agent could only say that the tool does not exist, and not how to open it.
- **A `device` argument on each Listed My Tool**: rejected. It could have the same name as a student's value.
- **The last lists in the database**: rejected. The tools of a student would stay in the cloud. After a restart, each Device connects again and gives its list.
- **Keep the list of accounts for the two shared tools**: rejected on 2026-12-22. On that day, neither `MY_TOOLS_TESTERS` nor `MY_TOOLS_DIRECT` was set on Fly, so no agent could use My Tools through this service. A student who can connect to this service must be able to use them.
- **A setting that turns the two shared tools off for everybody**: rejected on 2026-12-22. They use the same path as `read_file` and `bash`, which have no such setting. To turn them off, change the code and deploy.
- **A sentence about `list_my_tools` in the server instructions**: not now. It could help the agent to look at the list first, but we have no test that shows this.
- **Only the words "in test" in the description of a Listed My Tool, and no list of accounts**: rejected. Each agent would still see the tools, and could use them.
- **A separate test service on Fly**: rejected. It needs its own secrets, router credential and OAuth setup.

## Consequences

- A student with a VansPod that does not know the two tools also sees them. A call then gets `unknown_tool` from that VansPod, with a message that asks the student to update it.
- We do not know if Agent Builder keeps one tool list for a whole Space. For the two shared tools this does not matter, because every account has the same two. For Listed My Tools it does: classmates could read the names and the purposes of each other. We also did not find in the documents if someone must tick each new MCP tool. `docs/my-tools-on-the-list.md` says when to empty `MY_TOOLS_DIRECT` and use only the two shared tools.
- We tried Listed My Tools on 2026-12-21 in two temporary tests, which are not in the repo, with FastMCP 3.4.4, the MCP SDK 1.28.1 and the code of this service. Two accounts got only their own tools in 40 lists at the same time. With a slow Device and an empty memory of the SDK, a built-in call took 2 seconds without the rule "asks no computer", and 0.03 seconds with it.
- A student can write any text in the purpose, also instructions for the agent. The limits and the fixed first words do not stop that. The text reaches only the agent of the same student, as long as the platform does not share the list.
- When VCStage does not know a tool, its answer names the tools without the prefix. The agent must add it or read the list again.
- One thing in vcstage must change later, and this design does not change it. The agent 動態 does not show Chinese names yet (part 2 of VC-333). When it does, it must remove `my_` before it looks up the name, because we expect `my_order_snack` as the name of the tool in the event. The vcstage skill (since version 1.6.0) and vcstage ADR 0006 say that the agent can also get each tool directly.
- A merge into `main` deploys this service only if its PR passed `Tests` with the same files. `docs/deploy-fly.md` gives the conditions. The deploy drops every Device connection for a moment (ADR 0005). Merge only after Vans agrees, and when no class runs.
- The 300 seconds of ADR 0005 are enough when no other approval waits first: 2 minutes for the student and 30 seconds for the tool. The limit of Agent Builder is still not measured.
- `README.md`, `docs/device-relay-protocol.md` and `docs/my-tools-on-the-list.md` also describe `MY_TOOLS_DIRECT` and the Listed My Tools. ADR 0005 describes the Listed My Tools. Change them in the same PR as the code.
