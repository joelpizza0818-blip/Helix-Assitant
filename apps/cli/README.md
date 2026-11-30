# HELIX CLI

Interactive terminal client for the local HELIX agent.

```powershell
npx helix-assistant-cli
```

The CLI requires a reachable HELIX agent and a configured model provider for
AI-backed requests.

At startup, the terminal shows the HELIX logo with a centered composer. It
displays `Waiting for Helix device...` and blocks typing until the agent is
ready. After the first message, the composer switches to the wider
conversation layout. Press `Ctrl+P` or type `/commands` to open the searchable
command palette in a centered modal overlay; use `Tab` for slash-command and
skill completion. Starting the CLI reads desktop settings but does not change
them.

Tool-oriented shortcuts are available as `/computer`, `/screen`, `/shell`,
`/files`, and `/web`. They submit work through the same agent pipeline as chat,
so existing permission, confirmation, and sandbox policies still apply.
`/settings` also provides keyboard-operated toggles for boolean agent settings.

`/call` opens a full-screen animated ASCII nucleus for Live Voice. `/call-orquest`
opens one nucleus per participant, using the same nucleus and color assignment
as the desktop collaboration view. Press `m` to mute, or `Esc`/`q` to end the
call; the terminal screen and input mode are restored on exit.

## Subagents

- `/subagents` displays the ASCII profile/status panel.
- `/subagents chat <profile_id> <message>` sends a direct message to a profile.

## Browser snapshots

- `/browser open <url>` asks the agent to open a page.
- `/browser live on` enables the ASCII snapshot viewer; `/browser live off`
  disables it.

Frames are JPEG snapshots emitted after successful browser actions, not a
continuous video stream. Browser-frame routing is limited to the requesting
conversation.
