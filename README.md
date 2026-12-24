# Windows-MCP Hub

![Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4?logo=windows)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![Version](https://img.shields.io/badge/version-3.1.0-10B981)
![License](https://img.shields.io/badge/license-MIT-blue)

A modern, dark-mode **Windows GUI manager, visual screen previewer, and one-click installer** for [`windows-mcp`](https://github.com/CursorTouch/Windows-MCP) — making it effortless to give AI desktop and CLI agents visual + mouse/keyboard control on Windows.

---

## Features

- **Skydive Real-Time Co-Pilot (`copilot/` + integrated GUI tab)**
  - Live primary-monitor screen capture (`mss`, downscaled to ~1280px JPEG) + low-latency PCM16 voice I/O (`sounddevice`) streamed to **OpenAI Realtime API** or **Google Gemini Live API**.
  - **Transparent Click-Through `PyQt6` Overlay** (`copilot/overlay.py`) drawing animated highlight circles & labels (`draw_overlay`) without stealing focus or blocking mouse clicks, plus a system tray status icon (`Listening` / `Acting` / `Paused` / `Killed`).
  - **Guide vs. Act Tool Suite:** `draw_overlay`, `click`, `move_mouse`, `type_text`, `press_hotkey`, `scroll`, `yield_control` with Windows DPI-aware `CoordinateMapper`.
  - **Non-Negotiable Safety & Instant Override (`copilot/controller.py`):**
    - **Double-Esc global kill-switch:** cancels all queued actions and mutes tool execution instantly.
    - **Hardware interrupt (`pynput`):** manual mouse movement (`>50px`) or keystrokes pause automated actions for 2 seconds so the user always wins.
  - Run from the **`Co-Pilot (Skydive)`** tab in the GUI, or standalone via `python -m copilot.main` (copy `.env.example` to `.env`).
- **Dashboard & Visual Agent Preview**
  - Live KPI cards: configured AI clients, `windows-mcp` runtime cache status, active security profile, and HTTP server state.
  - **Snap Now / Snap (3s)** desktop screenshot preview showing the exact view AI agents receive, plus active window title and multi-monitor display inventory.
- **One-Click AI Client & Harness Setup (19 Built-in + Custom)**
  - Supports **JSON, TOML & YAML** configs out of the box with search + **Detected only** filter:
    - **Desktop & IDE Harnesses:** **Antigravity**, **T3 Code**, **Claude Desktop**, **Cursor**, **VS Code**, **Cline**, **Roo Code**, **Windsurf**, **Kiro**, **Trae**, **Goose**, **OpenCode**, **LM Studio**, **Zed Editor**
    - **Agent / CLI Harnesses:** **Codex CLI** *(TOML)*, **Hermes Agent** *(YAML)*, **Claude Code**, **Gemini CLI**, **Factory Droid**
  - **Add Custom Client** dialog (`standard`, `vscode`, `opencode`, `toml`, `yaml`) for any other MCP-compatible agent.
  - **Install All Detected** / **Remove All** bulk actions, **Open Config**, and automatic `.bak` backups before every config edit (`~/.windows-mcp-hub/backups`).
- **Safety Presets & Per-Tool Permissions**
  - One-click presets:
    - **Visual Only (Safest)** — screen, UI tree, mouse & keyboard only (no files, processes, clipboard, shell, or registry).
    - **Balanced (Recommended)** — visual + apps/files/clipboard, with `PowerShell` & `Registry` blocked.
    - **Full Power** — all tools enabled.
  - **Seamless Auto-Sync (ON by default):** every preset, tool, transport, or `--control` change is automatically debounced (350ms) and synced across all configured JSON/TOML/YAML clients (with `.bak` backups) — and auto-restarts the local HTTP server if running.
  - **Live Mode Banner** on the Dashboard showing active flags at a glance (`Fluent (--no-control) • stdio • Auto-sync ON • Blocked: ...`).
- **Web AI Bridge (HTTPS Tunnel for ChatGPT / Claude.ai / Web AIs)**
  - One-click HTTPS tunnel via **Cloudflare Quick Tunnel** *(free, no account needed, built-in `winget` installer)*, **Tailscale Funnel**, or **ngrok**.
  - Auto-starts the local HTTP server (`--stateless-http`) with **mandatory Bearer authentication**, displays the live `https://.../mcp` URL, and cleanly shuts everything down on exit.
- **Local HTTP Server, Autostart & Logs**
  - Switch between `stdio` and `streamable-http` (with auto-generated Bearer auth key).
  - Start/stop the local HTTP server directly from the GUI with live console output, clean process-tree shutdown, **Copy URL**, **Copy curl**, **Save/Clear Logs**, and Windows login task install/uninstall.
- **Config Snippets & Hub Profiles**
  - Copy-paste JSON snippet formatted per client, **Copy CLI command**, **Export / Import Hub Profile**, and **Open Backups**.
- **Standalone Executable + CI**
  - Compiles to a single ~19 MB `Windows-MCP-Hub.exe` with a custom multi-size icon — no Python required to run.
  - Includes a ready-to-enable GitHub Actions workflow (`docs/build-workflow.yml` — move it to `.github/workflows/build.yml` to build automatically on push/tags).

---

## Build & Install (Windows)

### Prerequisites
- Windows 10 or 11
- [`uv`](https://docs.astral.sh/uv/) (automatically installed by `build.ps1` if missing)

### 1. Build standalone `.exe`
```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```
Output: `dist\Windows-MCP-Hub.exe`

### 2. Install locally (no Admin required)
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```
Installs to `%LOCALAPPDATA%\Programs\Windows-MCP-Hub\` and creates **Start Menu** and **Desktop** shortcuts.

---

## Security Note

`windows-mcp` grants an AI agent real screen visibility and mouse/keyboard control on your unlocked Windows desktop.
- Keep `--control` enabled so you always see when an agent is acting and can interrupt it instantly.
- Use the **Visual Only** or **Balanced** preset unless you fully trust the agent with `PowerShell` and `Registry` access.
- Avoid exposing `streamable-http` beyond `127.0.0.1` without authentication and firewall/IP restrictions.

---

## Credits

- Built as a companion GUI manager for [`CursorTouch/Windows-MCP`](https://github.com/CursorTouch/Windows-MCP).
- UI built with [`CustomTkinter`](https://github.com/TomSchimansky/CustomTkinter) and [`Pillow`](https://python-pillow.org/).

## License

[MIT](LICENSE)
