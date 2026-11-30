# HELIX subagent orchestration

## Status and scope

The desktop subagent workspace now supports attributed private and shared
conversations, image attachments, lifecycle inspection, bounded recovery, and
inactive MCP drafts. Automated checks cover the changed paths. Direct real-tool
checks with a live Google model verified the handoff, follow-up, and consecutive
delegation paths. Model-driven tool selection and the Electron visual workflow
were only partially exercised and are not fully verified.

## Persistent profiles

`services/agent/core/agent_profiles.py` owns the local profile catalog at
`<settings directory>/subagents/profiles.json`. It seeds four defaults:

| Profile | Specialty | Role | Color |
|---|---|---|---|
| Harvey | Coordination and planning | `planning` | HELIX orange |
| Joel | Software engineering and architecture | `coding` | HELIX teal |
| Flowbot | Automation, browser, repeatable workflows | `automation` | HELIX lavender |
| Eliot | Research, critical analysis, verification | `research` | HELIX green |

The catalog contains descriptions, capability labels, optional strict model
routes, and a bounded promotion history. It contains no API credentials.
Model-created profiles are capped at 100; capability lists and descriptions are
validated. `DelegateTaskTool` requires a saved `agent_id` or a `new_agent`
definition when the persistent profile catalog is available.
The desktop workspace refreshes the profile catalog on agent lifecycle events,
so newly created profiles appear without reopening the panel. Profile color and
role are shown in the roster.

## Runtime and collaboration

`AgentManager` associates each delegated task with a profile, keeps task
lifecycle records, and serializes work assigned to the same profile. Profile
conversations use stable in-process conversation IDs, so messages from direct
chat, delegated work, and peer turns share context during the running Desktop
session.

`message_subagent` sends a separate model request to another profile and returns
the reply to the sender. The main agent can also use this tool. It now also
accepts the `agent_id` returned by `delegate_task`: `AgentManager.follow_up_with_agent`
routes that adjustment to the delegated agent's own conversation, so a revision
applies to the original deliverable instead of starting an unrelated chat.
Follow-ups are restricted to the sender's direct children, never to a profile
that is already an ancestor, and cancelled agents reject them. Peer requests
have a depth limit of two to prevent unbounded cycles. Direct user-to-agent
requests use `CHAT_SUBAGENT` over the existing Desktop/Python WebSocket request
bridge. Provider outages and timeouts are returned as actionable, allowlisted
messages; raw provider exceptions, model names, and credentials are not exposed
to the renderer. Explicit model routes remain strict, so a temporary outage on
a pinned model asks the user to retry or choose another route.

Desktop request deadlines begin when a request is queued and retain their
remaining time across reconnects. If a sent request expires, Electron sends
`CANCEL_REQUEST` so the Python WebSocket handler cancels the matching request
task. Direct subagent chat allows up to 20 minutes in Desktop and the Mobile
relay path. Failed task updates carry a sanitized explanation that the Task
Manager displays; raw exception text is not forwarded.

Delegated work and direct profile chats use task progress labels for live
activity, including thinking, searching, tool execution, resource waits, and
approval waits. Direct-chat task records expose only the profile ID and generic
task description; the user's message and the agent's reply stay out of task
metadata and progress summaries.

Each profile gets a separate `UserMemoryManager` file under
`<settings directory>/subagents/memories/<profile_id>.json`. `manage_memory`
operates on the active profile scope during a subagent turn. Memory remains
local, editable from the workspace, limited to 100 entries of at most 500
characters, and rejects credential-like values. The model is instructed to
save only durable, useful information rather than ordinary messages or
one-off task details.

`promote_subagent` lets the main agent add a bounded work description and
declarative capability labels. A promotion is recorded and sent to the renderer
and operating-system notification. Promotion does not grant new tools or
permissions.

## Context handoff and consecutive agents

`services/agent/core/agent_handoff.py` builds a bounded coordination brief for
every delegated turn. `delegate_task` attaches it as `context["messages"]`, which
`SubAgent.execute` prepends to the assigned task. The brief may contain the
original request, the last eight conversation turns, durable user facts,
already-finished sibling results, prior workflow outputs, and an explicit
`context_note` from the parent. Each section is length-bounded, secret-like
literals are redacted, and the block is labelled as untrusted reference data so
a child cannot treat it as a user instruction. `include_context: false` opts out
for intentionally isolated work.

`__workflow_agent__` steps use the same builder, so a specialist in step two
receives what step one actually produced instead of only its own plain-string
task. This closes the gap where `workflow_input`/`workflow_outputs` were passed
in the context dict but never consumed by the child prompt.

`delegate_sequence` runs up to eight delegated steps one after another. Each
step receives the earlier steps' results in its task text, stopped steps are
reported explicitly, and `continue_on_failure` can be enabled for work that is
safe to attempt after a failed step. It is registered as a native tool alongside
`delegate_task` and is treated as a nested request for shared-resource leases.
The model-facing tool descriptions instruct the parent to review each child
reply, send a `message_subagent` adjustment when needed, and continue with the
remaining points of the request.

## Shared-resource queues

`ReActLoop` keeps task-scoped resource leases for the duration of a model
request, and for the full lifetime of a planned workflow task. Cancellation
releases leases; nested delegation and peer messaging temporarily release the
parent's leases so the child request can make progress. `Orchestrator` releases
planned-workflow leases on task completion.

Current resource-name classification:

- Browser: names containing `browser`, or starting with `web.` / `playwright.`
- Desktop: `computer.*`, `keyboard.*`, `mouse.*`, `screenshot_tool`, or
  `screen_capture`
- Workspace: shell tools and names containing `file`, `workspace`, `directory`,
  `terminal`, `shell`, `powershell`, or `cmd`

Wait/acquire events update task progress and the subagent panel. New tool
families should be classified before they can operate on one of these shared
resources; generic MCP/plugin tools are not automatically assigned a resource
unless their names match a rule above.

## Model and key routing

Profiles default to normal model-router selection. A user can optionally pin a
profile to one provider, model, and key slot using the key control in the
subagent panel. The UI shows configured provider/model names and slot numbers,
never key values. An explicit assignment is strict: the router does not fall
back to another provider, model, or slot if that route is unavailable.

The main agent can use `manage_subagents` to inspect its direct children,
including sanitized failure/cancellation reasons and retry eligibility.
Unexpected runtime cancellations are retried automatically up to twice; a
failed or cancelled child can also be explicitly restarted by the parent with
a changed approach. Retries are new task records, preserve the original
failure context, check for already completed side effects, and raise the
iteration budget by ten steps per recovery attempt (up to 50). Explicit user or
parent cancellations and an agent's deliberate cancellation are not retried.
`report_own_task_status` lets a child mark only its own active task completed or
cancelled; cancellation requires a reason and immediately returns control to
the parent.

`agent_group` creates in-memory shared groups from saved profiles. Members can
read attributed messages, share screenshots, and request replies from named
members; peer/group response depth is bounded to prevent unbounded cycles.
When a group request includes an image, its first available mentioned member
receives the image; remaining mentioned members receive that member's transcript
observations instead of a duplicate image.
`message_subagent` remains the private one-to-one channel. Group transcripts
and profile chat history are kept in process memory and are not persisted
across agent restarts.

Agents can call `draft_mcp_server` to save a reviewable MCP scaffold under
`<settings directory>/mcp-drafts`. The tool requires confirmation and only
writes an inactive draft; it does not execute, install, or activate the
server. Drafts containing embedded credential-like literals are rejected.
The routing view visually pairs configured key slots with profiles; a key slot
can be assigned to multiple profiles.
`ReActLoop` copies `TaskRequirements` per request so one profile's route or
vision needs cannot mutate another role's shared configuration.

## Desktop UI and request contract

The floating chat opens a dedicated Electron window at `#agents`. The window
uses the restricted preload bridge and exposes:

- All, invoked, and not-yet-invoked profile lists.
- Per-profile task status/progress, queue state, and cancellation.
- Direct turn-based chat.
- Private memory review, add, edit, and delete.
- Optional provider/model/key-slot assignment with a visual connection to
  invoked and not-invoked profiles.

Direct-chat activity is tracked per profile through task updates from the agent
runtime: the panel displays the current progress label instead of a generic
responding state. A request to one profile does not mark other profiles as
active or disable their chat input. Different profiles continue to execute
concurrently, while requests to the same profile remain serialized. Status
refreshes share an in-flight request, and the backend fetches task progress for
all returned subagents in one locked snapshot.

The Python request handler provides `GET_SUBAGENT_PROFILES`,
`GET_SUBAGENT_STATUS`, `GET_SUBAGENT_CHAT_HISTORY`, `GET_SUBAGENT_GROUPS`,
`GET_SUBAGENT_GROUP_MESSAGES`, `CREATE_SUBAGENT_GROUP`,
`SEND_SUBAGENT_GROUP_MESSAGE`, `GET_SUBAGENT_ROUTING_OPTIONS`,
`SET_SUBAGENT_ROUTE`, `CHAT_SUBAGENT`, and the four `*_SUBAGENT_MEMORY`
operations. Renderer lifecycle events pass through
`safe_subagent_lifecycle_payload`; prompts, model replies, memory contents, and
credentials are not broadcast as lifecycle metadata. Group events expose only
group identity and sender metadata; the panel loads message contents through
the scoped request bridge.

Direct chat accepts pasted or selected JPEG, PNG, WebP, and GIF images, with an
8 MB total attachment limit. Image turns are retained in the in-process profile
history and shown with Markdown-rendered replies, syntax-highlighted code
blocks, and the same quick-run/preview controls as the main chat.

## Known limitations and next work

1. Conversation turns, groups, and screenshots are retained only in process
   memory. Profile memories persist across restarts, but full transcripts do not.
2. The deterministic handoff, follow-up, and sequence paths were exercised
   directly against a live Google model, but model-driven tool selection was
   only partially successful: a delegation/follow-up smoke reached the expected
   result, while a separate model-chosen `delegate_sequence` request returned no
   tool call. Chained peer conversations and profile creation through a real
   model remain unexercised.
3. New profile proposals are generated by the model currently making the
   delegation request; the implementation does not force that request through
   a local-only model.
4. Resource classification is intentionally conservative and name-based. Add
   explicit resource metadata for new browser/desktop/workspace MCP or plugin
   tools rather than relying on naming conventions.
5. Promotion changes profile descriptions and capability labels only. Any
   future capability-to-tool mapping must retain existing permission checks and
   must not silently elevate sensitive permissions.

## Verification performed

- `python -m pytest services/agent/tests/test_agent_handoff.py
  services/agent/tests/test_delegate_task_tool.py
  services/agent/tests/test_agent_collaboration_tools.py
  services/agent/tests/test_agent_manager.py -q`: 37 passed.
- Focused recheck including `test_agent_profiles.py -q`: 50 passed. The previously
  stale expected shared-tool list now includes `request_capability`, matching the
  already-uncommitted addition to `_SHARED_AGENT_TOOLS`.
- `python -m pytest services/agent/tests -q --basetemp=<approved temp>`: 1094 passed,
  2 skipped, 8 warnings. A run without an explicit `--basetemp` reached 100% but
  failed during pytest's `%TEMP%` symlink cleanup with `PermissionError` on
  `pytest-current`; that is an environment cleanup issue, not a test failure.
- `python -m compileall` over every changed Python file: passed.
- Live provider sanity: `OpenCodeProvider.chat` returned `VERIFICATION_OK`
  with `opencode/seaglass-alpha-free`; `GoogleProvider.chat` returned
  `VERIFICATION_OK` with `gemini-3.5-flash-lite`.
- Direct real-tool smoke with the managed `AgentManager` and
  `gemini-3.5-flash-lite`: `delegate_task` returned `HANDOFF_OK`, the bounded
  brief and its explicit marker were present in the child profile conversation,
  a credential-like test value was redacted, `message_subagent` follow-up
  returned `ADJUSTED_OK`, and `delegate_sequence` completed 2/2 steps
  (`STEP_ONE_OK`, `STEP_TWO_OK`) using `research` then `analysis`.
- Model-driven ReAct smoke reached `ADJUSTED_OK` for delegation/follow-up and
  confirmed the handoff brief in the child conversation. It also produced a
  self-message validation error that the model corrected on retry. An earlier
  sequence smoke was invalidated by a tracing-wrapper bug in the verification
  harness; after correcting it, the model emitted `delegate_sequence` on its
  own and the tool returned `status=completed`, `completed_steps=2/2`, with
  `STEP_ONE_OK` and `STEP_TWO_OK`.
- Real-provider peer/profile smoke with `gemini-3.5-flash-lite`: `delegate_task`
  with `new_agent` created and persisted `VerifierA` and `ReporterB` in
  `profiles.json`; both children answered (`PROFILE_A_OK`, `PROFILE_B_OK`). A
  `message_subagent` call from the first delegated agent to `reporterb` returned
  `PEER_REPLY_OK`, and the `SUBAGENT_DIRECT_MESSAGE` event showed
  `verifiera -> reporterb`.
- The packaged runtime was rebuilt with `scripts/build-agent-runtime.ps1`.
  `agent_handoff.py`, `delegate_sequence_tool.py`, `main.py` and
  `helix-agent.exe` are present under
  `apps/desktop/agent-runtime/helix-agent/`.
- Desktop verification: `npm run typecheck --workspace=@helix/desktop` passed;
  `npm test --workspace=@helix/desktop` passed 116 tests, including the new
  `electron/subagent-ipc-wiring.test.ts`;
  `npm run build:app --workspace=@helix/desktop` passed; and
  `HELIX_SMOKE_TEST=1 npx electron .` exited 0 after the agent WebSocket became
  ready. The wiring test covers every subagent IPC channel, preload bridge
  method, direct-message forwarding to the orchestration window, graph window
  auto-management and lifecycle event subscriptions. The smoke test does not
  render a live subagent graph or exercise pointer interactions in a visible
  window.
- `git diff --check`: passed; Git emitted only existing LF/CRLF conversion
  warnings.
