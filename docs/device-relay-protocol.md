# Device relay wire protocol

This is the contract between VansPod (the Device) and vans-mcp-server (the relay). ADR 0005 records the design. VansPod ADR 0013 records the Device side. The code is `src/vans_mcp_server/device_relay.py` and `src/vans_mcp_server/tools/local.py`.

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
- `device`: the computer name. It must not be empty after trimming. The maximum length is 64 characters. The agent sees this name and sends it back in the `device` argument.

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
| 4503 | The Key Check is not available (`reason: "unavailable"`) | Retry with a growing delay. |
| 4409 | A newer connection with the same student, Class Session, and computer name replaced this one | Do not reconnect from this connection. The newer connection is the live one. |
| 1000/1001/1006/1012 and others | Normal close, server restart, or network drop | Reconnect with a growing delay while Local Tool Access is on. |

### Owner rules

- The server records the Device under the owner from the Key Check answer: (key kind, student id, Class Session id). It never matches by the key string.
- A call from the agent reaches only a Device with the same owner. A Device of another student, or of the same student in another Class Session, never receives it.
- One owner may have several Devices with different computer names.
- A new connection with the same owner and the same computer name replaces the older one. The older one is closed with 4409, and its calls in flight fail with `device_disconnected`.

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
| `list_files` | `{"path": "."}` (path relative to the Project Folder; default `"."`) | No |
| `read_file` | `{"path": "src/main.py"}` | No |
| `write_file` | `{"path": "src/main.py", "content": "..."}` | Yes |
| `bash` | `{"command": "python main.py"}` | Yes |

Later tickets can add tools (for example an image save for `generate_image`, ticket #173). A Device must answer an unknown `tool` with the error `unknown_tool`.

For `local_status`, the server sends the call to every Device of the owner at the same time.

## 3. Replies from the Device

Success. `result` can be any JSON value. The server gives it to the agent without change.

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
| `outside_project_folder` | The path resolves outside the Project Folder. |
| `secret_file` | `read_file` refused a secret file. |
| `not_found` | The file or folder does not exist. |
| `invalid_arguments` | An argument is missing or has the wrong type. |
| `unknown_tool` | The Device does not know `tool`. |
| `failed` | Any other failure. Put the details in `message`. |

A `bash` command that runs and exits with a non-zero code is a success (`ok: true`), with the exit code and output in `result`. A `bash` command that stops at the 60-second limit is also a success, with a field in `result` that says so.

The server ignores a `result` with an unknown `id`, a frame that is not JSON, and a frame with another `type`.

## 4. Cancel from the server

The server waits 300 seconds for a reply. After that, it answers the agent with `device_timeout` and sends:

```json
{"type": "cancel", "id": "6f1c0e..."}
```

The Device should remove a waiting approval for that `id`, or stop the work if it can. A reply after `cancel` is ignored.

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

Errors that the server makes itself:

| `error` | When | Extra fields |
|---|---|---|
| `no_device` | The caller has no connected Device. `message` is the fixed hint: open VansPod, turn on 讓 Agent Builder 使用這台電腦, and sign in to Agent Builder with the same nickname as VansPod. | none |
| `device_required` | The caller has two or more Devices and did not give `device`. | `devices`: the names |
| `unknown_device` | No Device of the caller has the name in `device`. | `devices`: the names |
| `device_disconnected` | The Device closed while the call was in flight. It is not known if the work was done. | `device` |
| `device_timeout` | No reply in 300 seconds. The server sent `cancel`. | `device` |

## 6. One machine

The relay keeps the connections in the memory of one process. The app must run on exactly one Fly machine (see `fly.toml` and ADR 0005). A deploy or a restart closes every Device connection. The Device must reconnect.
