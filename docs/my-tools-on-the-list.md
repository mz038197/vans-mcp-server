# Listed My Tools: what we know, how to test, when to turn off

ADR 0007 records the design. This file is for the person who tests it on Agent Builder. Nobody has tested it on the platform yet. Vans must agree to the deploy and to the sign-in to Agent Builder first.

## What we know, and from where

From the platform documents (API documents v1.2.2, manual V9):

- An MCP server entry belongs to a Space. With `auth_type=oauth2`, each user gives their own authorization (API chapters 9 and 17).
- An agent can use only some of the tools of an MCP server (manual, PDF page 47).
- The picker for **API tools** has the choice 全部工具（含未來新增）(manual, PDF page 75). We did not find a screenshot of the open picker for **MCP tools**.
- `max_retries` is 3 by default. The documents do not say what is repeated (API chapter 17).

From the code and our own tests: ADR 0007, "Consequences".

## What only the platform can show

| Question | We assume | If it is not true |
|---|---|---|
| Does each student get their own list? | Yes, because each student has their own authorization. | Turn off (condition 1). |
| Must someone tick each new tool? | No, or the MCP picker also has 全部工具（含未來新增）. Then choose it. | Turn off (condition 2). |
| When does the platform read the list again? | At the latest in a new chat. | If it takes longer than 10 minutes, tell the students to use `list_my_tools` for a new tool. If a new tool never appears, turn off (condition 2). |
| How long does the platform wait for a list? | Longer than 2 seconds. Its document has an example of 10 seconds, but for a connection. | Make the 2 seconds shorter. If that does not help, turn off (condition 3). |
| Does the platform accept up to 48 tools (28 and 20) and our text lengths? | Yes. | Make the limits in ADR 0007 smaller. |
| Does the agent choose the right tool? | At least as often as with the two shared tools. | Turn off (condition 5). |

## When to turn it off

Turn it off when **one** of these is true:

1. A student sees a name or a purpose of another student's tool, in Agent Builder or in an answer of the agent.
2. A new tool reaches the agent only after a teacher or an admin ticks it, or it never reaches the agent.
3. A built-in tool disappears or stops because of the list of a student.
4. A call reaches the computer of another student. This must never happen. Turn it off at once, and look for the cause before you turn it on again.
5. In the six sentences of step 7, the agent is right less often than with only the two shared tools.

To turn it off:

1. Choose a time when no class runs. The change restarts the service and drops each Device for a moment. For condition 4, do not wait.
2. Make `MY_TOOLS_DIRECT` empty.
3. Make sure that the accounts are in `MY_TOOLS_TESTERS`, so that they have the two shared tools.
4. Look at two accounts in a new chat. They must not see a name with `my_`, and `list_my_tools` and `use_my_tool` must work.

## The test with two accounts

You need two student accounts, A and B, in the same Class Session, the same Space and the same agent. Each one has its own computer with VansPod and VCStage. Do not use the data of real students.

Prepare:

1. Put the accounts in `MY_TOOLS_TESTERS`. Leave `MY_TOOLS_DIRECT` empty.
2. On A, make `order_snack` with the values `name` and `snack`, and `only_a`. Write "帳號 A" in each purpose.
3. On B, make `order_snack` with the one value `count`, and `only_b`. Write "帳號 B" in each purpose.
4. Open the MCP tool picker of the agent. Write down if it has 全部工具（含未來新增）. If it has, choose it.

Test:

1. With `MY_TOOLS_DIRECT` empty, let A and B each say the six sentences of step 7. Write down how many times the agent used the right tool.
2. Put A and B in `MY_TOOLS_DIRECT`. Open a new chat as A, and ask which tools start with `my_`. The answer must have `my_order_snack` and `my_only_a`, and nothing of B.
3. At once, do the same as B. Then do it again as A. Each one must see only their own tools. Also look at the tool list on the MCP page of the Space.
4. Let A and B use `my_order_snack` at the same time. Look at `app.db` on both computers. Each call must be only on its own computer, with its own values.
5. On A, add a tool `new_a`. Ask for it in the same chat, in a new chat, and after 10 minutes. Look in the service log for the times when the platform read the list.
6. Close VCStage on A, then VansPod, and then both. Each time, ask for the list and use a tool. The tools must stay on the list, the answer must say how to open the program, and the built-in tools must work. Then change a value of a tool on A, and use it in the old chat. VCStage must refuse it or run it with the right values.
7. Let A and B each say six sentences: three for a tool of their own, two for a tool of their own with a value missing, and one for a built-in tool. Compare with step 1.
8. Take B out of `MY_TOOLS_DIRECT`. B must not see a name with `my_` in a new chat, and `list_my_tools` and `use_my_tool` must work. A must see no change.

For each step, write down the time, the account and the result.
