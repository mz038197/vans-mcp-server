# An Image Download Link needs no key, and the image stays only in memory

Status: proposed on 2026-12-22 for Jira VC-465. Amends the Images part and the No Device found part of ADR 0005.

A Coding Agent gets the image from `generate_image` as MCP image content. That content has no address to download the image from. Before this ADR, this service could save the file only through a connected VansPod. So an image that `generate_image` makes also comes with an Image Download Link, and the Coding Agent saves the file itself. The exception is an image above 200 MB, which has no link.

## Decision

- **No key for the download.** The class setup of VS Code does not write a key into the project. With the current setup command, the student signs in through a browser on `/mcp-oauth`. With an older one, VS Code asks the student for the key. A download command of the Coding Agent runs outside the MCP connection, so it cannot count on a key. The link itself is the permission: nobody can guess it, it gives one image, and it expires after 10 minutes. It can be used more than once in that time. This service does not write the link to its logs.
- **One answer for each link that does not work.** An expired link, a wrong link, and a link to a dropped image get the same answer.
- **Only in memory.** This service keeps the images in its own memory, 200 MB in total at most. When there is no more room, it drops the oldest image first.
- **For every caller.** The link is in each successful answer, also with `save_to_device`, unless the image is above 200 MB. This service does not try to find out which kind of agent calls. The tool description tells an agent that can run commands on the student's computer with its own terminal to use the link. The `bash` tool of this service does not count as its own terminal, because a Remote Agent has that tool too. The description tells every other agent to use `save_to_device` and not to show the link to the student.
- **No Device found.** When `generate_image` cannot find a Device and the image has a link, its message first says that the link can save the image, and then how to open VansPod. Without a link, the message is the one of ADR 0005. The other tools keep the message of ADR 0005.
- **A wait of 240 seconds for the image.** Only the image generation call waits this long. The other calls of the Cloud Tools to the router keep 60 seconds. After 240 seconds, the answer is `image_timeout`, and it tells the agent to ask the user before it tries again, because the router can still be at work on the first image.

## Considered Options

- **A download that needs the key**: rejected. The Coding Agent cannot count on a key in its commands.
- **The images in the database**: rejected. An image is needed for only a few minutes, and the database would need a cleanup.
- **Only VansPod saves the file**: rejected. A student with a Coding Agent would have to open VansPod only for this.

## Consequences

- Whoever gets the link can download that image until the link expires or this service drops the image.
- A deploy or restart drops the images. The student must make the image again.
- This is one more reason to run on exactly one machine (ADR 0005). A second machine would not have the image.
- It is not known if the host of the router closes a connection that is silent for more than 60 seconds. The test after the deploy checks this with a slow image. If the host closes it, the longer wait does not help without a change on the side of the router.
- A client can have its own, shorter limit for a tool call. For example, the Codex documentation gives a default of 60 seconds. This service cannot change that limit.
