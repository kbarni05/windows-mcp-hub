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


APP_VERSION = "3.0.0"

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
        "control_enabled": False,
        "control_policy": "strict",
    },
    "balanced": {
        "label": "Balanced (Recommended)",
        "description": "Full visual control + apps/files/clipboard, blocks PowerShell & Registry. Fluent mode (no overlay).",
        "exclude_tools": ["PowerShell", "Registry"],
        "control_enabled": False,
        "control_policy": "relaxed",
    },
    "full": {
        "label": "Full Power",
        "description": "All tools enabled including PowerShell and Registry. Fluent mode (no overlay).",
        "exclude_tools": [],
        "control_enabled": False,
        "control_policy": "relaxed",
    },
}

CONFIG_STATE_PATH = Path.home() / ".windows-mcp-hub" / "settings.json"
BACKUP_DIR = Path.home() / ".windows-mcp-hub" / "backups"
COPILOT_ENV_PATH = Path.home() / ".windows-mcp-hub" / "copilot.env"


@dataclass
class ClientTarget:
    id: str
    name: str
    config_path: Path
    description: str
    root_key: str = "mcpServers"
    format: str = "standard"  # "standard" | "vscode" | "opencode" | "toml" | "yaml"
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


def _detect_hermes_config() -> Path:
    localappdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    win_cfg = localappdata / "hermes" / "config.yaml"
    if win_cfg.exists() or win_cfg.parent.exists():
        return win_cfg
    return Path.home() / ".hermes" / "config.yaml"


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
            id="t3code",
            name="T3 Code",
            config_path=home / ".t3" / "userdata" / "settings.json",
            description="T3 Code global MCP servers (shared across providers)",
            detect_paths=[home / ".t3", localappdata / "Programs" / "t3code"],
        ),
        ClientTarget(
            id="codex",
            name="Codex CLI",
            config_path=home / ".codex" / "config.toml",
            description="OpenAI Codex CLI & desktop app (TOML config)",
            root_key="mcp_servers",
            format="toml",
            detect_paths=[home / ".codex"],
        ),
        ClientTarget(
            id="hermes",
            name="Hermes Agent",
            config_path=_detect_hermes_config(),
            description="Hermes Agent desktop/CLI (YAML mcp_servers)",
            root_key="mcp_servers",
            format="yaml",
            detect_paths=[localappdata / "hermes", home / ".hermes"],
        ),
        ClientTarget(
            id="claude-code",
            name="Claude Code",
            config_path=home / ".claude.json",
            description="Anthropic Claude Code CLI global MCP config",
            detect_paths=[home / ".claude", home / ".claude.json"],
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
            id="cline",
            name="Cline",
            config_path=appdata / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "settings" / "cline_mcp_settings.json",
            description="Cline VS Code extension MCP settings",
            detect_paths=[appdata / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev"],
        ),
        ClientTarget(
            id="roo-code",
            name="Roo Code",
            config_path=appdata / "Code" / "User" / "globalStorage" / "rooveterinaryinc.roo-cline" / "settings" / "mcp_settings.json",
            description="Roo Code VS Code extension MCP settings",
            detect_paths=[appdata / "Code" / "User" / "globalStorage" / "rooveterinaryinc.roo-cline"],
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
            id="kiro",
            name="Kiro",
            config_path=home / ".kiro" / "settings" / "mcp.json",
            description="Kiro AI IDE / CLI user MCP config",
            detect_paths=[home / ".kiro", localappdata / "Programs" / "Kiro"],
        ),
        ClientTarget(
            id="factory-droid",
            name="Factory Droid",
            config_path=home / ".factory" / "mcp.json",
            description="Factory Droid coding agent global MCP config",
            detect_paths=[home / ".factory"],
        ),
        ClientTarget(
            id="trae",
            name="Trae",
            config_path=appdata / "Trae" / "User" / "mcp.json",
            description="Trae IDE user MCP config",
            detect_paths=[appdata / "Trae", localappdata / "Programs" / "Trae"],
        ),
        ClientTarget(
            id="goose",
            name="Goose",
            config_path=appdata / "Goose" / "config.json",
            description="Block Goose Desktop MCP config",
            detect_paths=[appdata / "Goose", home / ".config" / "goose"],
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
    control_enabled: bool = False
    control_policy: str = "relaxed"  # relaxed | balanced | strict
    control_idle_timeout: float = 2.0
    exclude_tools: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_TOOLS))
    language: str = "en"
    auto_sync: bool = True
    tunnel_provider: str = "cloudflare"  # cloudflare | tailscale | ngrok
    copilot_provider: str = "openai"  # openai | gemini
    copilot_model: str = "gpt-realtime"
    copilot_voice: str = "alloy"
    copilot_fps: float = 1.5
    copilot_width: int = 1280
    copilot_quality: int = 70
    copilot_audio: bool = True
    copilot_guide_only: bool = False
    copilot_show_pill: bool = True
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
            "auto_sync": self.auto_sync,
            "tunnel_provider": self.tunnel_provider,
            "copilot_provider": self.copilot_provider,
            "copilot_model": self.copilot_model,
            "copilot_voice": self.copilot_voice,
            "copilot_fps": self.copilot_fps,
            "copilot_width": self.copilot_width,
            "copilot_quality": self.copilot_quality,
            "copilot_audio": self.copilot_audio,
            "copilot_guide_only": self.copilot_guide_only,
            "copilot_show_pill": self.copilot_show_pill,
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
                control_enabled=bool(raw.get("control_enabled", False)),
                control_policy=raw.get("control_policy", "relaxed"),
                control_idle_timeout=float(raw.get("control_idle_timeout", 2.0)),
                exclude_tools=list(raw.get("exclude_tools", DEFAULT_EXCLUDED_TOOLS)),
                language=raw.get("language", "en"),
                auto_sync=bool(raw.get("auto_sync", True)),
                tunnel_provider=str(raw.get("tunnel_provider", "cloudflare")),
                copilot_provider=str(raw.get("copilot_provider", "openai")),
                copilot_model=str(raw.get("copilot_model", "gpt-realtime")),
                copilot_voice=str(raw.get("copilot_voice", "alloy")),
                copilot_fps=float(raw.get("copilot_fps", 1.5)),
                copilot_width=int(raw.get("copilot_width", 1280)),
                copilot_quality=int(raw.get("copilot_quality", 70)),
                copilot_audio=bool(raw.get("copilot_audio", True)),
                copilot_guide_only=bool(raw.get("copilot_guide_only", False)),
                copilot_show_pill=bool(raw.get("copilot_show_pill", True)),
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
        auto_sync=bool(raw.get("auto_sync", True)),
        tunnel_provider=str(raw.get("tunnel_provider", "cloudflare")),
        copilot_provider=str(raw.get("copilot_provider", "openai")),
        copilot_model=str(raw.get("copilot_model", "gpt-realtime")),
        copilot_voice=str(raw.get("copilot_voice", "alloy")),
        copilot_fps=float(raw.get("copilot_fps", 1.5)),
        copilot_width=int(raw.get("copilot_width", 1280)),
        copilot_quality=int(raw.get("copilot_quality", 70)),
        copilot_audio=bool(raw.get("copilot_audio", True)),
        copilot_guide_only=bool(raw.get("copilot_guide_only", False)),
        copilot_show_pill=bool(raw.get("copilot_show_pill", True)),
        custom_clients=list(raw.get("custom_clients", [])),
    )
    s.ensure_defaults()
    save_settings(s)
    return s


def build_serve_args(settings: HubSettings, force_transport: Optional[str] = None) -> List[str]:
    transport = force_transport or settings.transport
    args = ["windows-mcp", "serve", "--transport", transport]
    if transport == "streamable-http":
        args += ["--host", settings.host, "--port", str(settings.port), "--stateless-http"]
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


import re

def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _build_toml_block(client: ClientTarget, settings: HubSettings) -> str:
    section = f"{client.root_key}.windows-mcp"
    if settings.transport == "streamable-http":
        url = f"http://{settings.host}:{settings.port}/mcp"
        lines = [f"[{section}]", f'url = "{_toml_escape(url)}"']
        if settings.auth_key:
            lines.append(f'http_headers = {{ Authorization = "Bearer {_toml_escape(settings.auth_key)}" }}')
        return "\n".join(lines) + "\n"

    cmd = _toml_escape(settings.uvx_path or "uvx")
    args = ", ".join(f'"{_toml_escape(a)}"' for a in build_serve_args(settings))
    return f'[{section}]\ncommand = "{cmd}"\nargs = [{args}]\n'


def _strip_toml_section(text: str, section_prefix: str) -> str:
    lines = text.splitlines(keepends=True)
    out: List[str] = []
    skip = False
    header_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    for line in lines:
        m = header_re.match(line)
        if m:
            hdr = m.group(1).strip()
            if hdr == section_prefix or hdr.startswith(section_prefix + "."):
                skip = True
                continue
            skip = False
        if not skip:
            out.append(line)
    return "".join(out).rstrip() + ("\n" if out else "")


def _build_yaml_entry(settings: HubSettings) -> str:
    if settings.transport == "streamable-http":
        url = f"http://{settings.host}:{settings.port}/mcp"
        lines = ["  windows-mcp:", f'    url: "{_toml_escape(url)}"']
        if settings.auth_key:
            lines.append("    headers:")
            lines.append(f'      Authorization: "Bearer {_toml_escape(settings.auth_key)}"')
        return "\n".join(lines) + "\n"

    cmd = _toml_escape(settings.uvx_path or "uvx")
    args = ", ".join(f'"{_toml_escape(a)}"' for a in build_serve_args(settings))
    return f'  windows-mcp:\n    command: "{cmd}"\n    args: [{args}]\n'


def _strip_yaml_mcp_entry(text: str, root_key: str, entry_name: str = "windows-mcp") -> str:
    lines = text.splitlines(keepends=True)
    out: List[str] = []
    in_root = False
    skip_entry = False
    for line in lines:
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if indent == 0 and stripped.strip() and not stripped.startswith("#"):
            in_root = stripped.startswith(f"{root_key}:")
            skip_entry = False
            out.append(line)
            continue
        if in_root:
            if indent == 2 and stripped.startswith(f"{entry_name}:"):
                skip_entry = True
                continue
            if skip_entry:
                if indent > 2 or not stripped.strip():
                    if not stripped.strip():
                        skip_entry = False
                        out.append(line)
                    continue
                skip_entry = False
        out.append(line)
    return "".join(out)


def _upsert_yaml_mcp_entry(text: str, root_key: str, entry_block: str) -> str:
    cleaned = _strip_yaml_mcp_entry(text, root_key)
    root_re = re.compile(rf"^{re.escape(root_key)}:\s*(\{{\s*\}})?\s*$", re.MULTILINE)
    m = root_re.search(cleaned)
    if m:
        start, end = m.span()
        replacement = f"{root_key}:\n{entry_block.rstrip()}"
        return cleaned[:start] + replacement + cleaned[end:]
    suffix = "\n\n" if cleaned.strip() else ""
    return f"{cleaned.rstrip()}{suffix}{root_key}:\n{entry_block}"


def generate_snippet_json(client: ClientTarget, settings: HubSettings) -> str:
    if client.format == "toml":
        return _build_toml_block(client, settings).strip()
    if client.format == "yaml":
        return f"{client.root_key}:\n{_build_yaml_entry(settings).rstrip()}"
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
        if not client.config_path.exists():
            return False
        if client.format == "toml":
            text = client.config_path.read_text(encoding="utf-8-sig")
            return bool(re.search(rf"^\s*\[{re.escape(client.root_key)}\.windows-mcp\]\s*$", text, re.MULTILINE))
        if client.format == "yaml":
            text = client.config_path.read_text(encoding="utf-8-sig")
            return bool(re.search(rf"^{re.escape(client.root_key)}:\s*$.*?^\s{{2}}windows-mcp:\s*$", text, re.MULTILINE | re.DOTALL))
        data = _read_json_file(client.config_path)
        section = data.get(client.root_key, {})
        return isinstance(section, dict) and "windows-mcp" in section
    except Exception:
        return False


def get_client_transport(client: ClientTarget) -> Optional[str]:
    try:
        if not client.config_path.exists():
            return None
        if client.format == "toml":
            text = client.config_path.read_text(encoding="utf-8-sig")
            m = re.search(rf"^\s*\[{re.escape(client.root_key)}\.windows-mcp\]\s*\n(.*?)(?=^\s*\[|\Z)", text, re.MULTILINE | re.DOTALL)
            if not m:
                return None
            return "http" if re.search(r"^\s*url\s*=", m.group(1), re.MULTILINE) else "stdio"
        if client.format == "yaml":
            text = client.config_path.read_text(encoding="utf-8-sig")
            m = re.search(rf"^\s{{2}}windows-mcp:\s*\n(.*?)(?=^\s{{0,2}}\S|\Z)", text, re.MULTILINE | re.DOTALL)
            if not m:
                return None
            return "http" if re.search(r"^\s+url:", m.group(1), re.MULTILINE) else "stdio"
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
        client.config_path.parent.mkdir(parents=True, exist_ok=True)
        if client.format == "toml":
            existing = client.config_path.read_text(encoding="utf-8-sig") if client.config_path.exists() else ""
            _backup_file(client.config_path, client.id)
            cleaned = _strip_toml_section(existing, f"{client.root_key}.windows-mcp")
            block = _build_toml_block(client, settings)
            sep = "\n" if cleaned.strip() else ""
            client.config_path.write_text(f"{cleaned}{sep}{block}", encoding="utf-8")
            return True, f"Configured windows-mcp in {client.name} (TOML)."
        if client.format == "yaml":
            existing = client.config_path.read_text(encoding="utf-8-sig") if client.config_path.exists() else ""
            _backup_file(client.config_path, client.id)
            updated = _upsert_yaml_mcp_entry(existing, client.root_key, _build_yaml_entry(settings))
            client.config_path.write_text(updated, encoding="utf-8")
            return True, f"Configured windows-mcp in {client.name} (YAML)."

        data = _read_json_file(client.config_path)
        _backup_file(client.config_path, client.id)
        section = data.get(client.root_key)
        if not isinstance(section, dict):
            section = {}
            data[client.root_key] = section

        section["windows-mcp"] = build_server_entry(client, settings)
        client.config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return True, f"Configured windows-mcp in {client.name}."
    except Exception as exc:
        return False, f"Failed for {client.name}: {exc}"


def remove_from_client(client: ClientTarget) -> Tuple[bool, str]:
    try:
        if not client.config_path.exists():
            return True, f"{client.name} has no config file."
        if client.format == "toml":
            existing = client.config_path.read_text(encoding="utf-8-sig")
            cleaned = _strip_toml_section(existing, f"{client.root_key}.windows-mcp")
            if cleaned != existing:
                _backup_file(client.config_path, client.id)
                client.config_path.write_text(cleaned, encoding="utf-8")
                return True, f"Removed windows-mcp from {client.name}."
            return True, f"windows-mcp was not present in {client.name}."
        if client.format == "yaml":
            existing = client.config_path.read_text(encoding="utf-8-sig")
            cleaned = _strip_yaml_mcp_entry(existing, client.root_key)
            if cleaned != existing:
                _backup_file(client.config_path, client.id)
                client.config_path.write_text(cleaned, encoding="utf-8")
                return True, f"Removed windows-mcp from {client.name}."
            return True, f"windows-mcp was not present in {client.name}."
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


def get_effective_summary(settings: HubSettings) -> str:
    mode = "Protected (--control)" if settings.control_enabled else "Fluent (--no-control)"
    blocked = f"Blocked: {', '.join(settings.exclude_tools)}" if settings.exclude_tools else "All tools ON"
    sync = "Auto-sync ON" if settings.auto_sync else "Manual sync"
    return f"{mode}  •  {settings.transport}  •  {sync}  •  {blocked}"


def detect_tunnel_binary(provider: str) -> Optional[str]:
    names = {
        "cloudflare": ("cloudflared", [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "cloudflared" / "cloudflared.exe", Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "cloudflared" / "cloudflared.exe"]),
        "tailscale": ("tailscale", [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"]),
        "ngrok": ("ngrok", [Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ngrok.exe"]),
    }
    cmd_name, extras = names.get(provider, ("", []))
    if cmd_name:
        found = shutil.which(cmd_name)
        if found:
            return found
    for c in extras:
        if c.exists():
            return str(c)
    return None


def start_tunnel_process(provider: str, port: int) -> subprocess.Popen:
    binary = detect_tunnel_binary(provider)
    if not binary:
        raise FileNotFoundError(f"{provider} executable not found on this PC.")
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    if provider == "cloudflare":
        cmd = [binary, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]
    elif provider == "tailscale":
        cmd = [binary, "funnel", "--bg", str(port)]
    elif provider == "ngrok":
        cmd = [binary, "http", str(port), "--log=stdout"]
    else:
        raise ValueError(f"Unknown tunnel provider: {provider}")
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=creationflags,
    )


def stop_tailscale_funnel(port: int) -> None:
    ts = detect_tunnel_binary("tailscale")
    if not ts:
        return
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        subprocess.run(
            [ts, "funnel", "--https=443", "off"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            check=False,
        )
    except Exception:
        pass


def install_cloudflared_winget() -> subprocess.Popen:
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(
        [
            "winget",
            "install",
            "--id",
            "Cloudflare.cloudflared",
            "-e",
            "--accept-package-agreements",
            "--accept-source-agreements",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=creationflags,
    )


def extract_tunnel_url(line: str) -> Optional[str]:
    """Extract a public HTTPS tunnel URL from cloudflared / tailscale / ngrok output."""
    m = re.search(r"https://[a-zA-Z0-9.-]+(?:\.trycloudflare\.com|\.ts\.net|\.ngrok-free\.app|\.ngrok\.io|\.ngrok\.app)", line)
    if m:
        return m.group(0).rstrip("/")
    return None


def load_copilot_keys() -> Dict[str, str]:
    keys = {"OPENAI_API_KEY": "", "GEMINI_API_KEY": ""}
    if COPILOT_ENV_PATH.exists():
        for line in COPILOT_ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in keys:
                keys[k] = v.strip().strip('"').strip("'")
    return keys


def save_copilot_keys(openai_key: str, gemini_key: str) -> None:
    COPILOT_ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    COPILOT_ENV_PATH.write_text(
        f"OPENAI_API_KEY={openai_key.strip()}\nGEMINI_API_KEY={gemini_key.strip()}\n",
        encoding="utf-8",
    )


def start_copilot_process(
    settings: HubSettings,
    openai_key: str,
    gemini_key: str,
    test_overlay: bool = False,
) -> subprocess.Popen:
    env = os.environ.copy()
    env["COPILOT_PROVIDER"] = settings.copilot_provider
    env["OPENAI_API_KEY"] = openai_key.strip()
    env["GEMINI_API_KEY"] = gemini_key.strip()
    if settings.copilot_provider == "gemini":
        env["GEMINI_LIVE_MODEL"] = settings.copilot_model
        env["GEMINI_VOICE"] = settings.copilot_voice
    else:
        env["OPENAI_REALTIME_MODEL"] = settings.copilot_model
        env["OPENAI_VOICE"] = settings.copilot_voice
    env["COPILOT_FPS"] = str(settings.copilot_fps)
    env["COPILOT_TARGET_WIDTH"] = str(settings.copilot_width)
    env["COPILOT_JPEG_QUALITY"] = str(settings.copilot_quality)
    env["COPILOT_AUDIO_ENABLED"] = "true" if settings.copilot_audio else "false"
    env["COPILOT_GUIDE_ONLY"] = "true" if settings.copilot_guide_only else "false"

    extra_args = ["--provider", settings.copilot_provider]
    if not settings.copilot_audio:
        extra_args.append("--no-audio")
    if settings.copilot_guide_only:
        extra_args.append("--guide-only")
    if not settings.copilot_show_pill:
        extra_args.append("--no-pill")
    if test_overlay:
        extra_args.append("--test-overlay")

    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--copilot"] + extra_args
    else:
        cmd = [sys.executable, "-m", "copilot.main"] + extra_args

    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        cwd=str(Path(__file__).parent),
        creationflags=creationflags,
    )


def open_path_in_os(path: Path) -> None:
    target = path if path.exists() else path.parent
    target.mkdir(parents=True, exist_ok=True) if not path.exists() else None
    if sys.platform == "win32":
        os.startfile(str(target))
