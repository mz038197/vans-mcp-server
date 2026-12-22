# Vans MCP Portal

The Agent Dungeon planning and communication portal. Student agents act on a student's Google Calendar, Gmail, Tasks, and Discord through MCP tools, not through Google's raw resources.

## Language

**Calendar Event**:
An event on the student's primary Google Calendar.
_Avoid_: Appointment, meeting, Google Event resource

**Attendee**:
A person invited onto a Calendar Event, identified by email.
_Avoid_: Guest, Invitee, 邀請人, Google EventAttendee

**Attendee list**:
The complete set of Attendees on a Calendar Event. Setting it replaces the previous set; it is not a list of people to add.
_Avoid_: Invitation (the email Google sends), delta, guest list

**Local Tool**:
A tool that runs on the student's own computer. This service receives the call from the student's agent and forwards it to that student's connected VansPod, which runs it, or passes it to the student's VCStage for My Tools, and answers. This service never runs it itself.
_Avoid_: a run on this server, a tunnel to the student's computer, a Device of another student or another Class Session

**My Tool** (我的工具):
One tool that a student made in their own VCStage project, for example 登記點心. It runs only on the student's computer. An agent uses it through the Local Tools `list_my_tools` and `use_my_tool`, or as a Listed My Tool.
_Avoid_: Local Tool (My Tools are behind two of them), a tool that this service runs

**Listed My Tool** (清單上的我的工具):
One My Tool that is its own entry in this service's tool list, with the purpose and the values that the student wrote. This service shows it only to its Owner.
_Avoid_: a copy of the tool in the cloud, a tool for the whole class, a second kind of My Tool

**Owner**:
Whose Devices and calls these are: the student id and the Class Session id that the Key Check answers for a key. A call reaches a Device only when both have the same Owner. A Personal API Key has an Owner without a Class Session.
_Avoid_: the key string as the identity, a match across Class Sessions

**Cloud Tool**:
A tool that runs in this service and calls the router with the caller's own key: `web_search`, `web_fetch`, and `generate_image`. The teacher's switches and image shelf apply. It needs no Device.
_Avoid_: Local Tool, a call with the service credential

**Image Download Link** (圖片下載網址):
A short-lived address of one image that `generate_image` made. Whoever has it can download that image, and nothing else, until it expires or this service drops the image.
_Avoid_: a permanent address, an image library, `save_to_device`

**Coding Agent**:
The AI coding tool on the student's own computer, for example in VS Code. It can run commands on that computer with its own terminal, so it saves an image with the Image Download Link.
_Avoid_: Remote Agent, Local Tool

**Remote Agent**:
An agent that runs in the cloud, for example in Agent Builder. It reaches the student's computer only through this service and the student's Device: with a Local Tool, a Listed My Tool, or `save_to_device`.
_Avoid_: Coding Agent, Agent Builder (only one product of this kind)

**Device**:
One VansPod connected to this service for Local Tools, named by its computer name. It belongs to the student and Class Session that the Key Check answers for its Classroom API Key. A call reaches only a Device with the same Owner as the caller. One student may have several Devices at once. A new connection with the same Owner and computer name replaces the older one.
_Avoid_: a match by the key string, a match across Class Sessions, a new connection with another name replacing the older one
