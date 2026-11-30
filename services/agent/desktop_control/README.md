# Desktop Control (legacy alias)

`computer.desktop_control` is now only a compatibility alias for the unified
Computer Use Runtime (`computer.runtime`). The isolated Debian/XFCE Docker
desktop, its guest agent, the Desktop Preview window and the Linux app catalog
were removed. HELIX controls the user's real Windows desktop only.

- `host_*` actions are translated to the runtime and executed on the full
  interactive Windows desktop (perception → planning → physical input →
  verification). Examples: `host_windows` → `list_windows`,
  `host_screenshot` → `screenshot`, `host_click` → `left_click`,
  `host_launch` → `launch`.
- `guest_*` actions are rejected with an explicit error; there is no isolated
  backend to fall back to.
- Prefer `computer.runtime` directly. It is the primary tool wired into the
  ReAct loop and is preflighted at the start of every computer-use task.

## Runtime behavior

- `window_hwnd=0` (the default) captures and controls the whole virtual
  desktop across all monitors, not a single window.
- A transient transparent system cursor replaces the user's pointer for the
  session, so only the orange HELIX overlay cursor is visible. The original
  cursor is restored on `stop()`, `Esc`, task cancellation and process exit.
- Each action is verified against a fresh capture; consequential actions
  return `confirmation_required` with a signed token that must be replayed
  with the identical action.
- Web pages should use `browser_control`; native apps and the general desktop
  use `computer.runtime`.

## HELIX storage

On Windows, generated data is written under `%USERPROFILE%\Desktop\helix-storage`
(or the absolute path configured by `HELIX_STORAGE_DIR`):

- `desktop`: Electron settings, pairing state and capabilities.
- `agent`: learned profile, memories, skills and browser profile.
- `models` and `bin`: local GGUF models and llama.cpp binaries.
- `cache`, `logs`, and `temp`: Electron/AI model caches, logs and temporary files.

Existing Electron settings and Python agent data are copied to the new location
on first launch without deleting their old copies.

## Tests

Run the focused agent tests from the repository root:

```powershell
python -m pytest services/agent/tests/test_desktop_control_tool.py -q
```
