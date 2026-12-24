"""Core backend for Windows-MCP Hub v2.0.

Manages:
- Detecting uvx / windows-mcp availability & version
- Built-in + custom AI client MCP config targets
- Safe JSON config read/write with automatic .bak backups & restore
- Security presets (Visual Only, Balanced, Full Power)
- Local streamable-http server lifecycle with clean process-tree shutdown
- Desktop screenshot preview & monitor/foreground-window inspection
- Scheduled login startup task status/install/uninstall via `windows-mcp`
- Profile export/import
"""

from __future__ import annotations

import ctypes
import json
import os
import secrets
import shutil
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


APP_VERSION = "2.0.0"

DEFAULT_EXCLUDED_TOOLS = ["PowerShell", "Registry"]

ALL_OPTIONAL_TOOLS = [
    "App",
    "Click",
    "Clipboard",
    "ControlStatus",
    "DisplayInventory",
    "FileSystem",
    "Move",
    "MultiEdit",
    "MultiSelect",
    "Notification",
    "PowerShell",
    "Process",
    "Registry",
    "Scrape",
    "Screenshot",
    "Scroll",
    "Shortcut",
    "Snapshot",
    "Type",
    "Wait",
    "WaitFor",
]

SECURITY_PRESETS: Dict[str, Dict[str, Any]] = {
    "visual": {
        "label": "Visual Only (Safest)",
        "description": "Screen viewing, UI tree, mouse & keyboard only. No files, processes, clipboard, shell, or registry.",
        "exclude_tools": [
            "PowerShell",
            "Registry",
            "FileSystem",
            "Process",
            "Clipboard",
            "Scrape",
            "Notification",
        ],
        "control_enabled": True,
        "control_policy": "strict",
    },
    "balanced": {
        "label": "Balanced (Recommended)",
        "description": "Full visual control + apps/files/clipboard, but blocks PowerShell & Registry.",
        "exclude_tools": ["PowerShell", "Registry"],
        "control_enabled": True,
        "control_policy": "relaxed",
    },
    "full": {
        "label": "Full Power",
        "description": "All tools enabled including PowerShell and Registry. Use only with trusted agents.",
        "exclude_tools": [],
        "control_enabled": True,
        "control_policy": "balanced",
    },
}

CONFIG_STATE_PATH = Path.home() / ".windows-mcp-hub" / "settings.json"
BACKUP_DIR = Path.home() / ".windows-mcp-hub" / "backups"


@dataclass
class ClientTarget:
    id: str
    name: str
    config_path: Path
    description: str
    root_key: str = "mcpServers"
    format: str = "standard"  # "standard" | "vscode" | "opencode"
    detect_paths: List[Path] = field(default_factory=list)
    is_custom: bool = False

    def is_config_present(self) -> bool:
        return self.config_path.exists()

    def is_app_likely_installed(self) -> bool:
        if self.is_custom:
            return self.config_path.exists() or self.config_path.parent.exists()
        if self.config_path.exists():
            return True
        if self.config_path.parent.exists():
            return True
        return any(p.exists() for p in self.detect_paths)

    def to_custom_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "config_path": str(self.config_path),
            "description": self.description,
            "root_key": self.root_key,
            "format": self.format,
        }


def get_builtin_clients() -> List[ClientTarget]:
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    localappdata = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))

    return [
        ClientTarget(
            id="antigravity",
            name="Antigravity",
            config_path=home / ".gemini" / "config" / "mcp_config.json",
            description="Google Antigravity global MCP configuration",
            detect_paths=[home / ".gemini" / "antigravity"],
        ),
        ClientTarget(
            id="claude-desktop",
            name="Claude Desktop",
            config_path=appdata / "Claude" / "claude_desktop_config.json",
            description="Anthropic Claude Desktop app",
            detect_paths=[appdata / "Claude", localappdata / "AnthropicClaude"],
        ),
        ClientTarget(
            id="cursor",
            name="Cursor",
            config_path=home / ".cursor" / "mcp.json",
            description="Cursor IDE global MCP config",
            detect_paths=[home / ".cursor", localappdata / "Programs" / "cursor"],
        ),
        ClientTarget(
            id="vscode",
            name="VS Code",
            config_path=appdata / "Code" / "User" / "mcp.json",
            description="VS Code user MCP servers config",
            root_key="servers",
            format="vscode",
            detect_paths=[appdata / "Code", localappdata / "Programs" / "Microsoft VS Code"],
        ),
        ClientTarget(
            id="windsurf",
            name="Windsurf",
            config_path=home / ".codeium" / "windsurf" / "mcp_config.json",
            description="Codeium Windsurf IDE global MCP config",
            detect_paths=[home / ".codeium" / "windsurf"],
        ),
        ClientTarget(
            id="gemini-cli",
            name="Gemini CLI",
            config_path=home / ".gemini" / "settings.json",
            description="Gemini CLI user settings MCP config",
            detect_paths=[home / ".gemini"],
        ),
        ClientTarget(
            id="opencode",
            name="OpenCode",
            config_path=home / ".config" / "opencode" / "opencode.json",
            description="OpenCode Desktop / CLI MCP config",
            root_key="mcp",
            format="opencode",
            detect_paths=[localappdata / "Programs" / "ai.opencode.desktop", home / ".config" / "opencode"],
        ),
        ClientTarget(
            id="lm-studio",
            name="LM Studio",
            config_path=home / ".lmstudio" / "mcp.json",
            description="LM Studio local model MCP config",
            detect_paths=[home / ".lmstudio"],
        ),
        ClientTarget(
            id="zed",
            name="Zed Editor",
            config_path=appdata / "Zed" / "settings.json",
            description="Zed editor context_servers config",
            root_key="context_servers",
            format="standard",
            detect_paths=[appdata / "Zed", localappdata / "Programs" / "Zed"],
        ),
    ]


@dataclass
class HubSettings:
    uvx_path: str = ""
    transport: str = "stdio"  # stdio | streamable-http
    host: str = "127.0.0.1"
    port: int = 8000
    auth_key: str = ""
    control_enabled: bool = True
    control_policy: str = "relaxed"  # relaxed | balanced | strict
    control_idle_timeout: float = 10.0
    exclude_tools: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_TOOLS))
    language: str = "en"
    custom_clients: List[dict] = field(default_factory=list)

    def ensure_defaults(self) -> None:
        if not self.uvx_path or not Path(self.uvx_path).exists():
            self.uvx_path = detect_uvx() or "uvx"
        if not self.auth_key:
            self.auth_key = secrets.token_urlsafe(24)

    def to_dict(self) -> dict:
        return {
            "version": APP_VERSION,
            "uvx_path": self.uvx_path,
            "transport": self.transport,
            "host": self.host,
            "port": self.port,
            "auth_key": self.auth_key,
            "control_enabled": self.control_enabled,
            "control_policy": self.control_policy,
            "control_idle_timeout": self.control_idle_timeout,
            "exclude_tools": self.exclude_tools,
            "language": self.language,
            "custom_clients": self.custom_clients,
        }


def get_client_targets(settings: Optional[HubSettings] = None) -> List[ClientTarget]:
    targets = get_builtin_clients()
    if settings and settings.custom_clients:
        for item in settings.custom_clients:
            try:
                targets.append(
                    ClientTarget(
                        id=str(item["id"]),
                        name=str(item["name"]),
                        config_path=Path(str(item["config_path"])).expanduser(),
                        description=str(item.get("description", "Custom MCP client")),
                        root_key=str(item.get("root_key", "mcpServers")),
                        format=str(item.get("format", "standard")),
                        is_custom=True,
                    )
                )
            except Exception:
                continue
    return targets


def detect_uvx() -> Optional[str]:
    found = shutil.which("uvx")
    if found:
        return found
    candidates = [
        Path.home() / ".local" / "bin" / "uvx.exe",
        Path.home() / ".cargo" / "bin" / "uvx.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "uv" / "uvx.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def detect_windows_mcp_cached() -> Tuple[bool, str]:
    """Quickly check whether windows-mcp is already cached by uv."""
    cache_roots = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "uv" / "cache",
        Path.home() / ".cache" / "uv",
    ]
    for root in cache_roots:
        if not root.exists():
            continue
        # Look for wheel/archive hints without deep expensive scans
        for sub in ("wheels-v5", "wheels-v4", "wheels-v3", "archive-v0", "sdists-v9"):
            p = root / sub
            if p.exists():
                try:
                    for entry in p.rglob("*windows_mcp*"):
                        return True, str(entry.name)
                except Exception:
                    continue
    return False, "Not cached yet"


def load_settings() -> HubSettings:
    if CONFIG_STATE_PATH.exists():
        try:
            raw = json.loads(CONFIG_STATE_PATH.read_text(encoding="utf-8"))
            s = HubSettings(
                uvx_path=raw.get("uvx_path", ""),
                transport=raw.get("transport", "stdio"),
                host=raw.get("host", "127.0.0.1"),
                port=int(raw.get("port", 8000)),
                auth_key=raw.get("auth_key", ""),
                control_enabled=bool(raw.get("control_enabled", True)),
                control_policy=raw.get("control_policy", "relaxed"),
                control_idle_timeout=float(raw.get("control_idle_timeout", 10.0)),
                exclude_tools=list(raw.get("exclude_tools", DEFAULT_EXCLUDED_TOOLS)),
                language=raw.get("language", "en"),
                custom_clients=list(raw.get("custom_clients", [])),
            )
            s.ensure_defaults()
            return s
        except Exception:
            pass
    s = HubSettings()
    s.ensure_defaults()
    return s


def save_settings(settings: HubSettings) -> None:
    CONFIG_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_STATE_PATH.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")


def export_profile(settings: HubSettings, destination: Path) -> None:
    destination.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")


def import_profile(source: Path) -> HubSettings:
    raw = json.loads(source.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("Invalid profile file.")
    s = HubSettings(
        uvx_path=raw.get("uvx_path", ""),
        transport=raw.get("transport", "stdio"),
        host=raw.get("host", "127.0.0.1"),
        port=int(raw.get("port", 8000)),
        auth_key=raw.get("auth_key", ""),
        control_enabled=bool(raw.get("control_enabled", True)),
        control_policy=raw.get("control_policy", "relaxed"),
        control_idle_timeout=float(raw.get("control_idle_timeout", 10.0)),
        exclude_tools=list(raw.get("exclude_tools", DEFAULT_EXCLUDED_TOOLS)),
        language=raw.get("language", "en"),
        custom_clients=list(raw.get("custom_clients", [])),
    )
    s.ensure_defaults()
    save_settings(s)
    return s


def build_serve_args(settings: HubSettings, force_transport: Optional[str] = None) -> List[str]:
    transport = force_transport or settings.transport
    args = ["windows-mcp", "serve", "--transport", transport]
    if transport == "streamable-http":
        args += ["--host", settings.host, "--port", str(settings.port)]
        if settings.auth_key:
            args += ["--auth-key", settings.auth_key]
    if settings.exclude_tools:
        args += ["--exclude-tools", ",".join(settings.exclude_tools)]
    if not settings.control_enabled:
        args.append("--no-control")
    else:
        args += ["--control-policy", settings.control_policy]
        args += ["--control-idle-timeout", str(settings.control_idle_timeout)]
    if settings.language and settings.language != "en":
        args += ["--language", settings.language]
    return args


def build_server_entry(client: ClientTarget, settings: HubSettings) -> dict:
    command = settings.uvx_path or "uvx"
    args = build_serve_args(settings)

    if settings.transport == "streamable-http":
        url = f"http://{settings.host}:{settings.port}/mcp"
        headers = {"Authorization": f"Bearer {settings.auth_key}"} if settings.auth_key else {}
        if client.format == "vscode":
            entry: dict = {"type": "http", "url": url}
            if headers:
                entry["headers"] = headers
            return entry
        if client.format == "opencode":
            entry = {"type": "remote", "url": url, "enabled": True}
            if headers:
                entry["headers"] = headers
            return entry
        entry = {"url": url}
        if headers:
            entry["headers"] = headers
        return entry

    if client.format == "vscode":
        return {"type": "stdio", "command": command, "args": args}
    if client.format == "opencode":
        return {"type": "local", "command": [command] + args, "enabled": True}
    return {"command": command, "args": args}


def generate_snippet_json(client: ClientTarget, settings: HubSettings) -> str:
    payload = {client.root_key: {"windows-mcp": build_server_entry(client, settings)}}
    return json.dumps(payload, indent=2)


def generate_cli_command(settings: HubSettings) -> str:
    if settings.transport == "streamable-http":
        url = f"http://{settings.host}:{settings.port}/mcp"
        hdr = f' --header "Authorization: Bearer {settings.auth_key}"' if settings.auth_key else ""
        return f"claude mcp add --transport http windows-mcp {url}{hdr}"
    args_str = " ".join(build_serve_args(settings, force_transport="stdio"))
    cmd = settings.uvx_path or "uvx"
    return f'claude mcp add --transport stdio windows-mcp -- "{cmd}" {args_str}'


def _backup_file(path: Path, client_id: str) -> Optional[Path]:
    if not path.exists():
        return None
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = BACKUP_DIR / f"{client_id}_{stamp}.json.bak"
        shutil.copy2(path, backup)
        return backup
    except Exception:
        return None


def _read_json_file(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def is_client_configured(client: ClientTarget) -> bool:
    try:
        data = _read_json_file(client.config_path)
        section = data.get(client.root_key, {})
        return isinstance(section, dict) and "windows-mcp" in section
    except Exception:
        return False


def get_client_transport(client: ClientTarget) -> Optional[str]:
    try:
        data = _read_json_file(client.config_path)
        section = data.get(client.root_key, {})
        entry = section.get("windows-mcp") if isinstance(section, dict) else None
        if not isinstance(entry, dict):
            return None
        if "url" in entry:
            return "http"
        return "stdio"
    except Exception:
        return None


def install_to_client(client: ClientTarget, settings: HubSettings) -> Tuple[bool, str]:
    try:
        data = _read_json_file(client.config_path)
        _backup_file(client.config_path, client.id)
        section = data.get(client.root_key)
        if not isinstance(section, dict):
            section = {}
            data[client.root_key] = section

        section["windows-mcp"] = build_server_entry(client, settings)
        client.config_path.parent.mkdir(parents=True, exist_ok=True)
        client.config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return True, f"Configured windows-mcp in {client.name}."
    except Exception as exc:
        return False, f"Failed for {client.name}: {exc}"


def remove_from_client(client: ClientTarget) -> Tuple[bool, str]:
    try:
        if not client.config_path.exists():
            return True, f"{client.name} has no config file."
        data = _read_json_file(client.config_path)
        section = data.get(client.root_key)
        if isinstance(section, dict) and "windows-mcp" in section:
            _backup_file(client.config_path, client.id)
            del section["windows-mcp"]
            client.config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            return True, f"Removed windows-mcp from {client.name}."
        return True, f"windows-mcp was not present in {client.name}."
    except Exception as exc:
        return False, f"Failed to remove from {client.name}: {exc}"


def get_active_window_title() -> str:
    if sys.platform != "win32":
        return "Unknown"
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return "(No active title)"
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return "Unknown"


def get_monitors_summary() -> List[str]:
    if sys.platform != "win32":
        return ["Primary display"]
    monitors: List[str] = []
    try:
        user32 = ctypes.windll.user32

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            ]

        MonitorEnumProc = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM
        )

        def callback(hmon, hdc, rect_ptr, lparam):
            r = rect_ptr.contents
            w = r.right - r.left
            h = r.bottom - r.top
            monitors.append(f"Display {len(monitors) + 1}: {w}x{h} @ ({r.left}, {r.top})")
            return True

        user32.EnumDisplayMonitors(0, 0, MonitorEnumProc(callback), 0)
    except Exception:
        pass
    return monitors or ["Primary display"]


def install_uv_windows() -> subprocess.Popen:
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(
        [
            "powershell",
            "-ExecutionPolicy",
            "Bypass",
            "-NoProfile",
            "-Command",
            "irm https://astral.sh/uv/install.ps1 | iex",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=creationflags,
    )


def start_http_server(settings: HubSettings) -> subprocess.Popen:
    cmd = [settings.uvx_path or "uvx"] + build_serve_args(settings, force_transport="streamable-http")
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=creationflags,
    )


def stop_process_tree(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
            return
        except Exception:
            pass
    try:
        proc.terminate()
    except Exception:
        pass


def run_warm_cache(uvx_path: str) -> subprocess.Popen:
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(
        [uvx_path, "windows-mcp", "--help"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=creationflags,
    )


def run_scheduled_task_cmd(uvx_path: str, action: str) -> subprocess.Popen:
    """action: 'install' or 'uninstall'."""
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(
        [uvx_path, "windows-mcp", action],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=creationflags,
    )


def open_path_in_os(path: Path) -> None:
    target = path if path.exists() else path.parent
    target.mkdir(parents=True, exist_ok=True) if not path.exists() else None
    if sys.platform == "win32":
        os.startfile(str(target))
