# The Device relay lives in this service, which therefore runs on one machine

Status: implemented on 2026-12-01. Proposed and settled with the owner on 2026-12-01. The wire protocol is in docs/device-relay-protocol.md. ADR 0007 adds two Local Tools, and the Listed My Tools, which only the accounts on a list get.

MiTAC Agent Builder calls this service's MCP tools from the cloud, and it cannot reach a student's computer. A student's VansPod opens a WebSocket to this service when the student turns on Local Tool Access (VansPod ADR 0013), and this service forwards each Local Tool call to that student's Device. The relay lives here because the tool call already arrives here. A Device connection lives in one process's memory, so a call that reaches a second machine would not find it. This service therefore runs on exactly one Fly machine, and a class of a few dozen students fits on it.

## Decision

- **Match by Owner.** Both sides carry the student's Classroom API Key. This service asks the Key Check for each key. It matches a call to Devices by the student and Class Session ids from that answer, not by the key string, and it never matches across Class Sessions.
- **Several Devices.** One student may connect several Devices at once. Each Device is named by its computer name. `local_status` lists them. The other Local Tools take a `device` argument, which may be omitted when exactly one Device is connected.
- **Same name, same Owner.** A new connection with the same Owner and the same computer name replaces the older connection. The server closes the older connection with code 4409, and its calls in flight fail with `device_disconnected`. A stale connection of a computer that reconnects goes away at once. The cost: two computers with the same name and the same Owner replace each other. The student must give one of them another name.
- **Call timeout.** The relay waits 300 seconds for the Device to reply to a call of the agent. (When this service reads My Tools by itself, it waits 12 seconds: ADR 0007.) Then it answers `device_timeout` and sends `cancel` to the Device. When this service sees before that time that the platform stopped waiting (ADR 0007), the relay sends `cancel` at once (VC-395). The 300 seconds include a Local Tool Approval that waits on screen and a `bash` run of up to 60 seconds. Agent Builder also has a limit for how long it waits for a tool call. That limit is not measured yet. When it is measured, set this timeout again so that the relay answers before Agent Builder gives up.
- **No Device found.** The tool answers in Traditional Chinese that the agent can pass on: open VansPod, turn on Local Tool Access, and sign in to Agent Builder as the same student as in VansPod: the same nickname, case included, or the same Google account.
- **Cloud tools.** `web_search`, `web_fetch`, and `generate_image` call the router with the caller's Classroom API Key, so the teacher's switch and image shelf apply. They need no Device. All tools are offered on both `/mcp` and `/mcp-oauth`, to every account. The exception is the Listed My Tools: the accounts on the list of ADR 0007 get them on both entries, and all other accounts get them on neither. They have no `device` argument: ADR 0007 says how this service finds the Device. A router refusal becomes a sentence the agent can pass on, for example that this class has not opened 網路搜尋與讀取.
- **Images.** `generate_image` always returns the image. With `save_to_device`, it also saves the image into the Device's Project Folder under `images/`, after a Local Tool Approval. ADR 0008 adds an Image Download Link to each image of 200 MB or less, and changes the No Device found message of `generate_image`.

## Considered Options

- **Put the relay in the router**: rejected. The router is the identity and model center. Local Tool calls arrive at this service, not at the router.
- **A separate relay service**: rejected. It would be one more deployment for a path that already ends here.
- **A shared message channel (for example Redis) so that several machines can find a Device**: not now. It is the way out if one machine stops being enough.
- **The newest connection replaces the older one**: rejected by the owner. A student may use several computers.

## Consequences

- Do not scale this app past one machine while the relay is in memory. A deploy or restart drops every Device connection, and each VansPod must reconnect.
- The relay knows a student only through the Key Check, as every other tool here does.
