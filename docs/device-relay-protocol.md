# Device relay wire protocol

This is the contract between VansPod (the Device) and vans-mcp-server (the relay). ADR 0005 records the design, and ADR 0007 records `list_my_tools`, `use_my_tool` and the Listed My Tools. VansPod ADR 0013 and ADR 0019 record the Device side. The code is `device_relay.py`, `tools/local.py`, `tools/listed.py` and the `my_tools_*.py` files in `src/vans_mcp_server/`.

## Entry

- URL: `wss://mcp.vanscoding.com/device` (local: `ws://127.0.0.1:8080/device`).
- One WebSocket per Device. All frames are UTF-8 JSON text frames. Binary frames are ignored.
- The server keeps the connection alive with WebSocket protocol pings (uvicorn default: every 20 seconds). The Device does not need to send its own heartbeat.
- The maximum frame size is the uvicorn default, 16 MiB.

## 1. Connect and authenticate

The first frame from the Device must be `hello`. The server waits 10 seconds for it.

```json
{"type": "hello", "api_key": "vcr_sk_...", "device": "ALICE-LAPTOP"}
```

- `api_key`: the Classroom API Key of the student. Do not put the key in the URL.
- `device`: the computer name. It must not be empty when the spaces at its two ends are removed. The maximum length is 64 characters. The agent sees this name and sends it back in the `device` argument.

The server asks the router Key Check for the key. Then it sends one of these frames.

Accepted:

```json
{"type": "welcome", "device": "ALICE-LAPTOP"}
```

Refused (the server closes the connection after this frame):

```json
{"type": "refused", "reason": "invalid", "message": "無效的 API 金鑰"}
```

`reason` and `message` come from the Key Check without change (for example `invalid`, `not_started`, `unavailable`). Show `message` to the student.

Close codes:

| Code | Meaning | What the Device does |
|---|---|---|
| 4400 | Bad or missing `hello` (`reason: "bad_hello"`) | Fix the client. Do not retry with the same frame. |
| 4401 | The Key Check refused the key | Do not retry. Show `message`. Retry only after the student changes the class connection. |
| 4503 | The Key Check is not available (`reason: "unavailable"`) | Retry after a delay that grows after each failure. |
| 4409 | A newer connection with the same student, Class Session, and computer name replaced this one | Do not reconnect from this connection. The newer connection is the live one. |
| 1000/1001/1006/1012 and others | Normal close, server restart, or network drop | Reconnect while Local Tool Access is on. Wait a delay that grows after each failure. |

### Owner rules

- The server records the Device under the owner from the Key Check answer: (key kind, student id, Class Session id). It never matches by the key string.
- A call from the agent reaches only a Device with the same owner. A Device of another student, or of the same student in another Class Session, never receives it.
- One owner may have several Devices with different computer names.
- A new connection with the same owner and the same computer name replaces the older one. The older one is closed with 4409, and its calls in flight fail with `device_disconnected`.
- Thus two computers with the same computer name and the same owner replace each other. Give each computer its own name.

## 2. Calls from the server

```json
{"type": "call", "id": "6f1c0e...", "tool": "read_file", "arguments": {"path": "main.py"}}
```

- `id`: an opaque string. Send it back without change in the reply.
- The server can send several calls before the Device replies. Reply to each one by `id`, in any order.

Tools and arguments (the server removes the agent's `device` argument before it forwards the call):

| `tool` | `arguments` | Approval on the Device |
|---|---|---|
| `local_status` | `{}` | No |
| `list_files` | `{"path": "."}` (default `"."`) | Only outside the Project Folder |
| `read_file` | `{"path": "src/main.py"}` | Only outside the Project Folder |
| `write_file` | `{"path": "src/main.py", "content": "..."}` | Yes |
| `bash` | `{"command": "python main.py"}` | Yes |
| `save_image` | `{"data": "<base64>", "mime_type": "image/png", "file_name": "image-20261201-101500.png"}` | Yes |
| `list_my_tools` | `{}` | No |
| `use_my_tool` | `{"tool_name": "order_snack", "values": {"name": "小明", "snack": "雞蛋糕"}}` | Yes, after VCStage accepts the tool name and the values |

The `path` of `list_files`, `read_file` and `write_file` can be any path on the computer (VansPod ADR 0016). A relative path starts at the Project Folder. The Device accepts `C:\...`, `C:/...`, `/c/...` and `~/...`.

A Device must answer an unknown `tool` with the error `unknown_tool`.

### `save_image`

`generate_image` sends this call when the agent gives `save_to_device=true`. The rules for the route and for the `device` argument are the same as for `read_file`.

Arguments:

| Field | Value |
|---|---|
| `data` | The image bytes, standard base64 (not a `data:` URL). |
| `mime_type` | One of `image/png`, `image/jpeg`, `image/webp`, `image/gif`. |
| `file_name` | A suggested bare file name with an extension that matches `mime_type`, for example `image-20261201-101500.png`. It has no folder part. |

The Device does these steps:

1. Ask for a Local Tool Approval.
2. Save the image in the `images/` folder of the Project Folder. Make the folder if it does not exist.
3. Use only the base name of `file_name`, and keep the saved file inside `images/`. Use that name if the file does not exist. If it exists, change the name (for example `image-20261201-101500-2.png`). Do not overwrite a file.
4. Reply with the path of the saved file, relative to the Project Folder, with forward slashes.

Success reply:

```json
{"type": "result", "id": "6f1c0e...", "ok": true, "result": {"path": "images/image-20261201-101500.png"}}
```

Failure replies use the error codes in section 3 (for example `denied`, `approval_timeout`, `no_project_folder`, `invalid_arguments` for bad base64, or `failed`).

### `list_my_tools` and `use_my_tool`

These two calls are about My Tools: the tools that a student made in their own VCStage project (ADR 0007). The Device passes them to the VCStage of the Project Folder. The rules for the route and for the `device` argument are the same as for `read_file`.

The server sends these calls when the agent of any account calls one of the two tools.

A Device does not know the setting `MY_TOOLS_DIRECT` of the server. The server also sends these calls for the accounts in that setting:

- When the agent calls a Listed My Tool, for example `my_order_snack`, the Device gets a normal `use_my_tool` call with `tool_name` `order_snack`.
- When the server reads the list by itself, the Device gets `list_my_tools` with the mark `list_refresh`. The server does this when the platform asks for the tool list, and one time when the Device connects.

```json
{"type": "call", "id": "6f1c0e...", "tool": "list_my_tools", "arguments": {}, "list_refresh": true}
```

Rules for `list_refresh`:

- The mark is next to `arguments`, not in it. So an agent cannot set it.
- The Device answers the call in the normal way. It only leaves the call out of the Remote Agent Log, also when the call fails.
- The Device uses the mark only when `tool` is `list_my_tools` and the mark is `true`. It ignores the mark on each other call, so a `use_my_tool` call is always in the log.
- The server never sets the mark when the agent calls `list_my_tools`.
- An older Device ignores the mark and logs the call.
- The server waits 12 seconds for this answer, not 300. Then it sends `cancel`. No agent waits for this call, so there is no `device_timeout` answer.

Arguments of `use_my_tool`:

| Field | Value |
|---|---|
| `tool_name` | The English name of the student's tool. It is missing when the agent does not give it. |
| `values` | An object with the English value names. It is `{}` when the agent does not give it. |

The server does not check the two fields. `tool_name` can be missing, and both fields can have a wrong type, for example `values` as a string. The Device passes them on as they are. VCStage checks them and answers, for example with `invalid_request`.

When VCStage answers, the Device replies with `ok: true` and puts the answer in `result` without change. This is also true when the answer says `ok: false`, for example for a tool that does not exist or that fails:

```json
{"type": "result", "id": "6f1c0e...", "ok": true, "result": {"ok": false, "error": "tool_not_found", "message": "...", "tools": [{"tool_name": "order_snack", "title": "登記點心"}]}}
```

The Device uses `ok: false` when it has no answer of VCStage to pass on, for example `vcstage_not_running`, `denied`, `approval_timeout` or `failed`. The server passes on only `error` and `message` of such a reply.

For a call that did not get a valid answer of VCStage, the error tells if the student's tool can have run:

- `vcstage_not_running`: it is sure that the tool did not run. The cause is one of these:
  - There is no connection note of VCStage.
  - The Device cannot connect to VCStage.
  - VCStage refuses the code of the Device.
  - The answer to the list or to `/check` is not valid, or is too late.
- `failed`, after the Device sent the request to run the tool: the connection was lost, the time ran out, or the answer was not valid. The tool may have done a part of its work. In this case, `message` says this, and says that the agent must not try again by itself. When VCStage refuses the code, the error is `vcstage_not_running`.

For `local_status`, the server sends the call to every Device of the owner at the same time.

## 3. Replies from the Device

Success. `result` can be any JSON value. The server gives it to the agent without change, except for two calls. For `save_image`, the agent gets the answer in section 5. For a call with `list_refresh`, no agent gets it: if it is a valid list of tools, the server makes the last list from it.

```json
{"type": "result", "id": "6f1c0e...", "ok": true, "result": {"content": "print('hi')", "truncated": false}}
```

Failure. `message` is one Traditional Chinese sentence that the agent can pass on to the student.

```json
{"type": "result", "id": "6f1c0e...", "ok": false, "error": "denied", "message": "學生拒絕了這個指令，沒有執行。"}
```

Error codes that the Device uses (the server passes them on without change):

| `error` | When |
|---|---|
| `denied` | The student denied the Local Tool Approval. Nothing ran. |
| `approval_timeout` | The approval was not decided in time (2 minutes from when it is shown). Nothing ran. |
| `no_project_folder` | No Project Folder is chosen. |
| `outside_project_folder` | Only from a VansPod before VansPod ADR 0016: the path resolves outside the Project Folder. |
| `secret_file` | The path is a Secret File (`read_file`), or a folder that is wholly secret (`list_files`). |
| `not_found` | The file or folder does not exist. |
| `invalid_arguments` | An argument is missing or has the wrong type. |
| `unknown_tool` | The Device does not know `tool`. |
| `vcstage_not_running` | Only for `list_my_tools` and `use_my_tool`: the Device cannot use the VCStage of the Project Folder, and it is sure that the student's tool did not run. See section 2. |
| `failed` | Any other failure. Put the details in `message`. For `use_my_tool`, the student's tool may have done a part of its work if the Device sent the request to run it. See section 2. |

A `bash` command that runs and exits with a non-zero code is a success (`ok: true`), with the exit code and output in `result`. A `bash` command that stops at the 60-second limit is also a success, with a field in `result` that says so.

The server ignores a `result` with an unknown `id`, a frame that is not JSON, and a frame with another `type`.

## 4. Cancel from the server

The server waits 300 seconds for a reply to a call of the agent. (For a call with `list_refresh`, see section 2.) After that, it answers the agent with `device_timeout` and sends:

```json
{"type": "cancel", "id": "6f1c0e..."}
```

The server also sends `cancel` when the platform stops waiting before the Device replies. Then no agent gets an answer. The platform can stop in three ways:

- It closes the MCP session (`DELETE`). This cancels all calls in flight of that session.
- The TCP connection of the tool call drops. This cancels only that call.
- It sends `notifications/cancelled` for the tool call. This cancels only that call.

Other calls of the same student go on. The server sends no `cancel` for a call that did not go out to the Device yet.

The Device should remove an approval that waits for that `id`, or stop the work if it can. A reply after `cancel` is ignored. If the student already approved the call, the work can be complete when `cancel` arrives. The agent does not get that result.

## 5. What the agent gets

Each Local Tool answers with one JSON object (as the MCP text content).

One Device:

```json
{"ok": true, "device": "ALICE-LAPTOP", "result": {"...": "the Device's result"}}
{"ok": false, "device": "ALICE-LAPTOP", "error": "denied", "message": "..."}
```

`local_status`:

```json
{"ok": true, "devices": [
  {"ok": true, "device": "DESKTOP", "result": {"...": "..."}},
  {"ok": true, "device": "LAPTOP", "result": {"...": "..."}}
]}
```

`generate_image` with `save_to_device=true` answers with three MCP content blocks: a text block, the image, and one JSON text block for the save. The image is always there, also when the save fails. Without `save_to_device`, the answer has only the first two blocks.

The first text block has the Image Download Link, how long it is valid, and the suggested file name. The link is there with and without `save_to_device`, also when the save fails. The `save_image` call has the same `file_name`.

```text
已產生圖片（模型：<model>）。
下載網址（10 分鐘內有效，不需要金鑰）：https://mcp.vanscoding.com/generated-images/<token>
建議檔名：image-20261201-101500.png
```

A GET of the link needs no key and answers with the image bytes, the image type and the file name. A link that is expired or wrong, or whose image was dropped to make room, answers HTTP 404. An image above 100 MB has no link: the text block then has only the first line.

The JSON text block is one of these:

```json
{"saved": true, "device": "ALICE-LAPTOP", "path": "images/image-20261201-101500.png"}
{"saved": false, "device": "ALICE-LAPTOP", "error": "denied", "message": "..."}
{"saved": false, "error": "no_device", "message": "..."}
```

For `no_device`, `message` first tells an agent how to save the image with the link. This is for an agent that can run commands in its own terminal on the student's computer. The `bash` tool of this server does not count. The fixed hint from the table below follows. When the image has no link, `message` is only the fixed hint.

A failed save keeps `error`, `message`, and, when present, `device` and `devices` from the errors below. If the image generation is refused, nothing is sent to a Device.

Errors that the server makes itself:

| `error` | When | Extra fields |
|---|---|---|
| `no_device` | The caller has no connected Device. For a Listed My Tool, this error comes only when no last list has the tool. `message` is the fixed hint: open VansPod, turn on 允許 Agent 使用這台電腦, and sign in to Agent Builder as the same student as in VansPod: the same nickname, case included, or the same Google account. `generate_image` adds a sentence about the link before the hint (see above). | none |
| `device_required` | The caller has two or more Devices and did not give `device`. | `devices`: the names |
| `unknown_device` | No Device of the caller has the name in `device`. | `devices`: the names |
| `device_disconnected` | The Device closed while the call was in flight. It is not known if the work was done. | `device` |
| `device_timeout` | No reply in 300 seconds. The server sent `cancel`. | `device` |
| `my_tool_device_offline` | Only for a Listed My Tool: only computers that are not connected have this tool. Nothing ran. `message` names the computer and says how to open VansPod and VCStage there. | `devices`: the names |
| `my_tool_not_on_list` | Only for a Listed My Tool: two or more computers are connected, and no last list has this tool. Nothing ran. `message` says to read the tool list again. | `devices`: the names |
| `my_tool_on_several_devices` | Only for a Listed My Tool: two or more connected computers have this tool. Nothing ran. `message` asks the student to leave only one of them connected. | `devices`: the names |

## 6. One machine

The relay keeps the connections in the memory of one process. The app must run on exactly one Fly machine (see `fly.toml` and ADR 0005). A deploy or a restart closes every Device connection. The Device must reconnect.
