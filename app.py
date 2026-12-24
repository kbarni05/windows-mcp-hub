"""Windows-MCP Hub v2.0 — Modern dark-mode GUI manager & visual inspector."""

from __future__ import annotations

import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Dict, List, Optional

import customtkinter as ctk
from PIL import Image, ImageGrab

from mcp_hub_core import (
    ALL_OPTIONAL_TOOLS,
    APP_VERSION,
    BACKUP_DIR,
    SECURITY_PRESETS,
    ClientTarget,
    HubSettings,
    detect_tunnel_binary,
    detect_uvx,
    detect_windows_mcp_cached,
    export_profile,
    extract_tunnel_url,
    generate_cli_command,
    generate_snippet_json,
    get_active_window_title,
    get_client_targets,
    get_client_transport,
    get_effective_summary,
    get_monitors_summary,
    import_profile,
    install_cloudflared_winget,
    install_to_client,
    install_uv_windows,
    is_client_configured,
    load_copilot_keys,
    load_settings,
    open_path_in_os,
    remove_from_client,
    run_scheduled_task_cmd,
    run_warm_cache,
    save_copilot_keys,
    save_settings,
    start_copilot_process,
    start_http_server,
    start_tunnel_process,
    stop_process_tree,
    stop_tailscale_funnel,
)

APP_NAME = "Windows-MCP Hub"

# Palette
MAIN_BG = "#0F1117"
SIDEBAR_BG = "#141821"
CARD_BG = "#1A1F2B"
CARD_ALT = "#212736"
BORDER = "#2B3242"
ACCENT = "#3B82F6"
ACCENT_HOVER = "#2563EB"
SUCCESS = "#10B981"
SUCCESS_HOVER = "#059669"
WARNING = "#F59E0B"
DANGER = "#EF4444"
DANGER_HOVER = "#DC2626"
TEXT = "#F3F4F6"
MUTED = "#9CA3AF"

HIGH_RISK_TOOLS = {"PowerShell", "Registry"}
MED_RISK_TOOLS = {"FileSystem", "Process", "Clipboard", "Scrape"}


def resource_path(rel_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / rel_path


class AddCustomClientDialog(ctk.CTkToplevel):
    def __init__(self, parent: "WindowsMcpHubApp", on_add) -> None:
        super().__init__(parent)
        self.on_add = on_add
        self.title("Add Custom AI Client")
        self.geometry("480x390")
        self.resizable(False, False)
        self.configure(fg_color=MAIN_BG)
        self.transient(parent)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text="Add Custom MCP Client",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=TEXT,
        ).pack(anchor="w", padx=24, pady=(20, 12))

        form = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        form.pack(fill="both", expand=True, padx=24, pady=(0, 16))

        ctk.CTkLabel(form, text="Client Name", text_color=MUTED, font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16, pady=(14, 2))
        self.name_entry = ctk.CTkEntry(form, placeholder_text="e.g. My Local Agent")
        self.name_entry.pack(fill="x", padx=16)

        ctk.CTkLabel(form, text="Config JSON Path", text_color=MUTED, font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16, pady=(12, 2))
        path_row = ctk.CTkFrame(form, fg_color="transparent")
        path_row.pack(fill="x", padx=16)
        self.path_entry = ctk.CTkEntry(path_row, placeholder_text=r"C:\Users\...\mcp.json")
        self.path_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(path_row, text="Browse", width=74, fg_color=CARD_ALT, hover_color=BORDER, command=self._browse).pack(side="right")

        row2 = ctk.CTkFrame(form, fg_color="transparent")
        row2.pack(fill="x", padx=16, pady=(12, 0))
        row2.grid_columnconfigure(0, weight=1)
        row2.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(row2, text="JSON Root Key", text_color=MUTED, font=ctk.CTkFont(size=12)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(row2, text="Format", text_color=MUTED, font=ctk.CTkFont(size=12)).grid(row=0, column=1, sticky="w", padx=(10, 0))

        self.root_entry = ctk.CTkEntry(row2)
        self.root_entry.insert(0, "mcpServers")
        self.root_entry.grid(row=1, column=0, sticky="ew", pady=(2, 0))

        self.fmt_menu = ctk.CTkOptionMenu(row2, values=["standard", "vscode", "opencode", "toml", "yaml"])
        self.fmt_menu.set("standard")
        self.fmt_menu.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(2, 0))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=24, pady=(0, 18))
        ctk.CTkButton(btn_row, text="Cancel", width=90, fg_color=CARD_ALT, hover_color=BORDER, command=self.destroy).pack(side="right", padx=(8, 0))
        ctk.CTkButton(btn_row, text="Add Client", width=110, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._submit).pack(side="right")

    def _browse(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Select or Create Client Config JSON",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if path:
            self.path_entry.delete(0, "end")
            self.path_entry.insert(0, path)

    def _submit(self) -> None:
        name = self.name_entry.get().strip()
        cfg = self.path_entry.get().strip()
        root_key = self.root_entry.get().strip() or "mcpServers"
        fmt = self.fmt_menu.get()
        if not name or not cfg:
            messagebox.showwarning("Missing Fields", "Please enter both a client name and JSON config path.", parent=self)
            return
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "custom"
        cid = f"custom-{slug}-{secrets.token_hex(2)}"
        self.on_add(
            {
                "id": cid,
                "name": name,
                "config_path": cfg,
                "description": "Custom AI client",
                "root_key": root_key,
                "format": fmt,
            }
        )
        self.destroy()


class WindowsMcpHubApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(f"{APP_NAME}  v{APP_VERSION}")
        self.geometry("1120x740")
        self.minsize(980, 660)
        self.configure(fg_color=MAIN_BG)

        icon_file = resource_path("assets/app_icon.ico")
        if icon_file.exists():
            try:
                self.iconbitmap(str(icon_file))
            except Exception:
                pass

        self.settings: HubSettings = load_settings()
        self.clients: List[ClientTarget] = get_client_targets(self.settings)
        self.server_proc: Optional[subprocess.Popen] = None
        self.tunnel_proc: Optional[subprocess.Popen] = None
        self.copilot_proc: Optional[subprocess.Popen] = None
        self.tunnel_url: str = ""
        self.copilot_keys: Dict[str, str] = load_copilot_keys()
        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.copilot_log_queue: "queue.Queue[str]" = queue.Queue()
        self._preview_ctk_img: Optional[ctk.CTkImage] = None
        self._sync_job: Optional[str] = None
        self._server_running_args: Optional[List[str]] = None

        self._client_status_labels: Dict[str, ctk.CTkLabel] = {}
        self._tool_vars: Dict[str, ctk.BooleanVar] = {}
        self._nav_buttons: Dict[str, ctk.CTkButton] = {}
        self._pages: Dict[str, ctk.CTkFrame] = {}

        self._build_layout()
        self._show_page("dashboard")
        self._refresh_all()
        self._poll_logs()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ Layout
    def _build_layout(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(self, width=238, corner_radius=0, fg_color=SIDEBAR_BG)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)

        brand_row = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand_row.pack(fill="x", padx=20, pady=(24, 2))
        ctk.CTkLabel(
            brand_row,
            text="Windows-MCP Hub",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color="#FFFFFF",
        ).pack(side="left")

        ctk.CTkLabel(
            sidebar,
            text=f"v{APP_VERSION}  •  Visual AI Manager",
            font=ctk.CTkFont(size=11),
            text_color=ACCENT,
        ).pack(anchor="w", padx=20, pady=(0, 22))

        nav_items = [
            ("dashboard", "Dashboard & Preview"),
            ("copilot", "Co-Pilot (Skydive)"),
            ("clients", "AI Clients"),
            ("webai", "Web AI Bridge"),
            ("server", "Server & Logs"),
            ("safety", "Safety & Tools"),
            ("snippet", "Config & Profiles"),
        ]
        for key, label in nav_items:
            btn = ctk.CTkButton(
                sidebar,
                text=label,
                height=40,
                anchor="w",
                corner_radius=9,
                fg_color="transparent",
                hover_color=CARD_ALT,
                text_color="#E5E7EB",
                font=ctk.CTkFont(size=13, weight="normal"),
                command=lambda k=key: self._show_page(k),
            )
            btn.pack(fill="x", padx=14, pady=3)
            self._nav_buttons[key] = btn

        ctk.CTkFrame(sidebar, fg_color="transparent").pack(fill="both", expand=True)

        # Sidebar runtime status card
        env_card = ctk.CTkFrame(sidebar, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        env_card.pack(fill="x", padx=14, pady=14)

        self.env_badge = ctk.CTkLabel(
            env_card,
            text="uvx: Checking...",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=WARNING,
        )
        self.env_badge.pack(anchor="w", padx=12, pady=(12, 2))

        self.server_badge = ctk.CTkLabel(
            env_card,
            text="HTTP Server: Stopped",
            font=ctk.CTkFont(size=11),
            text_color=MUTED,
        )
        self.server_badge.pack(anchor="w", padx=12, pady=(0, 2))

        self.copilot_badge = ctk.CTkLabel(
            env_card,
            text="Co-Pilot: Stopped",
            font=ctk.CTkFont(size=11),
            text_color=MUTED,
        )
        self.copilot_badge.pack(anchor="w", padx=12, pady=(0, 10))

        self.btn_setup_env = ctk.CTkButton(
            env_card,
            text="Verify / Warm Cache",
            height=30,
            font=ctk.CTkFont(size=11),
            fg_color=CARD_ALT,
            hover_color=BORDER,
            command=self._on_setup_env,
        )
        self.btn_setup_env.pack(fill="x", padx=10, pady=(0, 10))

        # Main content host
        self.content = ctk.CTkFrame(self, corner_radius=0, fg_color=MAIN_BG)
        self.content.grid(row=0, column=1, sticky="nsew", padx=24, pady=20)
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

        self._pages["dashboard"] = self._build_dashboard_page()
        self._pages["copilot"] = self._build_copilot_page()
        self._pages["clients"] = self._build_clients_page()
        self._pages["webai"] = self._build_webai_page()
        self._pages["server"] = self._build_server_page()
        self._pages["safety"] = self._build_safety_page()
        self._pages["snippet"] = self._build_snippet_page()

        for p in self._pages.values():
            p.grid(row=0, column=0, sticky="nsew")

    def _show_page(self, key: str) -> None:
        for k, p in self._pages.items():
            if k == key:
                p.tkraise()
                self._nav_buttons[k].configure(fg_color=ACCENT, text_color="#FFFFFF")
            else:
                self._nav_buttons[k].configure(fg_color="transparent", text_color="#D1D5DB")
        if key == "snippet":
            self._update_snippet()
        elif key == "dashboard":
            self._refresh_dashboard_cards()
        elif key == "webai":
            self._refresh_tunnel_status()

    # ------------------------------------------------------------------ Dashboard Page
    def _build_dashboard_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        hdr = ctk.CTkFrame(page, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            hdr,
            text="Dashboard",
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=TEXT,
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            hdr,
            text="Live overview, screen preview (what AI agents see), and one-click actions.",
            font=ctk.CTkFont(size=12),
            text_color=MUTED,
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        self.dash_status = ctk.CTkLabel(hdr, text="Ready.", font=ctk.CTkFont(size=12), text_color=MUTED)
        self.dash_status.grid(row=0, column=1, rowspan=2, sticky="e")

        self.dash_mode_banner = ctk.CTkLabel(
            hdr,
            text="",
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=ACCENT,
        )
        self.dash_mode_banner.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # KPI cards row
        kpi_row = ctk.CTkFrame(page, fg_color="transparent")
        kpi_row.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        for i in range(4):
            kpi_row.grid_columnconfigure(i, weight=1)

        def make_kpi(col: int, title: str):
            card = ctk.CTkFrame(kpi_row, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
            card.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0 if col == 3 else 6))
            ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=11), text_color=MUTED).pack(anchor="w", padx=14, pady=(12, 2))
            val = ctk.CTkLabel(card, text="...", font=ctk.CTkFont(size=18, weight="bold"), text_color=TEXT)
            val.pack(anchor="w", padx=14, pady=(0, 2))
            sub = ctk.CTkLabel(card, text="", font=ctk.CTkFont(size=10), text_color=MUTED)
            sub.pack(anchor="w", padx=14, pady=(0, 12))
            return val, sub

        self.kpi_clients_val, self.kpi_clients_sub = make_kpi(0, "CONFIGURED AIs")
        self.kpi_cache_val, self.kpi_cache_sub = make_kpi(1, "RUNTIME CACHE")
        self.kpi_preset_val, self.kpi_preset_sub = make_kpi(2, "SECURITY PROFILE")
        self.kpi_server_val, self.kpi_server_sub = make_kpi(3, "HTTP SERVER")

        # Lower split: Visual Preview (left) + Quick Actions & Displays (right)
        body = ctk.CTkFrame(page, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)

        # Preview Card
        prev_card = ctk.CTkFrame(body, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        prev_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        prev_card.grid_rowconfigure(1, weight=1)
        prev_card.grid_columnconfigure(0, weight=1)

        prev_top = ctk.CTkFrame(prev_card, fg_color="transparent")
        prev_top.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        ctk.CTkLabel(prev_top, text="Visual Agent Preview", font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).pack(side="left")

        ctk.CTkButton(
            prev_top,
            text="Snap Now",
            width=92,
            height=30,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            command=lambda: self._capture_preview(delay_sec=0),
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            prev_top,
            text="Snap (3s)",
            width=84,
            height=30,
            fg_color=CARD_ALT,
            hover_color=BORDER,
            command=lambda: self._capture_preview(delay_sec=3),
        ).pack(side="right")

        self.preview_label = ctk.CTkLabel(
            prev_card,
            text="Click 'Snap Now' or 'Snap (3s)' to preview\nthe exact desktop image an AI agent sees.",
            font=ctk.CTkFont(size=12),
            text_color=MUTED,
            fg_color="#0D1016",
            corner_radius=10,
        )
        self.preview_label.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 10))

        self.preview_meta = ctk.CTkLabel(
            prev_card,
            text="Active window: —",
            font=ctk.CTkFont(size=11),
            text_color=MUTED,
        )
        self.preview_meta.grid(row=2, column=0, sticky="w", padx=16, pady=(0, 12))

        # Right panel: Quick Actions + Display Inventory
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        qa_card = ctk.CTkFrame(right, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        qa_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ctk.CTkLabel(qa_card, text="Quick Actions", font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).pack(anchor="w", padx=16, pady=(14, 10))

        ctk.CTkButton(
            qa_card,
            text="Install to All Detected AI Clients",
            height=36,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            command=self._on_install_all_detected,
        ).pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkButton(
            qa_card,
            text="Apply 'Visual Only (Safest)' Preset",
            height=34,
            fg_color=CARD_ALT,
            hover_color=BORDER,
            command=lambda: self._apply_preset("visual"),
        ).pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkButton(
            qa_card,
            text="Apply 'Balanced (Recommended)' Preset",
            height=34,
            fg_color=CARD_ALT,
            hover_color=BORDER,
            command=lambda: self._apply_preset("balanced"),
        ).pack(fill="x", padx=16, pady=(0, 8))

        self.dash_btn_server = ctk.CTkButton(
            qa_card,
            text="Start Local HTTP Server",
            height=34,
            fg_color=SUCCESS,
            hover_color=SUCCESS_HOVER,
            command=self._toggle_server,
        )
        self.dash_btn_server.pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkButton(
            qa_card,
            text="Connect to Web AI (HTTPS Bridge)",
            height=34,
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            command=lambda: self._show_page("webai"),
        ).pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkButton(
            qa_card,
            text="Open Skydive Co-Pilot (Voice + Overlay)",
            height=34,
            fg_color="#0EA5E9",
            hover_color="#0284C7",
            command=lambda: self._show_page("copilot"),
        ).pack(fill="x", padx=16, pady=(0, 14))

        disp_card = ctk.CTkFrame(right, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        disp_card.grid(row=1, column=0, sticky="nsew")
        ctk.CTkLabel(disp_card, text="Detected Displays", font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).pack(anchor="w", padx=16, pady=(14, 6))

        self.displays_box = ctk.CTkTextbox(
            disp_card,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color="#0D1016",
            text_color="#E5E7EB",
            corner_radius=8,
            height=110,
        )
        self.displays_box.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        return page

    # ------------------------------------------------------------------ Co-Pilot (Skydive) Page
    def _build_copilot_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(page, text="Skydive Co-Pilot (Live Screen + Voice + Overlay)", font=ctk.CTkFont(size=23, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            page,
            text="Real-time multimodal assistant with transparent click-through PyQt6 guidance, direct OS control, Double-Esc kill-switch & 50px hardware override.",
            font=ctk.CTkFont(size=12),
            text_color=MUTED,
            wraplength=780,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(2, 12))

        cfg = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        cfg.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        cfg.grid_columnconfigure(1, weight=1)
        cfg.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(cfg, text="Provider:", text_color=MUTED).grid(row=0, column=0, padx=(16, 6), pady=(12, 6), sticky="w")
        self.cp_provider_menu = ctk.CTkOptionMenu(
            cfg,
            values=["openai", "gemini"],
            width=130,
            command=self._on_copilot_provider_change,
        )
        self.cp_provider_menu.set(self.settings.copilot_provider)
        self.cp_provider_menu.grid(row=0, column=1, pady=(12, 6), sticky="w")

        ctk.CTkLabel(cfg, text="Model:", text_color=MUTED).grid(row=0, column=2, padx=(12, 6), pady=(12, 6), sticky="w")
        self.cp_model_entry = ctk.CTkEntry(cfg, width=250)
        self.cp_model_entry.insert(0, self.settings.copilot_model)
        self.cp_model_entry.grid(row=0, column=3, padx=(0, 16), pady=(12, 6), sticky="ew")

        ctk.CTkLabel(cfg, text="API Key:", text_color=MUTED).grid(row=1, column=0, padx=(16, 6), pady=6, sticky="w")
        key_row = ctk.CTkFrame(cfg, fg_color="transparent")
        key_row.grid(row=1, column=1, columnspan=3, padx=(0, 16), pady=6, sticky="ew")
        key_row.grid_columnconfigure(0, weight=1)

        self._cp_key_hidden = True
        self.cp_key_entry = ctk.CTkEntry(key_row, show="•", placeholder_text="Stored locally in ~/.windows-mcp-hub/copilot.env")
        active_key = (
            self.copilot_keys.get("GEMINI_API_KEY", "")
            if self.settings.copilot_provider == "gemini"
            else self.copilot_keys.get("OPENAI_API_KEY", "")
        )
        if active_key:
            self.cp_key_entry.insert(0, active_key)
        self.cp_key_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.btn_cp_reveal = ctk.CTkButton(key_row, text="Show", width=62, height=28, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_toggle_cp_key)
        self.btn_cp_reveal.grid(row=0, column=1)

        # Tuning row
        tune = ctk.CTkFrame(cfg, fg_color="transparent")
        tune.grid(row=2, column=0, columnspan=4, sticky="ew", padx=16, pady=6)

        ctk.CTkLabel(tune, text="Voice:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.cp_voice_entry = ctk.CTkEntry(tune, width=90)
        self.cp_voice_entry.insert(0, self.settings.copilot_voice)
        self.cp_voice_entry.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(tune, text="FPS:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.cp_fps_entry = ctk.CTkEntry(tune, width=54)
        self.cp_fps_entry.insert(0, str(self.settings.copilot_fps))
        self.cp_fps_entry.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(tune, text="Width:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.cp_width_entry = ctk.CTkEntry(tune, width=64)
        self.cp_width_entry.insert(0, str(self.settings.copilot_width))
        self.cp_width_entry.pack(side="left", padx=(0, 14))

        self.cp_audio_var = ctk.BooleanVar(value=self.settings.copilot_audio)
        ctk.CTkCheckBox(tune, text="Voice I/O", variable=self.cp_audio_var).pack(side="left", padx=(0, 12))

        self.cp_guide_var = ctk.BooleanVar(value=self.settings.copilot_guide_only)
        ctk.CTkCheckBox(tune, text="Guide-Only", variable=self.cp_guide_var).pack(side="left", padx=(0, 12))

        self.cp_pill_var = ctk.BooleanVar(value=self.settings.copilot_show_pill)
        ctk.CTkCheckBox(tune, text="Status Pill", variable=self.cp_pill_var).pack(side="left")

        # Action row
        act = ctk.CTkFrame(cfg, fg_color="transparent")
        act.grid(row=3, column=0, columnspan=4, sticky="ew", padx=16, pady=(6, 14))

        self.btn_start_cp = ctk.CTkButton(act, text="Start Co-Pilot", height=36, fg_color="#0EA5E9", hover_color="#0284C7", command=self._on_start_copilot)
        self.btn_start_cp.pack(side="left", padx=(0, 8))

        self.btn_stop_cp = ctk.CTkButton(act, text="Stop", height=36, width=80, fg_color=DANGER, hover_color=DANGER_HOVER, state="disabled", command=self._on_stop_copilot)
        self.btn_stop_cp.pack(side="left", padx=(0, 8))

        ctk.CTkButton(act, text="Test Visual Overlay", height=36, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_test_copilot_overlay).pack(side="left", padx=(0, 14))

        ctk.CTkLabel(
            act,
            text="Safety: Double-Esc = Kill-Switch  •  Mouse >50px / Keystroke = 2s Auto-Pause",
            font=ctk.CTkFont(size=11),
            text_color=WARNING,
        ).pack(side="right")

        # Live Co-Pilot Console
        log_card = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        log_card.grid(row=3, column=0, sticky="nsew")
        log_card.grid_rowconfigure(1, weight=1)
        log_card.grid_columnconfigure(0, weight=1)

        lhdr = ctk.CTkFrame(log_card, fg_color="transparent")
        lhdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        ctk.CTkLabel(lhdr, text="Co-Pilot Live Feed (Status / Transcript / Tool Calls)", font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT).pack(side="left")
        ctk.CTkButton(lhdr, text="Clear", width=64, height=26, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_clear_cp_logs).pack(side="right")

        self.cp_log_box = ctk.CTkTextbox(
            log_card,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color="#0B0E13",
            text_color="#E5E7EB",
            corner_radius=8,
        )
        self.cp_log_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self._append_cp_log("Co-Pilot ready. Click 'Test Visual Overlay' to verify the transparent PyQt6 overlay, or enter an OpenAI/Gemini API key and click 'Start Co-Pilot'.\n")

        return page

    # ------------------------------------------------------------------ Clients Page
    def _build_clients_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(header, text="AI Clients & Harnesses", font=ctk.CTkFont(size=24, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text="19 built-in harnesses (JSON, TOML & YAML) with automatic .bak backups before any edit.",
            font=ctk.CTkFont(size=12),
            text_color=MUTED,
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        right_hdr = ctk.CTkFrame(header, fg_color="transparent")
        right_hdr.grid(row=0, column=1, rowspan=2, sticky="e")

        ctk.CTkLabel(right_hdr, text="Transport:", font=ctk.CTkFont(size=12), text_color=MUTED).pack(side="left", padx=(0, 8))
        self.transport_seg = ctk.CTkSegmentedButton(
            right_hdr,
            values=["stdio", "streamable-http"],
            command=self._on_transport_change,
        )
        self.transport_seg.set(self.settings.transport)
        self.transport_seg.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            right_hdr,
            text="+ Add Custom",
            width=110,
            height=30,
            fg_color=CARD_ALT,
            hover_color=BORDER,
            command=self._on_add_custom_client,
        ).pack(side="left")

        filter_row = ctk.CTkFrame(page, fg_color="transparent")
        filter_row.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.client_search_entry = ctk.CTkEntry(
            filter_row,
            placeholder_text="Search harnesses (e.g. T3 Code, Codex, Hermes, Cline, Cursor)...",
            height=32,
        )
        self.client_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.client_search_entry.bind("<KeyRelease>", lambda _: self._render_client_cards())

        self.detected_only_var = ctk.BooleanVar(value=False)
        ctk.CTkSwitch(
            filter_row,
            text="Detected only",
            variable=self.detected_only_var,
            command=self._render_client_cards,
        ).pack(side="right")

        self.clients_scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.clients_scroll.grid(row=2, column=0, sticky="nsew")
        self.clients_scroll.grid_columnconfigure(0, weight=1)

        self._render_client_cards()

        footer = ctk.CTkFrame(page, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", pady=(10, 0))

        self.status_bar = ctk.CTkLabel(footer, text="Ready.", font=ctk.CTkFont(size=12), text_color=MUTED)
        self.status_bar.pack(side="left")

        ctk.CTkButton(footer, text="Refresh", width=80, height=30, fg_color=CARD_ALT, hover_color=BORDER, command=self._refresh_all).pack(side="right", padx=(6, 0))
        ctk.CTkButton(footer, text="Remove All", width=96, height=30, fg_color=CARD_ALT, hover_color=DANGER_HOVER, command=self._on_remove_all).pack(side="right", padx=(6, 0))
        ctk.CTkButton(footer, text="Install All Detected", width=136, height=30, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._on_install_all_detected).pack(side="right")

        return page

    def _render_client_cards(self) -> None:
        for w in self.clients_scroll.winfo_children():
            w.destroy()
        self._client_status_labels.clear()
        self.clients = get_client_targets(self.settings)

        query = self.client_search_entry.get().strip().lower() if hasattr(self, "client_search_entry") else ""
        detected_only = bool(self.detected_only_var.get()) if hasattr(self, "detected_only_var") else False

        visible = []
        for c in self.clients:
            if query and query not in c.name.lower() and query not in c.description.lower() and query not in c.id.lower():
                continue
            if detected_only and not (c.is_app_likely_installed() or is_client_configured(c)):
                continue
            visible.append(c)

        # Put configured & detected harnesses first for easy access
        visible.sort(key=lambda c: (0 if is_client_configured(c) else (1 if c.is_app_likely_installed() else 2), c.name.lower()))

        for idx, client in enumerate(visible):
            card = ctk.CTkFrame(self.clients_scroll, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
            card.grid(row=idx, column=0, sticky="ew", pady=5)
            card.grid_columnconfigure(0, weight=1)

            left = ctk.CTkFrame(card, fg_color="transparent")
            left.grid(row=0, column=0, sticky="w", padx=16, pady=12)

            title_row = ctk.CTkFrame(left, fg_color="transparent")
            title_row.pack(anchor="w")

            ctk.CTkLabel(title_row, text=client.name, font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).pack(side="left")
            if client.is_custom:
                ctk.CTkLabel(title_row, text="CUSTOM", font=ctk.CTkFont(size=9, weight="bold"), text_color=ACCENT).pack(side="left", padx=(8, 0))
            elif client.format in ("toml", "yaml"):
                ctk.CTkLabel(title_row, text=client.format.upper(), font=ctk.CTkFont(size=9, weight="bold"), text_color=WARNING).pack(side="left", padx=(8, 0))

            status_lbl = ctk.CTkLabel(title_row, text="...", font=ctk.CTkFont(size=11, weight="bold"), text_color=MUTED)
            status_lbl.pack(side="left", padx=(10, 0))
            self._client_status_labels[client.id] = status_lbl

            ctk.CTkLabel(
                left,
                text=f"{client.description}  •  {client.config_path}",
                font=ctk.CTkFont(size=11),
                text_color=MUTED,
            ).pack(anchor="w", pady=(2, 0))

            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.grid(row=0, column=1, sticky="e", padx=14, pady=12)

            ctk.CTkButton(btns, text="Open", width=56, height=30, fg_color=CARD_ALT, hover_color=BORDER, command=lambda c=client: open_path_in_os(c.config_path)).pack(side="left", padx=3)
            ctk.CTkButton(btns, text="Install", width=72, height=30, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=lambda c=client: self._on_install_client(c)).pack(side="left", padx=3)
            ctk.CTkButton(btns, text="Remove", width=70, height=30, fg_color=CARD_ALT, hover_color=DANGER_HOVER, command=lambda c=client: self._on_remove_client(c)).pack(side="left", padx=3)
            if client.is_custom:
                ctk.CTkButton(btns, text="✕", width=32, height=30, fg_color=CARD_ALT, hover_color=DANGER_HOVER, command=lambda c=client: self._on_delete_custom_client(c)).pack(side="left", padx=3)

        self._refresh_clients()

    # ------------------------------------------------------------------ Web AI Bridge Page
    def _build_webai_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(page, text="Web AI Bridge (HTTPS Tunnel)", font=ctk.CTkFont(size=24, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            page,
            text="Expose Windows-MCP over a temporary HTTPS URL with mandatory Bearer Auth so ChatGPT, Claude.ai, or any web AI can connect.",
            font=ctk.CTkFont(size=12),
            text_color=MUTED,
            wraplength=760,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(2, 12))

        ctrl = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        ctrl.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        ctrl.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(ctrl, text="Tunnel provider:", text_color=MUTED).grid(row=0, column=0, padx=(16, 8), pady=(14, 8), sticky="w")
        self.tunnel_provider_menu = ctk.CTkOptionMenu(
            ctrl,
            values=["cloudflare", "tailscale", "ngrok"],
            width=160,
            command=self._on_tunnel_provider_change,
        )
        self.tunnel_provider_menu.set(self.settings.tunnel_provider)
        self.tunnel_provider_menu.grid(row=0, column=1, pady=(14, 8), sticky="w")

        self.tunnel_bin_badge = ctk.CTkLabel(ctrl, text="Checking...", font=ctk.CTkFont(size=12, weight="bold"), text_color=WARNING)
        self.tunnel_bin_badge.grid(row=0, column=2, padx=12, pady=(14, 8), sticky="e")

        self.btn_install_cf = ctk.CTkButton(
            ctrl,
            text="Install cloudflared",
            width=136,
            height=28,
            fg_color=CARD_ALT,
            hover_color=BORDER,
            command=self._on_install_cloudflared,
        )
        self.btn_install_cf.grid(row=0, column=3, padx=(0, 16), pady=(14, 8), sticky="e")

        url_row = ctk.CTkFrame(ctrl, fg_color="transparent")
        url_row.grid(row=1, column=0, columnspan=4, sticky="ew", padx=16, pady=(4, 10))
        url_row.grid_columnconfigure(0, weight=1)

        self.tunnel_url_entry = ctk.CTkEntry(url_row, placeholder_text="Public HTTPS URL will appear here when started...", font=ctk.CTkFont(family="Consolas", size=12))
        self.tunnel_url_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(url_row, text="Copy URL", width=92, height=30, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._on_copy_tunnel_url).grid(row=0, column=1, padx=(0, 6))
        ctk.CTkButton(url_row, text="Copy Auth Header", width=130, height=30, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_copy_auth_header).grid(row=0, column=2)

        actions = ctk.CTkFrame(ctrl, fg_color="transparent")
        actions.grid(row=2, column=0, columnspan=4, sticky="ew", padx=16, pady=(0, 14))

        self.btn_start_tunnel = ctk.CTkButton(
            actions,
            text="Start Web AI Bridge",
            height=36,
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            command=self._on_start_tunnel,
        )
        self.btn_start_tunnel.pack(side="left", padx=(0, 8))

        self.btn_stop_tunnel = ctk.CTkButton(
            actions,
            text="Stop Bridge",
            height=36,
            width=110,
            fg_color=DANGER,
            hover_color=DANGER_HOVER,
            state="disabled",
            command=self._on_stop_tunnel,
        )
        self.btn_stop_tunnel.pack(side="left", padx=(0, 14))

        self.tunnel_state_lbl = ctk.CTkLabel(actions, text="Offline", font=ctk.CTkFont(size=12, weight="bold"), text_color=MUTED)
        self.tunnel_state_lbl.pack(side="left")

        guide = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        guide.grid(row=3, column=0, sticky="nsew")
        guide.grid_rowconfigure(1, weight=1)
        guide.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(guide, text="How to connect a web AI", font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 6))

        guide_text = (
            "1. Pick a provider:\n"
            "   • cloudflare — FREE, no account needed, instant https://*.trycloudflare.com/mcp URL (best for quick use).\n"
            "   • tailscale  — Uses your installed Tailscale Funnel for a stable https://*.ts.net/mcp URL.\n"
            "   • ngrok      — Uses ngrok if you already have it configured.\n\n"
            "2. Click 'Start Web AI Bridge'. It auto-starts the local HTTP server (--stateless-http) with Bearer auth.\n\n"
            "3. Paste the Public URL into your web AI:\n"
            "   • Claude.ai (Web): Settings → Connectors → Add custom connector → paste URL.\n"
            "   • ChatGPT (Web):   Settings → Apps & Connectors → Developer mode → Create → paste URL.\n"
            "   • Remote MCP apps: Use the URL + click 'Copy Auth Header' for Bearer authentication.\n\n"
            "Safety reminder:\n"
            "   • Keep PowerShell & Registry disabled (Balanced / Visual Only preset) when exposing to web AIs.\n"
            "   • Closing Windows-MCP Hub automatically stops the tunnel and local HTTP server."
        )
        gt = ctk.CTkTextbox(guide, font=ctk.CTkFont(family="Consolas", size=12), fg_color="#0B0E13", text_color="#E5E7EB", corner_radius=8)
        gt.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 14))
        gt.insert("1.0", guide_text)
        gt.configure(state="disabled")

        return page

    # ------------------------------------------------------------------ Server Page
    def _build_server_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(page, text="HTTP Server, Autostart & Logs", font=ctk.CTkFont(size=24, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", pady=(0, 12))

        ctrl_card = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        ctrl_card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        ctrl_card.grid_columnconfigure(1, weight=1)
        ctrl_card.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(ctrl_card, text="Host:", text_color=MUTED).grid(row=0, column=0, padx=(16, 6), pady=12, sticky="w")
        self.host_entry = ctk.CTkEntry(ctrl_card, width=160)
        self.host_entry.insert(0, self.settings.host)
        self.host_entry.grid(row=0, column=1, pady=12, sticky="w")

        ctk.CTkLabel(ctrl_card, text="Port:", text_color=MUTED).grid(row=0, column=2, padx=(16, 6), pady=12, sticky="w")
        self.port_entry = ctk.CTkEntry(ctrl_card, width=100)
        self.port_entry.insert(0, str(self.settings.port))
        self.port_entry.grid(row=0, column=3, pady=12, sticky="w")

        ctk.CTkLabel(ctrl_card, text="Auth Key:", text_color=MUTED).grid(row=1, column=0, padx=(16, 6), pady=(0, 12), sticky="w")
        self.auth_entry = ctk.CTkEntry(ctrl_card, width=320)
        self.auth_entry.insert(0, self.settings.auth_key)
        self.auth_entry.grid(row=1, column=1, columnspan=2, pady=(0, 12), sticky="ew")

        key_btns = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        key_btns.grid(row=1, column=3, padx=(8, 16), pady=(0, 12), sticky="w")
        ctk.CTkButton(key_btns, text="Regen", width=64, height=28, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_regen_key).pack(side="left", padx=(0, 6))
        ctk.CTkButton(key_btns, text="Copy", width=60, height=28, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_copy_auth_key).pack(side="left")

        btn_row = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        btn_row.grid(row=2, column=0, columnspan=4, sticky="ew", padx=16, pady=(0, 14))

        self.btn_start_server = ctk.CTkButton(btn_row, text="Start Server", height=34, fg_color=SUCCESS, hover_color=SUCCESS_HOVER, command=self._on_start_server)
        self.btn_start_server.pack(side="left", padx=(0, 6))

        self.btn_stop_server = ctk.CTkButton(btn_row, text="Stop", height=34, width=76, fg_color=DANGER, hover_color=DANGER_HOVER, state="disabled", command=self._on_stop_server)
        self.btn_stop_server.pack(side="left", padx=(0, 6))

        ctk.CTkButton(btn_row, text="Copy URL", height=34, width=90, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_copy_endpoint).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="Copy curl", height=34, width=90, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_copy_curl).pack(side="left", padx=(0, 12))

        ctk.CTkButton(btn_row, text="Login Task +", height=34, width=102, fg_color=CARD_ALT, hover_color=ACCENT_HOVER, command=lambda: self._on_task_action("install")).pack(side="right", padx=(6, 0))
        ctk.CTkButton(btn_row, text="Login Task −", height=34, width=102, fg_color=CARD_ALT, hover_color=DANGER_HOVER, command=lambda: self._on_task_action("uninstall")).pack(side="right")

        log_wrap = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        log_wrap.grid(row=2, column=0, sticky="nsew")
        log_wrap.grid_rowconfigure(1, weight=1)
        log_wrap.grid_columnconfigure(0, weight=1)

        log_hdr = ctk.CTkFrame(log_wrap, fg_color="transparent")
        log_hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        ctk.CTkLabel(log_hdr, text="Live Console", font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT).pack(side="left")
        ctk.CTkButton(log_hdr, text="Clear", width=64, height=26, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_clear_logs).pack(side="right", padx=(6, 0))
        ctk.CTkButton(log_hdr, text="Save Log", width=76, height=26, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_save_logs).pack(side="right")

        self.log_box = ctk.CTkTextbox(
            log_wrap,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color="#0B0E13",
            text_color="#E5E7EB",
            corner_radius=8,
        )
        self.log_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self._append_log(f"Windows-MCP Hub v{APP_VERSION} ready.\n")

        return page

    # ------------------------------------------------------------------ Safety Page
    def _build_safety_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(3, weight=1)
        page.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(page, text="Safety Presets & Tools", font=ctk.CTkFont(size=24, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", pady=(0, 12))

        # Preset buttons row
        preset_row = ctk.CTkFrame(page, fg_color="transparent")
        preset_row.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        for i in range(3):
            preset_row.grid_columnconfigure(i, weight=1)

        colors = {"visual": SUCCESS, "balanced": ACCENT, "full": WARNING}
        for col, (pid, meta) in enumerate(SECURITY_PRESETS.items()):
            pcard = ctk.CTkFrame(preset_row, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
            pcard.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0 if col == 2 else 6))
            ctk.CTkLabel(pcard, text=meta["label"], font=ctk.CTkFont(size=14, weight="bold"), text_color=colors[pid]).pack(anchor="w", padx=14, pady=(12, 4))
            ctk.CTkLabel(pcard, text=meta["description"], font=ctk.CTkFont(size=11), text_color=MUTED, wraplength=240, justify="left").pack(anchor="w", padx=14, pady=(0, 10))
            ctk.CTkButton(
                pcard,
                text="Apply Preset",
                height=30,
                fg_color=CARD_ALT,
                hover_color=BORDER,
                command=lambda k=pid: self._apply_preset(k),
            ).pack(fill="x", padx=14, pady=(0, 12))

        opt_card = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        opt_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))

        self.control_var = ctk.BooleanVar(value=self.settings.control_enabled)
        ctk.CTkSwitch(
            opt_card,
            text="Show glowing overlay & pause when I move mouse/type (--control; OFF = fluent mode)",
            variable=self.control_var,
            command=lambda: self._save_safety_settings(trigger_sync=True),
        ).pack(anchor="w", padx=16, pady=(12, 6))

        self.auto_sync_var = ctk.BooleanVar(value=self.settings.auto_sync)
        ctk.CTkSwitch(
            opt_card,
            text="Auto-sync changes to all configured AI clients & restart running HTTP server",
            variable=self.auto_sync_var,
            command=lambda: self._save_safety_settings(trigger_sync=True),
        ).pack(anchor="w", padx=16, pady=(0, 8))

        row = ctk.CTkFrame(opt_card, fg_color="transparent")
        row.pack(anchor="w", padx=16, pady=(0, 12))

        ctk.CTkLabel(row, text="Policy:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.policy_menu = ctk.CTkOptionMenu(row, values=["relaxed", "balanced", "strict"], width=110, command=lambda _: self._save_safety_settings())
        self.policy_menu.set(self.settings.control_policy)
        self.policy_menu.pack(side="left", padx=(0, 18))

        ctk.CTkLabel(row, text="Idle timeout (s):", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.idle_entry = ctk.CTkEntry(row, width=68)
        self.idle_entry.insert(0, str(self.settings.control_idle_timeout))
        self.idle_entry.pack(side="left", padx=(0, 18))

        ctk.CTkLabel(row, text="Language:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.lang_menu = ctk.CTkOptionMenu(row, values=["en", "auto", "hu", "de", "es", "fr", "zh-CN"], width=95, command=lambda _: self._save_safety_settings())
        self.lang_menu.set(self.settings.language)
        self.lang_menu.pack(side="left", padx=(0, 18))

        ctk.CTkButton(
            row,
            text="Sync to Configured AIs",
            height=28,
            width=164,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            command=self._on_sync_configured,
        ).pack(side="left")

        tools_card = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        tools_card.grid(row=3, column=0, sticky="nsew")
        tools_card.grid_rowconfigure(1, weight=1)
        tools_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            tools_card,
            text="Checked = ENABLED.  Color guide: Red = system/high risk, Amber = files/process/clipboard, White = visual/input.",
            font=ctk.CTkFont(size=11),
            text_color=MUTED,
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 6))

        grid_frame = ctk.CTkScrollableFrame(tools_card, fg_color="transparent")
        grid_frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

        cols = 3
        for i, tool_name in enumerate(ALL_OPTIONAL_TOOLS):
            enabled = tool_name not in self.settings.exclude_tools
            var = ctk.BooleanVar(value=enabled)
            self._tool_vars[tool_name] = var
            tcolor = DANGER if tool_name in HIGH_RISK_TOOLS else (WARNING if tool_name in MED_RISK_TOOLS else TEXT)
            cb = ctk.CTkCheckBox(
                grid_frame,
                text=tool_name,
                text_color=tcolor,
                variable=var,
                command=self._save_safety_settings,
            )
            cb.grid(row=i // cols, column=i % cols, sticky="w", padx=16, pady=6)

        return page

    # ------------------------------------------------------------------ Snippet & Profiles Page
    def _build_snippet_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(page, text="Config Snippets & Profiles", font=ctk.CTkFont(size=24, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", pady=(0, 10))

        top = ctk.CTkFrame(page, fg_color="transparent")
        top.grid(row=1, column=0, sticky="ew", pady=(0, 10))

        ctk.CTkLabel(top, text="Client format:", text_color=MUTED).pack(side="left", padx=(0, 8))
        self.snippet_client_menu = ctk.CTkOptionMenu(top, values=[c.name for c in self.clients], command=lambda _: self._update_snippet())
        self.snippet_client_menu.set(self.clients[0].name)
        self.snippet_client_menu.pack(side="left")

        self.btn_copy_snippet = ctk.CTkButton(top, text="Copy JSON", width=102, height=30, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._on_copy_snippet)
        self.btn_copy_snippet.pack(side="right", padx=(6, 0))
        ctk.CTkButton(top, text="Copy CLI Cmd", width=106, height=30, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_copy_cli).pack(side="right")

        self.snippet_box = ctk.CTkTextbox(
            page,
            font=ctk.CTkFont(family="Consolas", size=13),
            fg_color="#0B0E13",
            text_color="#E5E7EB",
            corner_radius=10,
            border_width=1,
            border_color=BORDER,
        )
        self.snippet_box.grid(row=2, column=0, sticky="nsew", pady=(0, 12))

        prof_card = ctk.CTkFrame(page, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=BORDER)
        prof_card.grid(row=3, column=0, sticky="ew")
        ctk.CTkLabel(prof_card, text="Hub Profile & Backups", font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXT).pack(side="left", padx=16, pady=12)
        ctk.CTkButton(prof_card, text="Open Backups", width=116, height=30, fg_color=CARD_ALT, hover_color=BORDER, command=lambda: open_path_in_os(BACKUP_DIR)).pack(side="right", padx=(6, 14), pady=12)
        ctk.CTkButton(prof_card, text="Import Profile", width=112, height=30, fg_color=CARD_ALT, hover_color=BORDER, command=self._on_import_profile).pack(side="right", padx=6, pady=12)
        ctk.CTkButton(prof_card, text="Export Profile", width=112, height=30, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._on_export_profile).pack(side="right", padx=6, pady=12)

        self._update_snippet()
        return page

    # ------------------------------------------------------------------ Helpers / State
    def _set_status(self, text: str, color: str = MUTED) -> None:
        self.status_bar.configure(text=text, text_color=color)
        self.dash_status.configure(text=text, text_color=color)

    def _append_log(self, msg: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _detect_current_preset_label(self) -> str:
        excluded = set(self.settings.exclude_tools)
        for pid, meta in SECURITY_PRESETS.items():
            if excluded == set(meta["exclude_tools"]):
                return meta["label"].split(" ")[0]
        return "Custom"

    def _refresh_all(self) -> None:
        uvx = detect_uvx()
        if uvx:
            self.settings.uvx_path = uvx
            save_settings(self.settings)
            self.env_badge.configure(text="uvx: Ready", text_color=SUCCESS)
        else:
            self.env_badge.configure(text="uvx: Missing", text_color=DANGER)

        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._refresh_displays()

    def _refresh_clients(self) -> None:
        for client in self.clients:
            lbl = self._client_status_labels.get(client.id)
            if not lbl:
                continue
            if is_client_configured(client):
                tr = get_client_transport(client) or "stdio"
                lbl.configure(text=f"● CONFIGURED ({tr})", text_color=SUCCESS)
            elif client.is_app_likely_installed():
                lbl.configure(text="○ Detected", text_color=WARNING)
            else:
                lbl.configure(text="○ Not found", text_color=MUTED)

    def _refresh_dashboard_cards(self) -> None:
        configured = sum(1 for c in self.clients if is_client_configured(c))
        detected = sum(1 for c in self.clients if c.is_app_likely_installed())
        self.kpi_clients_val.configure(text=f"{configured} / {detected}", text_color=SUCCESS if configured > 0 else WARNING)
        self.kpi_clients_sub.configure(text=f"{len(self.clients)} total supported")

        cached, detail = detect_windows_mcp_cached()
        self.kpi_cache_val.configure(text="Cached" if cached else "Not cached", text_color=SUCCESS if cached else WARNING)
        self.kpi_cache_sub.configure(text=detail[:28])

        preset_lbl = self._detect_current_preset_label()
        pcolor = SUCCESS if preset_lbl == "Visual" else (ACCENT if preset_lbl == "Balanced" else WARNING)
        self.kpi_preset_val.configure(text=preset_lbl, text_color=pcolor)
        enabled_count = len(ALL_OPTIONAL_TOOLS) - len(self.settings.exclude_tools)
        self.kpi_preset_sub.configure(text=f"{enabled_count}/{len(ALL_OPTIONAL_TOOLS)} tools enabled")

        if self.server_proc is not None and self.server_proc.poll() is None:
            self.kpi_server_val.configure(text="Running", text_color=SUCCESS)
            self.kpi_server_sub.configure(text=f"{self.settings.host}:{self.settings.port}")
            self.dash_btn_server.configure(text="Stop HTTP Server", fg_color=DANGER, hover_color=DANGER_HOVER)
        else:
            self.kpi_server_val.configure(text="Stopped", text_color=MUTED)
            self.kpi_server_sub.configure(text=f"Transport: {self.settings.transport}")
            self.dash_btn_server.configure(text="Start Local HTTP Server", fg_color=SUCCESS, hover_color=SUCCESS_HOVER)

        if hasattr(self, "dash_mode_banner"):
            self.dash_mode_banner.configure(text=get_effective_summary(self.settings))

    def _refresh_displays(self) -> None:
        mons = get_monitors_summary()
        self.displays_box.configure(state="normal")
        self.displays_box.delete("1.0", "end")
        self.displays_box.insert("1.0", "\n".join(mons))
        self.displays_box.configure(state="disabled")

    def _capture_preview(self, delay_sec: int = 0) -> None:
        def do_snap() -> None:
            try:
                active = get_active_window_title()
                shot = ImageGrab.grab(all_screens=False)
                # Fit into preview area while keeping aspect ratio
                max_w, max_h = 560, 320
                shot.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                ctk_img = ctk.CTkImage(light_image=shot, dark_image=shot, size=shot.size)
                self._preview_ctk_img = ctk_img
                self.preview_label.configure(image=ctk_img, text="")
                self.preview_meta.configure(text=f"Active window: {active}  •  Snapshot updated")
                self._refresh_displays()
            except Exception as exc:
                self.preview_label.configure(image=None, text=f"Preview failed: {exc}")

        if delay_sec > 0:
            self.preview_meta.configure(text=f"Capturing in {delay_sec}s — switch to any window...")
            self.after(delay_sec * 1000, do_snap)
        else:
            do_snap()

    def _set_server_ui_state(self, running: bool) -> None:
        if running:
            self.server_badge.configure(text=f"HTTP Server: {self.settings.host}:{self.settings.port}", text_color=SUCCESS)
            self.btn_start_server.configure(state="disabled")
            self.btn_stop_server.configure(state="normal")
        else:
            self.server_badge.configure(text="HTTP Server: Stopped", text_color=MUTED)
            self.btn_start_server.configure(state="normal")
            self.btn_stop_server.configure(state="disabled")
        self._refresh_dashboard_cards()

    def _poll_logs(self) -> None:
        try:
            while True:
                line = self.log_queue.get_nowait()
                self._append_log(line)
        except queue.Empty:
            pass
        if self.server_proc and self.server_proc.poll() is not None:
            code = self.server_proc.returncode
            self.server_proc = None
            self._server_running_args = None
            self._append_log(f"\n[server exited with code {code}]\n")
            self._set_server_ui_state(False)
        if self.tunnel_proc and self.tunnel_proc.poll() is not None:
            code = self.tunnel_proc.returncode
            self.tunnel_proc = None
            if self.settings.tunnel_provider != "tailscale":
                self._append_log(f"\n[tunnel exited with code {code}]\n")
                self.tunnel_state_lbl.configure(text="Offline", text_color=MUTED)
                self.btn_start_tunnel.configure(state="normal")
                self.btn_stop_tunnel.configure(state="disabled")
        try:
            while True:
                line = self.copilot_log_queue.get_nowait()
                self._append_cp_log(line)
                if "[STATUS:" in line:
                    m = re.search(r"\[STATUS:\s*([A-Z]+)\]", line)
                    if m:
                        st = m.group(1).title()
                        color = SUCCESS if st == "Listening" else (ACCENT if st == "Acting" else (DANGER if st == "Killed" else WARNING))
                        self.copilot_badge.configure(text=f"Co-Pilot: {st}", text_color=color)
        except queue.Empty:
            pass
        if self.copilot_proc and self.copilot_proc.poll() is not None:
            code = self.copilot_proc.returncode
            self.copilot_proc = None
            self._append_cp_log(f"\n[co-pilot exited with code {code}]\n")
            self.copilot_badge.configure(text="Co-Pilot: Stopped", text_color=MUTED)
            self.btn_start_cp.configure(state="normal")
            self.btn_stop_cp.configure(state="disabled")
        self.after(200, self._poll_logs)

    # ------------------------------------------------------------------ Actions
    def _on_transport_change(self, value: str) -> None:
        self.settings.transport = value
        save_settings(self.settings)
        self._update_snippet()
        self._refresh_dashboard_cards()
        if self.settings.auto_sync:
            self._schedule_auto_sync(f"Transport → {value}")
        else:
            self._set_status(f"Transport set to {value}. Click Sync to Configured AIs to apply.")

    def _apply_preset(self, preset_id: str) -> None:
        meta = SECURITY_PRESETS[preset_id]
        self.settings.exclude_tools = list(meta["exclude_tools"])
        self.settings.control_enabled = bool(meta["control_enabled"])
        self.settings.control_policy = str(meta["control_policy"])
        save_settings(self.settings)

        self.control_var.set(self.settings.control_enabled)
        self.policy_menu.set(self.settings.control_policy)
        for name, var in self._tool_vars.items():
            var.set(name not in self.settings.exclude_tools)

        self._update_snippet()
        self._refresh_dashboard_cards()
        if self.settings.auto_sync:
            self._schedule_auto_sync(f"Preset '{meta['label']}'")
        else:
            self._set_status(f"Applied '{meta['label']}' preset. Click Sync to apply.", SUCCESS)

    def _save_safety_settings(self, trigger_sync: bool = True) -> None:
        self.settings.control_enabled = bool(self.control_var.get())
        self.settings.auto_sync = bool(self.auto_sync_var.get())
        self.settings.control_policy = self.policy_menu.get()
        self.settings.language = self.lang_menu.get()
        try:
            self.settings.control_idle_timeout = max(1.0, float(self.idle_entry.get().strip()))
        except ValueError:
            pass
        self.settings.exclude_tools = [name for name, var in self._tool_vars.items() if not var.get()]
        save_settings(self.settings)
        self._update_snippet()
        self._refresh_dashboard_cards()
        if trigger_sync and self.settings.auto_sync:
            self._schedule_auto_sync("Safety/tools updated")

    def _schedule_auto_sync(self, reason: str) -> None:
        if self._sync_job is not None:
            try:
                self.after_cancel(self._sync_job)
            except Exception:
                pass
        self._sync_job = self.after(350, lambda: self._run_auto_sync(reason))

    def _run_auto_sync(self, reason: str) -> None:
        self._sync_job = None
        if not self.settings.auto_sync:
            return
        count = 0
        for client in self.clients:
            if is_client_configured(client):
                ok, _ = install_to_client(client, self.settings)
                if ok:
                    count += 1
        self._refresh_clients()
        self._refresh_dashboard_cards()

        # Only restart the HTTP server if its effective serve args actually changed
        from mcp_hub_core import build_serve_args
        desired_args = build_serve_args(self.settings, force_transport="streamable-http")
        restarted = False
        if (
            self.server_proc is not None
            and self.server_proc.poll() is None
            and self._server_running_args is not None
            and desired_args != self._server_running_args
        ):
            stop_process_tree(self.server_proc)
            self.server_proc = None
            self._server_running_args = None
            self._set_server_ui_state(False)
            self._append_log(f"\n--- Auto-restarting HTTP server ({reason}) ---\n")
            self.after(500, self._on_start_server)
            restarted = True

        suffix = " • HTTP server restarting" if restarted else ""
        if count > 0:
            self._set_status(f"{reason} • Auto-synced {count} client(s){suffix}. Reload MCP in client to apply.", SUCCESS)
        else:
            self._set_status(f"{reason} • Saved{suffix}.", SUCCESS)

    def _sync_server_fields(self) -> None:
        self.settings.host = self.host_entry.get().strip() or "127.0.0.1"
        try:
            self.settings.port = int(self.port_entry.get().strip())
        except ValueError:
            self.settings.port = 8000
        self.settings.auth_key = self.auth_entry.get().strip()
        save_settings(self.settings)

    def _on_install_client(self, client: ClientTarget) -> None:
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        ok, msg = install_to_client(client, self.settings)
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(msg, SUCCESS if ok else DANGER)
        if not ok:
            messagebox.showerror(APP_NAME, msg)

    def _on_remove_client(self, client: ClientTarget) -> None:
        ok, msg = remove_from_client(client)
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(msg, SUCCESS if ok else DANGER)

    def _on_sync_configured(self) -> None:
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        count = 0
        for client in self.clients:
            if is_client_configured(client):
                ok, _ = install_to_client(client, self.settings)
                if ok:
                    count += 1
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(f"Synced settings to {count} configured client(s).", SUCCESS)

    def _on_install_all_detected(self) -> None:
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        count = 0
        for client in self.clients:
            if client.is_app_likely_installed():
                ok, _ = install_to_client(client, self.settings)
                if ok:
                    count += 1
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(f"Configured windows-mcp in {count} detected client(s).", SUCCESS)

    def _on_remove_all(self) -> None:
        if not messagebox.askyesno(APP_NAME, "Remove windows-mcp from all configured AI clients?"):
            return
        count = 0
        for client in self.clients:
            if is_client_configured(client):
                ok, _ = remove_from_client(client)
                if ok:
                    count += 1
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(f"Removed windows-mcp from {count} client(s).", SUCCESS)

    def _on_add_custom_client(self) -> None:
        def handle_add(item: dict) -> None:
            self.settings.custom_clients.append(item)
            save_settings(self.settings)
            self._render_client_cards()
            self._refresh_clients()
            self._refresh_dashboard_cards()
            self.snippet_client_menu.configure(values=[c.name for c in self.clients])
            self._set_status(f"Added custom client '{item['name']}'.", SUCCESS)

        AddCustomClientDialog(self, handle_add)

    def _on_delete_custom_client(self, client: ClientTarget) -> None:
        self.settings.custom_clients = [c for c in self.settings.custom_clients if c.get("id") != client.id]
        save_settings(self.settings)
        self._render_client_cards()
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self.snippet_client_menu.configure(values=[c.name for c in self.clients])
        self._set_status(f"Removed custom client '{client.name}'.", MUTED)

    def _on_setup_env(self) -> None:
        def worker() -> None:
            uvx = detect_uvx()
            if not uvx:
                self.log_queue.put("uvx not found — installing uv...\n")
                proc = install_uv_windows()
                if proc.stdout:
                    for line in proc.stdout:
                        self.log_queue.put(line)
                proc.wait()
                uvx = detect_uvx()
            if not uvx:
                self.log_queue.put("ERROR: Could not find uvx after install.\n")
                return
            self.log_queue.put(f"Found uvx at {uvx}\nVerifying / caching windows-mcp...\n")
            proc = run_warm_cache(uvx)
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)
            proc.wait()
            self.log_queue.put("windows-mcp cache verified!\n")
            self.after(0, self._refresh_all)

        self._show_page("server")
        threading.Thread(target=worker, daemon=True).start()

    def _on_task_action(self, action: str) -> None:
        uvx = detect_uvx()
        if not uvx:
            messagebox.showwarning(APP_NAME, "uvx not found. Click 'Verify / Warm Cache' first.")
            return

        def worker() -> None:
            self.log_queue.put(f"\n--- Running: windows-mcp {action} ---\n")
            proc = run_scheduled_task_cmd(uvx, action)
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)
            proc.wait()
            self.log_queue.put(f"--- Finished ({proc.returncode}) ---\n")

        self._show_page("server")
        threading.Thread(target=worker, daemon=True).start()

    def _on_regen_key(self) -> None:
        new_key = secrets.token_urlsafe(24)
        self.auth_entry.delete(0, "end")
        self.auth_entry.insert(0, new_key)
        self._sync_server_fields()
        self._update_snippet()

    def _on_copy_auth_key(self) -> None:
        self._sync_server_fields()
        self.clipboard_clear()
        self.clipboard_append(self.settings.auth_key)
        self._set_status("Copied Bearer Auth Key.", SUCCESS)

    def _toggle_server(self) -> None:
        if self.server_proc is not None and self.server_proc.poll() is None:
            self._on_stop_server()
        else:
            self._on_start_server()

    def _on_start_server(self) -> None:
        if self.server_proc is not None and self.server_proc.poll() is None:
            return
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        from mcp_hub_core import build_serve_args
        self._server_running_args = build_serve_args(self.settings, force_transport="streamable-http")
        try:
            self.server_proc = start_http_server(self.settings)
        except Exception as exc:
            self._server_running_args = None
            messagebox.showerror(APP_NAME, f"Failed to start server:\n{exc}")
            return

        self._set_server_ui_state(True)
        self._append_log(f"\n--- Starting HTTP server at http://{self.settings.host}:{self.settings.port}/mcp ---\n")

        def reader(proc: subprocess.Popen) -> None:
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)

        threading.Thread(target=reader, args=(self.server_proc,), daemon=True).start()

    def _on_stop_server(self) -> None:
        if self.server_proc is not None:
            self._append_log("\n--- Stopping HTTP server... ---\n")
            stop_process_tree(self.server_proc)
            self.server_proc = None
            self._server_running_args = None
            self._set_server_ui_state(False)

    def _on_copy_endpoint(self) -> None:
        self._sync_server_fields()
        url = f"http://{self.settings.host}:{self.settings.port}/mcp"
        self.clipboard_clear()
        self.clipboard_append(url)
        self._set_status(f"Copied {url}", SUCCESS)

    def _on_copy_curl(self) -> None:
        self._sync_server_fields()
        url = f"http://{self.settings.host}:{self.settings.port}/mcp"
        cmd = f'curl -i -H "Authorization: Bearer {self.settings.auth_key}" {url}'
        self.clipboard_clear()
        self.clipboard_append(cmd)
        self._set_status("Copied curl probe command.", SUCCESS)

    def _on_clear_logs(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _on_save_logs(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Save Server Logs",
            defaultextension=".log",
            filetypes=[("Log files", "*.log"), ("Text files", "*.txt")],
        )
        if path:
            Path(path).write_text(self.log_box.get("1.0", "end"), encoding="utf-8")
            self._set_status(f"Saved logs to {path}", SUCCESS)

    def _update_snippet(self) -> None:
        name = self.snippet_client_menu.get()
        client = next((c for c in self.clients if c.name == name), self.clients[0])
        snippet = generate_snippet_json(client, self.settings)
        if hasattr(self, "btn_copy_snippet"):
            label = "Copy TOML" if client.format == "toml" else ("Copy YAML" if client.format == "yaml" else "Copy JSON")
            self.btn_copy_snippet.configure(text=label)
        self.snippet_box.configure(state="normal")
        self.snippet_box.delete("1.0", "end")
        self.snippet_box.insert("1.0", snippet)
        self.snippet_box.configure(state="disabled")

    def _on_copy_snippet(self) -> None:
        text = self.snippet_box.get("1.0", "end").strip()
        self.clipboard_clear()
        self.clipboard_append(text)
        self._set_status("Copied JSON config snippet.", SUCCESS)

    def _on_copy_cli(self) -> None:
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        cmd = generate_cli_command(self.settings)
        self.clipboard_clear()
        self.clipboard_append(cmd)
        self._set_status("Copied CLI install command.", SUCCESS)

    def _on_export_profile(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Export Windows-MCP Hub Profile",
            defaultextension=".json",
            initialfile="windows-mcp-hub-profile.json",
            filetypes=[("JSON files", "*.json")],
        )
        if path:
            export_profile(self.settings, Path(path))
            self._set_status(f"Exported profile to {path}", SUCCESS)

    def _on_import_profile(self) -> None:
        path = filedialog.askopenfilename(
            title="Import Windows-MCP Hub Profile",
            filetypes=[("JSON files", "*.json")],
        )
        if not path:
            return
        try:
            self.settings = import_profile(Path(path))
            self.transport_seg.set(self.settings.transport)
            self.control_var.set(self.settings.control_enabled)
            self.auto_sync_var.set(self.settings.auto_sync)
            self.policy_menu.set(self.settings.control_policy)
            self.lang_menu.set(self.settings.language)
            self.idle_entry.delete(0, "end")
            self.idle_entry.insert(0, str(self.settings.control_idle_timeout))
            self.host_entry.delete(0, "end")
            self.host_entry.insert(0, self.settings.host)
            self.port_entry.delete(0, "end")
            self.port_entry.insert(0, str(self.settings.port))
            self.auth_entry.delete(0, "end")
            self.auth_entry.insert(0, self.settings.auth_key)
            for name, var in self._tool_vars.items():
                var.set(name not in self.settings.exclude_tools)
            self._render_client_cards()
            self.snippet_client_menu.configure(values=[c.name for c in self.clients])
            self._refresh_all()
            self._update_snippet()
            self._set_status("Imported profile successfully.", SUCCESS)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Failed to import profile:\n{exc}")

    # ------------------------------------------------------------------ Web AI Bridge Actions
    def _refresh_tunnel_status(self) -> None:
        prov = self.tunnel_provider_menu.get()
        binary = detect_tunnel_binary(prov)
        if binary:
            self.tunnel_bin_badge.configure(text=f"{prov}: Ready", text_color=SUCCESS)
        else:
            self.tunnel_bin_badge.configure(text=f"{prov}: Not installed", text_color=WARNING)

    def _on_tunnel_provider_change(self, value: str) -> None:
        self.settings.tunnel_provider = value
        save_settings(self.settings)
        self._refresh_tunnel_status()

    def _on_install_cloudflared(self) -> None:
        def worker() -> None:
            self.log_queue.put("\n--- Installing Cloudflare.cloudflared via winget ---\n")
            proc = install_cloudflared_winget()
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)
            proc.wait()
            self.log_queue.put(f"--- Finished ({proc.returncode}) ---\n")
            self.after(0, self._refresh_tunnel_status)

        self._show_page("server")
        threading.Thread(target=worker, daemon=True).start()

    def _on_start_tunnel(self) -> None:
        prov = self.tunnel_provider_menu.get()
        if not detect_tunnel_binary(prov):
            messagebox.showwarning(
                APP_NAME,
                f"{prov} is not installed.\n\nTip: Switch to 'cloudflare' and click 'Install cloudflared' (free, no account needed), or use 'tailscale'.",
            )
            return

        # Mandatory Bearer auth key so the PC is never exposed unauthenticated
        self._sync_server_fields()
        if not self.settings.auth_key:
            self._on_regen_key()

        # Ensure local HTTP server is running first
        if self.server_proc is None or self.server_proc.poll() is not None:
            self._on_start_server()

        try:
            self.tunnel_proc = start_tunnel_process(prov, self.settings.port)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Failed to start {prov} tunnel:\n{exc}")
            return

        self.tunnel_url = ""
        self.tunnel_url_entry.delete(0, "end")
        self.tunnel_state_lbl.configure(text=f"Connecting via {prov}...", text_color=WARNING)
        self.btn_start_tunnel.configure(state="disabled")
        self.btn_stop_tunnel.configure(state="normal")
        self._append_log(f"\n--- Starting Web AI Bridge ({prov} → 127.0.0.1:{self.settings.port}) ---\n")

        def reader(proc: subprocess.Popen) -> None:
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)
                    url = extract_tunnel_url(line)
                    if url and not self.tunnel_url:
                        full = f"{url}/mcp"
                        self.tunnel_url = full

                        def apply_url(u=full) -> None:
                            self.tunnel_url_entry.delete(0, "end")
                            self.tunnel_url_entry.insert(0, u)
                            self.tunnel_state_lbl.configure(text="LIVE (HTTPS)", text_color=SUCCESS)
                            self._set_status(f"Web AI Bridge live: {u}", SUCCESS)

                        self.after(0, apply_url)

        threading.Thread(target=reader, args=(self.tunnel_proc,), daemon=True).start()

    def _on_stop_tunnel(self) -> None:
        prov = self.tunnel_provider_menu.get()
        if prov == "tailscale":
            stop_tailscale_funnel(self.settings.port)
        if self.tunnel_proc is not None and self.tunnel_proc.poll() is None:
            stop_process_tree(self.tunnel_proc)
        self.tunnel_proc = None
        self.tunnel_url = ""
        self.tunnel_state_lbl.configure(text="Offline", text_color=MUTED)
        self.btn_start_tunnel.configure(state="normal")
        self.btn_stop_tunnel.configure(state="disabled")
        self._append_log("\n--- Web AI Bridge stopped ---\n")

    def _on_copy_tunnel_url(self) -> None:
        url = self.tunnel_url_entry.get().strip()
        if not url:
            self._set_status("Start the Web AI Bridge first to get a public URL.", WARNING)
            return
        self.clipboard_clear()
        self.clipboard_append(url)
        self._set_status(f"Copied {url}", SUCCESS)

    def _on_copy_auth_header(self) -> None:
        self._sync_server_fields()
        header = f"Authorization: Bearer {self.settings.auth_key}"
        self.clipboard_clear()
        self.clipboard_append(header)
        self._set_status("Copied Bearer Authorization header.", SUCCESS)

    # ------------------------------------------------------------------ Co-Pilot Actions
    def _append_cp_log(self, msg: str) -> None:
        if not hasattr(self, "cp_log_box"):
            return
        self.cp_log_box.configure(state="normal")
        self.cp_log_box.insert("end", msg)
        self.cp_log_box.see("end")
        self.cp_log_box.configure(state="disabled")

    def _on_clear_cp_logs(self) -> None:
        self.cp_log_box.configure(state="normal")
        self.cp_log_box.delete("1.0", "end")
        self.cp_log_box.configure(state="disabled")

    def _on_toggle_cp_key(self) -> None:
        self._cp_key_hidden = not self._cp_key_hidden
        self.cp_key_entry.configure(show="•" if self._cp_key_hidden else "")
        self.btn_cp_reveal.configure(text="Show" if self._cp_key_hidden else "Hide")

    def _on_copilot_provider_change(self, provider: str) -> None:
        # Save current key under previous provider before switching
        prev = self.settings.copilot_provider
        cur_val = self.cp_key_entry.get().strip()
        if prev == "gemini":
            self.copilot_keys["GEMINI_API_KEY"] = cur_val
        else:
            self.copilot_keys["OPENAI_API_KEY"] = cur_val

        self.settings.copilot_provider = provider
        if provider == "gemini":
            self.settings.copilot_model = "gemini-2.5-flash-native-audio-preview-12-2025"
            self.settings.copilot_voice = "Aoede"
            new_key = self.copilot_keys.get("GEMINI_API_KEY", "")
        else:
            self.settings.copilot_model = "gpt-realtime"
            self.settings.copilot_voice = "alloy"
            new_key = self.copilot_keys.get("OPENAI_API_KEY", "")

        self.cp_model_entry.delete(0, "end")
        self.cp_model_entry.insert(0, self.settings.copilot_model)
        self.cp_voice_entry.delete(0, "end")
        self.cp_voice_entry.insert(0, self.settings.copilot_voice)
        self.cp_key_entry.delete(0, "end")
        if new_key:
            self.cp_key_entry.insert(0, new_key)
        save_settings(self.settings)

    def _sync_copilot_fields(self) -> None:
        prov = self.cp_provider_menu.get()
        self.settings.copilot_provider = prov
        self.settings.copilot_model = self.cp_model_entry.get().strip() or ("gemini-2.5-flash-native-audio-preview-12-2025" if prov == "gemini" else "gpt-realtime")
        self.settings.copilot_voice = self.cp_voice_entry.get().strip() or ("Aoede" if prov == "gemini" else "alloy")
        try:
            self.settings.copilot_fps = max(0.2, min(10.0, float(self.cp_fps_entry.get().strip())))
        except ValueError:
            self.settings.copilot_fps = 1.5
        try:
            self.settings.copilot_width = max(320, int(self.cp_width_entry.get().strip()))
        except ValueError:
            self.settings.copilot_width = 1280
        self.settings.copilot_audio = bool(self.cp_audio_var.get())
        self.settings.copilot_guide_only = bool(self.cp_guide_var.get())
        self.settings.copilot_show_pill = bool(self.cp_pill_var.get())
        save_settings(self.settings)

        key_val = self.cp_key_entry.get().strip()
        if prov == "gemini":
            self.copilot_keys["GEMINI_API_KEY"] = key_val
        else:
            self.copilot_keys["OPENAI_API_KEY"] = key_val
        save_copilot_keys(
            self.copilot_keys.get("OPENAI_API_KEY", ""),
            self.copilot_keys.get("GEMINI_API_KEY", ""),
        )

    def _on_start_copilot(self) -> None:
        if self.copilot_proc is not None and self.copilot_proc.poll() is None:
            return
        self._sync_copilot_fields()
        try:
            self.copilot_proc = start_copilot_process(
                self.settings,
                self.copilot_keys.get("OPENAI_API_KEY", ""),
                self.copilot_keys.get("GEMINI_API_KEY", ""),
                test_overlay=False,
            )
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Failed to start Co-Pilot:\n{exc}")
            return

        self.copilot_badge.configure(text="Co-Pilot: Starting...", text_color=WARNING)
        self.btn_start_cp.configure(state="disabled")
        self.btn_stop_cp.configure(state="normal")
        self._append_cp_log(f"\n--- Starting Skydive Co-Pilot ({self.settings.copilot_provider} / {self.settings.copilot_model}) ---\n")

        def reader(proc: subprocess.Popen) -> None:
            if proc.stdout:
                for line in proc.stdout:
                    self.copilot_log_queue.put(line)

        threading.Thread(target=reader, args=(self.copilot_proc,), daemon=True).start()

    def _on_stop_copilot(self) -> None:
        if self.copilot_proc is not None:
            self._append_cp_log("\n--- Stopping Co-Pilot... ---\n")
            stop_process_tree(self.copilot_proc)
            self.copilot_proc = None
            self.copilot_badge.configure(text="Co-Pilot: Stopped", text_color=MUTED)
            self.btn_start_cp.configure(state="normal")
            self.btn_stop_cp.configure(state="disabled")

    def _on_test_copilot_overlay(self) -> None:
        self._sync_copilot_fields()
        self._append_cp_log("\n--- Running 3.5s transparent click-through PyQt6 overlay test ---\n")
        try:
            proc = start_copilot_process(
                self.settings,
                self.copilot_keys.get("OPENAI_API_KEY", ""),
                self.copilot_keys.get("GEMINI_API_KEY", ""),
                test_overlay=True,
            )
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Overlay test failed:\n{exc}")
            return

        def reader(p: subprocess.Popen) -> None:
            if p.stdout:
                for line in p.stdout:
                    self.copilot_log_queue.put(line)

        threading.Thread(target=reader, args=(proc,), daemon=True).start()

    def _on_close(self) -> None:
        if self.copilot_proc is not None and self.copilot_proc.poll() is None:
            stop_process_tree(self.copilot_proc)
        if self.tunnel_proc is not None and self.tunnel_proc.poll() is None:
            stop_process_tree(self.tunnel_proc)
        if self.server_proc is not None and self.server_proc.poll() is None:
            stop_process_tree(self.server_proc)
        self.destroy()


def main() -> None:
    if "--copilot" in sys.argv:
        sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "--copilot"]
        from copilot.main import main as copilot_main
        raise SystemExit(copilot_main())
    app = WindowsMcpHubApp()
    app.mainloop()


if __name__ == "__main__":
    main()
