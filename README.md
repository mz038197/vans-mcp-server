# vans-mcp-server

Vans MCP Portal server for Agent Dungeon. HTTP MCP Gateway at `mcp.vanscoding.com`.

- Milestone 1: `vcr_sk_` auth + course mock Knowledge Portal (`notion_search_pages`, `notion_read_page`)
- Milestone 3: Google Calendar Planning Portal (`google_get_connect_url`, `calendar_list_events`, `calendar_find_free_time`, `calendar_create_event`, `calendar_update_event`, `calendar_delete_event`); create/update take `attendees` as email strings (full replace, `sendUpdates=all`). Empty `attendees` on update leaves the Attendee list unchanged; `clear_attendees=true` removes everyone.
- Milestone 4: Gmail Communication Portal (`gmail_send_email`). Gmail only sends mail. The agent cannot read, search, or sort mail (ADR 0006).
- Milestone 5: Discord classroom portal (`discord_get_connect_url`, `discord_list_channels`, `discord_read_messages`, `discord_send_message`) — each student connects **their own bot**
- Milestone 6: Google Tasks Planning Portal (`tasks_list_tasklists`, `tasks_list_tasks`, `tasks_create_task`, `tasks_update_task`, `tasks_delete_task`)
- Local Tools through the Device relay (`local_status`, `list_files`, `read_file`, `write_file`, `bash`): VansPod connects to `/device` (WebSocket) and each call goes to the caller's own Device (ADR 0005). The app must run on **one Fly machine** while the relay is in memory. Wire protocol: [docs/device-relay-protocol.md](docs/device-relay-protocol.md).
- My Tools through the Device relay (`list_my_tools`, `use_my_tool`; ADR 0007): the student's VansPod passes the call to the student's own VCStage, which knows the tools that the student made. This service does not check `tool_name` or `values`. The answer of VCStage comes back in `result` without change, also when it says `ok: false`. When VansPod cannot use VCStage and it is sure that the student's tool did not run, the error is `vcstage_not_running`. When VansPod sent the request to run the tool and got no valid answer, the error is `failed`, except when VCStage refused the connection code. After `failed`, the tool may have done a part of its work. Every account that passes the Key Check has the two tools, without a setting.
- Listed My Tools (ADR 0007): each My Tool is also its own entry in the tool list of its student, for example `my_order_snack` for `order_snack`. The entry has the Chinese name, the purpose and the values that the student wrote. On each `tools/list`, this service asks the student's connected VansPod for the tools. It waits 2 seconds at most, and then uses the last list of that computer. It also uses the last list when the computer is not connected. The last lists are only in memory, for 12 hours after the last valid answer. A call goes to the VansPod as a `use_my_tool` call, with the name without `my_` and all given values, and VCStage checks them. With several computers, the call goes only to the one connected computer that has the tool in its last list. When two connected computers have it, or only a computer that is not connected, nothing runs, and the answer says what to do. When no last list has the tool, the call goes to the connected computer only if there is exactly one. `mcp_usage` records each call as `my_tool_direct`, without the name or the values. No built-in tool may have a name that starts with `my_`. The Listed My Tools are **off by default**: see `MY_TOOLS_DIRECT` below.
- Cloud tools (ADR 0005): `web_search` (1-3 queries; titles, links, excerpts). It calls the router's `POST /v1/search` with the caller's own key, so the class's 網路搜尋與讀取 switch applies. A router refusal comes back as `{"error", "message"}` with a Traditional Chinese sentence for the student.
- Cloud tools (ADR 0005): `web_fetch` (1-3 http(s) addresses, optional `query`). It calls the router's `POST /v1/fetch` with the caller's own key. The same 網路搜尋與讀取 switch applies. Each page comes back as `{"url", "ok", "text", "truncated", "error"}`. It has the text of the page or the reason of the failure. `truncated` tells if the text was cut. A router refusal of the whole call comes back as `{"error", "message"}`, as for `web_search`.
- Cloud tools (ADR 0005): `generate_image` (one prompt). It reads `GET /v1/images/models` with the caller's own key. It sends the first listed id to `POST /v1/images`. It returns a text block and then the image as MCP image content. The text block has an Image Download Link, the time that the link is valid (10 minutes), and a suggested file name. A plain GET of the link downloads the same bytes, without a key, as many times as necessary. After 10 minutes, or for a wrong link, the answer is HTTP 404 with 「網址無效或已過期，請重新產生圖片。」. The images are only in memory, 100 MB in total at most: when there is no more room, the oldest image goes first. A restart deletes them. An image above 100 MB comes back without a link. The link starts with `PUBLIC_URL`. An agent that can run commands in its own terminal on the student's computer saves the image with the link. The `bash` tool of this service does not count. Only an agent that cannot do this uses `save_to_device`. With `save_to_device=true`, it also sends the image to the caller's Device as the `save_image` call. Give `device` when the student has several Devices. The answer then has one more JSON text block. That block has the path of the saved file, or the reason why the file was not saved. For `no_device`, the message first says that the link can save the image, and then how to open VansPod. The image is returned in both cases. When the class has no checked Image Generation Model, the answer is a sentence that tells the student to ask the teacher.
  - Wait: the `POST /v1/images` call of `generate_image` waits 240 seconds at most. A connection to the router, and each other call of the cloud tools, keeps the limit of 60 seconds. When the router is connected but the image does not come in time, the answer is `image_timeout`: 「圖片畫太久，這次沒有拿到。請先問使用者要不要再試，不要自動重試。」. When there is no connection, the answer is `router_unreachable`. `mcp_usage` records the same codes.

Google connect is **separate from** portal/dungeon Google login. One connect grants the Calendar, Tasks, and `gmail.send` scopes. `gmail_send_email`, `calendar_delete_event`, `tasks_delete_task`, and `discord_send_message` require `confirm=true`. Without `confirm=true`, `gmail_send_email` returns `confirmation_required` with the recipient and the subject, and sends nothing. A grant without `gmail.send` gets `missing_scopes` and a `connect_url`. The student connects again, and the new grant replaces the old one. Mark a task done with `tasks_update_task(status="completed")`.

Discord: student creates a Bot in the Developer Portal → `discord_get_connect_url` → paste token on the connect page (never in chat) → invite bot into `DISCORD_GUILD_ID` → list/read/send. At course end, reset the Bot Token.

Student client package `peas-agent-mcp` is a separate project (not this repo).

## Local development

```powershell
cd C:\Users\mz038\Desktop\peas-agent\vans-mcp-server
uv sync --extra dev
$env:MCP_DEV_BYPASS_KEY = "vcr_sk_dev_local_only"
uv run vans-mcp-server
```

- Health: `http://127.0.0.1:8080/health`
- MCP: `http://127.0.0.1:8080/mcp/`（Streamable HTTP；請帶尾斜線）
- Google connect: `http://127.0.0.1:8080/connect/google/start?state=...`（由 `google_get_connect_url` 產生）
- Discord connect: `http://127.0.0.1:8080/connect/discord/start?state=...`（由 `discord_get_connect_url` 產生；需 `DISCORD_GUILD_ID`）
- Homepage, privacy policy and terms: `http://127.0.0.1:8080/`, `http://127.0.0.1:8080/privacy`, `http://127.0.0.1:8080/terms`（公開頁面，Google OAuth 同意畫面的「品牌」頁會連到這裡）

Keys are verified by the router's Key Check (`POST /internal/key-check`, router ADR 0079 and 0082): `VCR_URL` (default `https://ai.vanscoding.com`) and `VCR_SERVICE_CREDENTIAL`. Classroom API Keys and Personal API Keys both work; a pass is cached for 60 seconds, and a router that is down or slower than 3 seconds means every uncached key is refused with 「驗證服務暫時無法使用，請稍後再試」. For local work without a router, set `MCP_DEV_BYPASS_KEY` only; the server refuses to start when it is set and `FLY_APP_NAME` is present. `mcp_usage` and the Google/Discord connections live in the service's own database, `VANS_MCP_DATABASE_URL` (`vans_mcp_server`, role `vans_mcp_server_app`; router ADR 0071, 0073). Without it, usage goes to the log and Google/Discord connect is unavailable. The router's `DATABASE_URL` is not read; if it is still set, startup logs a warning. The one-off move from `neondb`: [docs/mcp-database-move.md](docs/mcp-database-move.md).

`MY_TOOLS_DIRECT` lists the accounts that get the Listed My Tools. Write each account as key kind and user id, divided by commas, for example `classroom:1234,personal:42`. When it is empty or not set, nobody gets them. An entry in another form is ignored, and startup logs a warning. The service reads the setting only at startup. The setting does not change the two shared tools `list_my_tools` and `use_my_tool`. An account on the list has the Listed My Tools and the two shared tools. For an account that is not on the list, this service does not ask any computer for its tools by itself. A call of that account with a `my_` name gets "Unknown tool".

## Tests

```powershell
uv run pytest
```

## Fly deploy

See [docs/deploy-fly.md](docs/deploy-fly.md).

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy-fly.ps1
```
