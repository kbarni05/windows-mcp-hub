"""Windows-MCP Hub v3.1 — Clean, minimal dark UI with smooth eased animations."""

from __future__ import annotations

import math
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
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
    build_serve_args,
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

# Disciplined dark neutral palette + single calm accent (no rainbow slop)
BG = "#0B0D11"
SIDEBAR = "#101319"
SURFACE = "#151922"
SURFACE_2 = "#1B202C"
SURFACE_HOVER = "#232A38"
BORDER = "#222836"
BORDER_SUBTLE = "#1B202C"

ACCENT = "#4F7DF3"
ACCENT_HOVER = "#3E6CE3"
ACCENT_SOFT = "#1B2540"

OK = "#22C55E"
WARN = "#EAB308"
ERR = "#EF4444"
ERR_HOVER = "#DC2626"

TEXT = "#F3F4F6"
TEXT_DIM = "#9CA3AF"
TEXT_MUTED = "#6B7280"

FONT_UI = "Segoe UI"
FONT_MONO = "Cascadia Code"

HIGH_RISK_TOOLS = {"PowerShell", "Registry"}
MED_RISK_TOOLS = {"FileSystem", "Process", "Clipboard", "Scrape"}


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
    r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
    r = int(round(r1 + (r2 - r1) * t))
    g = int(round(g1 + (g2 - g1) * t))
    b = int(round(b1 + (b2 - b1) * t))
    return f"#{r:02x}{g:02x}{b:02x}"


def resource_path(rel_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / rel_path


class AddCustomClientDialog(ctk.CTkToplevel):
    def __init__(self, parent: "WindowsMcpHubApp", on_add) -> None:
        super().__init__(parent)
        self.on_add = on_add
        self.title("Add Custom Client")
        self.geometry("460x360")
        self.resizable(False, False)
        self.configure(fg_color=BG)
        self.transient(parent)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text="Add Custom MCP Client",
            font=ctk.CTkFont(family=FONT_UI, size=16, weight="bold"),
            text_color=TEXT,
        ).pack(anchor="w", padx=22, pady=(20, 12))

        form = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        form.pack(fill="both", expand=True, padx=22, pady=(0, 14))

        ctk.CTkLabel(form, text="Name", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(anchor="w", padx=16, pady=(14, 2))
        self.name_entry = ctk.CTkEntry(form, placeholder_text="e.g. Local Agent", fg_color=BG, border_color=BORDER, height=32)
        self.name_entry.pack(fill="x", padx=16)

        ctk.CTkLabel(form, text="Config Path", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(anchor="w", padx=16, pady=(10, 2))
        path_row = ctk.CTkFrame(form, fg_color="transparent")
        path_row.pack(fill="x", padx=16)
        self.path_entry = ctk.CTkEntry(path_row, placeholder_text=r"C:\Users\...\mcp.json", fg_color=BG, border_color=BORDER, height=32)
        self.path_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(path_row, text="Browse", width=72, height=32, corner_radius=8, fg_color=SURFACE_2, hover_color=SURFACE_HOVER, command=self._browse).pack(side="right")

        row2 = ctk.CTkFrame(form, fg_color="transparent")
        row2.pack(fill="x", padx=16, pady=(10, 0))
        row2.grid_columnconfigure(0, weight=1)
        row2.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(row2, text="Root Key", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(row2, text="Format", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=0, column=1, sticky="w", padx=(10, 0))

        self.root_entry = ctk.CTkEntry(row2, fg_color=BG, border_color=BORDER, height=32)
        self.root_entry.insert(0, "mcpServers")
        self.root_entry.grid(row=1, column=0, sticky="ew", pady=(2, 0))

        self.fmt_menu = ctk.CTkOptionMenu(
            row2,
            values=["standard", "vscode", "opencode", "toml", "yaml"],
            height=32,
            fg_color=SURFACE_2,
            button_color=SURFACE_HOVER,
            button_hover_color=BORDER,
        )
        self.fmt_menu.set("standard")
        self.fmt_menu.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(2, 0))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=22, pady=(0, 18))
        ctk.CTkButton(btn_row, text="Cancel", width=84, height=32, corner_radius=8, fg_color=SURFACE_2, hover_color=SURFACE_HOVER, command=self.destroy).pack(side="right", padx=(8, 0))
        ctk.CTkButton(btn_row, text="Add", width=92, height=32, corner_radius=8, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._submit).pack(side="right")

    def _browse(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Select Config File",
            defaultextension=".json",
            filetypes=[("Config files", "*.json *.toml *.yaml *.yml"), ("All files", "*.*")],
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
            messagebox.showwarning("Missing Fields", "Enter both a name and config path.", parent=self)
            return
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "custom"
        cid = f"custom-{slug}-{secrets.token_hex(2)}"
        self.on_add(
            {
                "id": cid,
                "name": name,
                "config_path": cfg,
                "description": "Custom client",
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
        self.geometry("1100x720")
        self.minsize(960, 640)
        self.configure(fg_color=BG)

        # Start slightly transparent for a smooth native fade-in
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass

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
        self._toast_job: Optional[str] = None
        self._pulse_phase: float = 0.0

        # Nav sliding pill animation state
        self._nav_order: List[str] = ["dashboard", "copilot", "clients", "webai", "server", "safety", "snippet"]
        self._nav_indicator_y: float = 0.0
        self._nav_anim_job: Optional[str] = None
        self._active_page: str = "dashboard"

        self._client_status_labels: Dict[str, ctk.CTkLabel] = {}
        self._tool_vars: Dict[str, ctk.BooleanVar] = {}
        self._nav_buttons: Dict[str, ctk.CTkButton] = {}
        self._pages: Dict[str, ctk.CTkFrame] = {}

        self._build_layout()
        self._show_page("dashboard", animate=False)
        self._refresh_all()
        self._poll_logs()
        self._animate_pulse()
        self.after(20, self._fade_in_window)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ Animations
    def _fade_in_window(self) -> None:
        t0 = time.perf_counter()
        duration = 0.18

        def step() -> None:
            p = (time.perf_counter() - t0) / duration
            a = _ease_out_cubic(p)
            try:
                self.attributes("-alpha", a)
            except Exception:
                return
            if p < 1.0:
                self.after(14, step)

        step()

    def _animate_nav_indicator(self, target_y: float) -> None:
        if self._nav_anim_job is not None:
            try:
                self.after_cancel(self._nav_anim_job)
            except Exception:
                pass
            self._nav_anim_job = None

        start_y = self._nav_indicator_y
        if abs(target_y - start_y) < 1.0:
            self._nav_indicator_y = target_y
            self.nav_indicator.place(x=8, y=int(round(target_y)))
            return

        t0 = time.perf_counter()
        duration = 0.16

        def step() -> None:
            p = (time.perf_counter() - t0) / duration
            e = _ease_out_cubic(p)
            y = start_y + (target_y - start_y) * e
            self._nav_indicator_y = y
            self.nav_indicator.place(x=8, y=int(round(y)))
            if p < 1.0:
                self._nav_anim_job = self.after(14, step)
            else:
                self._nav_anim_job = None

        step()

    def _animate_pulse(self) -> None:
        """Subtle, calm breathing dot only when a live service is actively running."""
        self._pulse_phase = (self._pulse_phase + 0.18) % (math.tau)
        pulse = 0.5 + 0.5 * math.sin(self._pulse_phase)
        alive_col = _lerp_hex("#15803D", "#4ADE80", pulse)

        if self.server_proc is not None and self.server_proc.poll() is None:
            self.srv_dot.configure(text_color=alive_col)
        else:
            self.srv_dot.configure(text_color=TEXT_MUTED)

        if self.copilot_proc is not None and self.copilot_proc.poll() is None:
            self.cp_dot.configure(text_color=alive_col)
        else:
            self.cp_dot.configure(text_color=TEXT_MUTED)

        self.after(70, self._animate_pulse)

    def _show_toast(self, text: str, color: str = TEXT_DIM) -> None:
        if self._toast_job is not None:
            try:
                self.after_cancel(self._toast_job)
            except Exception:
                pass
        self.toast_dot.configure(text_color=color)
        self.toast_label.configure(text=text, text_color=TEXT)
        self.toast_bar.configure(border_color=BORDER)
        self.toast_bar.place(relx=1.0, rely=1.0, anchor="se", x=-24, y=-18)
        self.toast_bar.lift()
        self._toast_job = self.after(3600, self._hide_toast)

    def _hide_toast(self) -> None:
        self._toast_job = None
        self.toast_bar.place_forget()

    # ------------------------------------------------------------------ Layout
    def _build_layout(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar
        sidebar = ctk.CTkFrame(self, width=228, corner_radius=0, fg_color=SIDEBAR)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)

        # Right border hairline on sidebar
        ctk.CTkFrame(sidebar, width=1, fg_color=BORDER_SUBTLE, corner_radius=0).place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne")

        brand_wrap = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand_wrap.pack(fill="x", padx=20, pady=(22, 18))
        ctk.CTkLabel(brand_wrap, text="Windows-MCP Hub", font=ctk.CTkFont(family=FONT_UI, size=16, weight="bold"), text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(brand_wrap, text=f"v{APP_VERSION}", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED).pack(anchor="w", pady=(1, 0))

        # Nav container (relative placement for smooth sliding indicator)
        self.nav_frame = ctk.CTkFrame(sidebar, fg_color="transparent")
        self.nav_frame.pack(fill="x", padx=0, pady=(0, 8))

        self.nav_indicator = ctk.CTkFrame(self.nav_frame, width=3, height=20, corner_radius=2, fg_color=ACCENT)

        nav_labels = {
            "dashboard": "Overview",
            "copilot": "Skydive Co-Pilot",
            "clients": "AI Clients",
            "webai": "Web AI Bridge",
            "server": "HTTP Server",
            "safety": "Safety & Tools",
            "snippet": "Config & Profiles",
        }
        for idx, key in enumerate(self._nav_order):
            btn = ctk.CTkButton(
                self.nav_frame,
                text=nav_labels[key],
                height=36,
                anchor="w",
                corner_radius=8,
                fg_color="transparent",
                hover_color=SURFACE_2,
                text_color=TEXT_DIM,
                font=ctk.CTkFont(family=FONT_UI, size=13),
                command=lambda k=key: self._show_page(k),
            )
            btn.pack(fill="x", padx=(16, 14), pady=2)
            self._nav_buttons[key] = btn

        ctk.CTkFrame(sidebar, fg_color="transparent").pack(fill="both", expand=True)

        # Compact runtime status footer
        status_card = ctk.CTkFrame(sidebar, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        status_card.pack(fill="x", padx=14, pady=14)

        def status_row(parent, label_text: str):
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=2)
            dot = ctk.CTkLabel(row, text="●", font=ctk.CTkFont(size=10), text_color=TEXT_MUTED, width=14)
            dot.pack(side="left")
            lbl = ctk.CTkLabel(row, text=label_text, font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_DIM)
            lbl.pack(side="left", padx=(4, 0))
            return dot, lbl

        ctk.CTkFrame(status_card, height=6, fg_color="transparent").pack()
        self.uvx_dot, self.env_badge = status_row(status_card, "uvx: checking")
        self.srv_dot, self.server_badge = status_row(status_card, "HTTP: stopped")
        self.cp_dot, self.copilot_badge = status_row(status_card, "Co-Pilot: stopped")

        self.btn_setup_env = ctk.CTkButton(
            status_card,
            text="Verify Runtime",
            height=28,
            corner_radius=7,
            font=ctk.CTkFont(family=FONT_UI, size=11),
            fg_color=SURFACE_2,
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            command=self._on_setup_env,
        )
        self.btn_setup_env.pack(fill="x", padx=10, pady=(8, 10))

        # Main workspace
        self.content = ctk.CTkFrame(self, corner_radius=0, fg_color=BG)
        self.content.grid(row=0, column=1, sticky="nsew", padx=28, pady=22)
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

        # Floating toast bar
        self.toast_bar = ctk.CTkFrame(self, fg_color=SURFACE_2, corner_radius=9, border_width=1, border_color=BORDER)
        self.toast_dot = ctk.CTkLabel(self.toast_bar, text="●", font=ctk.CTkFont(size=10), text_color=OK)
        self.toast_dot.pack(side="left", padx=(12, 6), pady=8)
        self.toast_label = ctk.CTkLabel(self.toast_bar, text="", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT)
        self.toast_label.pack(side="left", padx=(0, 14), pady=8)

    def _show_page(self, key: str, animate: bool = True) -> None:
        self._active_page = key
        for k, p in self._pages.items():
            btn = self._nav_buttons[k]
            if k == key:
                p.tkraise()
                btn.configure(fg_color=SURFACE_2, text_color=TEXT)
            else:
                btn.configure(fg_color="transparent", text_color=TEXT_DIM)

        idx = self._nav_order.index(key)
        target_y = idx * 40 + 10
        if animate:
            self._animate_nav_indicator(target_y)
        else:
            self._nav_indicator_y = target_y
            self.nav_indicator.place(x=8, y=target_y)

        if key == "snippet":
            self._update_snippet()
        elif key == "dashboard":
            self._refresh_dashboard_cards()
        elif key == "webai":
            self._refresh_tunnel_status()

    # ------------------------------------------------------------------ Reusable Helpers
    def _section_header(self, parent, title: str, subtitle: str = "") -> ctk.CTkFrame:
        hdr = ctk.CTkFrame(parent, fg_color="transparent")
        hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(hdr, text=title, font=ctk.CTkFont(family=FONT_UI, size=21, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w")
        if subtitle:
            ctk.CTkLabel(hdr, text=subtitle, font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_DIM).grid(row=1, column=0, sticky="w", pady=(2, 0))
        return hdr

    def _btn_primary(self, parent, text: str, command, width: int = 0, height: int = 32) -> ctk.CTkButton:
        kw = dict(text=text, height=height, corner_radius=8, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#FFFFFF", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), command=command)
        if width:
            kw["width"] = width
        return ctk.CTkButton(parent, **kw)

    def _btn_secondary(self, parent, text: str, command, width: int = 0, height: int = 32, hover: str = SURFACE_HOVER) -> ctk.CTkButton:
        kw = dict(text=text, height=height, corner_radius=8, fg_color=SURFACE_2, hover_color=hover, border_width=1, border_color=BORDER, text_color=TEXT, font=ctk.CTkFont(family=FONT_UI, size=12), command=command)
        if width:
            kw["width"] = width
        return ctk.CTkButton(parent, **kw)

    # ------------------------------------------------------------------ Overview Page
    def _build_dashboard_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        hdr = self._section_header(page, "Overview")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        self.dash_mode_banner = ctk.CTkLabel(hdr, text="", font=ctk.CTkFont(family=FONT_MONO, size=11), text_color=TEXT_DIM)
        self.dash_mode_banner.grid(row=1, column=0, sticky="w", pady=(3, 0))

        # KPI strip
        kpi_row = ctk.CTkFrame(page, fg_color="transparent")
        kpi_row.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        for i in range(4):
            kpi_row.grid_columnconfigure(i, weight=1)

        def make_kpi(col: int, title: str):
            card = ctk.CTkFrame(kpi_row, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
            card.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0 if col == 3 else 6))
            ctk.CTkLabel(card, text=title, font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED).pack(anchor="w", padx=14, pady=(11, 2))
            val = ctk.CTkLabel(card, text="—", font=ctk.CTkFont(family=FONT_UI, size=17, weight="bold"), text_color=TEXT)
            val.pack(anchor="w", padx=14)
            sub = ctk.CTkLabel(card, text="", font=ctk.CTkFont(family=FONT_UI, size=10), text_color=TEXT_DIM)
            sub.pack(anchor="w", padx=14, pady=(1, 11))
            return val, sub

        self.kpi_clients_val, self.kpi_clients_sub = make_kpi(0, "Configured AIs")
        self.kpi_cache_val, self.kpi_cache_sub = make_kpi(1, "Runtime")
        self.kpi_preset_val, self.kpi_preset_sub = make_kpi(2, "Profile")
        self.kpi_server_val, self.kpi_server_sub = make_kpi(3, "HTTP Server")

        # Body split
        body = ctk.CTkFrame(page, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)

        # Left: Visual preview
        prev_card = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        prev_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        prev_card.grid_rowconfigure(1, weight=1)
        prev_card.grid_columnconfigure(0, weight=1)

        ptop = ctk.CTkFrame(prev_card, fg_color="transparent")
        ptop.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 8))
        ctk.CTkLabel(ptop, text="Screen Preview", font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT).pack(side="left")
        self._btn_primary(ptop, "Capture", lambda: self._capture_preview(0), width=78, height=28).pack(side="right", padx=(6, 0))
        self._btn_secondary(ptop, "3s Delay", lambda: self._capture_preview(3), width=76, height=28).pack(side="right")

        self.preview_label = ctk.CTkLabel(
            prev_card,
            text="Click Capture to preview what AI agents see.",
            font=ctk.CTkFont(family=FONT_UI, size=12),
            text_color=TEXT_MUTED,
            fg_color=BG,
            corner_radius=8,
        )
        self.preview_label.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 8))

        self.preview_meta = ctk.CTkLabel(prev_card, text="Active window: —", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED)
        self.preview_meta.grid(row=2, column=0, sticky="w", padx=14, pady=(0, 10))

        # Right: Actions + Displays
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        qa = ctk.CTkFrame(right, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        qa.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ctk.CTkLabel(qa, text="Quick Actions", font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT).pack(anchor="w", padx=14, pady=(12, 8))

        self._btn_primary(qa, "Install to Detected Clients", self._on_install_all_detected, height=34).pack(fill="x", padx=14, pady=(0, 6))
        self._btn_secondary(qa, "Open Skydive Co-Pilot", lambda: self._show_page("copilot"), height=32).pack(fill="x", padx=14, pady=(0, 6))
        self._btn_secondary(qa, "Open Web AI Bridge", lambda: self._show_page("webai"), height=32).pack(fill="x", padx=14, pady=(0, 6))
        self.dash_btn_server = self._btn_secondary(qa, "Start HTTP Server", self._toggle_server, height=32)
        self.dash_btn_server.pack(fill="x", padx=14, pady=(0, 14))

        disp = ctk.CTkFrame(right, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        disp.grid(row=1, column=0, sticky="nsew")
        ctk.CTkLabel(disp, text="Displays", font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT).pack(anchor="w", padx=14, pady=(12, 6))

        self.displays_box = ctk.CTkTextbox(disp, font=ctk.CTkFont(family=FONT_MONO, size=11), fg_color=BG, text_color=TEXT_DIM, corner_radius=8, height=100)
        self.displays_box.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        return page

    # ------------------------------------------------------------------ Skydive Co-Pilot Page
    def _build_copilot_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        hdr = self._section_header(page, "Skydive Co-Pilot", "Live screen + voice streaming, click-through PyQt6 guidance, and instant user override.")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        cfg = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        cfg.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        cfg.grid_columnconfigure(1, weight=1)
        cfg.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(cfg, text="Provider", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=0, column=0, padx=(16, 8), pady=(14, 6), sticky="w")
        self.cp_provider_menu = ctk.CTkOptionMenu(cfg, values=["openai", "gemini"], width=124, height=30, fg_color=SURFACE_2, button_color=SURFACE_HOVER, command=self._on_copilot_provider_change)
        self.cp_provider_menu.set(self.settings.copilot_provider)
        self.cp_provider_menu.grid(row=0, column=1, pady=(14, 6), sticky="w")

        ctk.CTkLabel(cfg, text="Model", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=0, column=2, padx=(12, 8), pady=(14, 6), sticky="w")
        self.cp_model_entry = ctk.CTkEntry(cfg, height=30, fg_color=BG, border_color=BORDER)
        self.cp_model_entry.insert(0, self.settings.copilot_model)
        self.cp_model_entry.grid(row=0, column=3, padx=(0, 16), pady=(14, 6), sticky="ew")

        ctk.CTkLabel(cfg, text="API Key", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=1, column=0, padx=(16, 8), pady=6, sticky="w")
        key_row = ctk.CTkFrame(cfg, fg_color="transparent")
        key_row.grid(row=1, column=1, columnspan=3, padx=(0, 16), pady=6, sticky="ew")
        key_row.grid_columnconfigure(0, weight=1)

        self._cp_key_hidden = True
        self.cp_key_entry = ctk.CTkEntry(key_row, show="•", height=30, fg_color=BG, border_color=BORDER, placeholder_text="Saved locally in ~/.windows-mcp-hub/copilot.env")
        active_key = self.copilot_keys.get("GEMINI_API_KEY", "") if self.settings.copilot_provider == "gemini" else self.copilot_keys.get("OPENAI_API_KEY", "")
        if active_key:
            self.cp_key_entry.insert(0, active_key)
        self.cp_key_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.btn_cp_reveal = self._btn_secondary(key_row, "Show", self._on_toggle_cp_key, width=60, height=30)
        self.btn_cp_reveal.grid(row=0, column=1)

        tune = ctk.CTkFrame(cfg, fg_color="transparent")
        tune.grid(row=2, column=0, columnspan=4, sticky="ew", padx=16, pady=6)

        ctk.CTkLabel(tune, text="Voice", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(side="left", padx=(0, 6))
        self.cp_voice_entry = ctk.CTkEntry(tune, width=86, height=28, fg_color=BG, border_color=BORDER)
        self.cp_voice_entry.insert(0, self.settings.copilot_voice)
        self.cp_voice_entry.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(tune, text="FPS", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(side="left", padx=(0, 6))
        self.cp_fps_entry = ctk.CTkEntry(tune, width=50, height=28, fg_color=BG, border_color=BORDER)
        self.cp_fps_entry.insert(0, str(self.settings.copilot_fps))
        self.cp_fps_entry.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(tune, text="Width", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(side="left", padx=(0, 6))
        self.cp_width_entry = ctk.CTkEntry(tune, width=60, height=28, fg_color=BG, border_color=BORDER)
        self.cp_width_entry.insert(0, str(self.settings.copilot_width))
        self.cp_width_entry.pack(side="left", padx=(0, 16))

        self.cp_audio_var = ctk.BooleanVar(value=self.settings.copilot_audio)
        ctk.CTkCheckBox(tune, text="Voice I/O", variable=self.cp_audio_var, border_color=BORDER, fg_color=ACCENT, hover_color=ACCENT_HOVER).pack(side="left", padx=(0, 12))

        self.cp_guide_var = ctk.BooleanVar(value=self.settings.copilot_guide_only)
        ctk.CTkCheckBox(tune, text="Guide-Only", variable=self.cp_guide_var, border_color=BORDER, fg_color=ACCENT, hover_color=ACCENT_HOVER).pack(side="left", padx=(0, 12))

        self.cp_pill_var = ctk.BooleanVar(value=self.settings.copilot_show_pill)
        ctk.CTkCheckBox(tune, text="Status Pill", variable=self.cp_pill_var, border_color=BORDER, fg_color=ACCENT, hover_color=ACCENT_HOVER).pack(side="left")

        act = ctk.CTkFrame(cfg, fg_color="transparent")
        act.grid(row=3, column=0, columnspan=4, sticky="ew", padx=16, pady=(6, 14))

        self.btn_start_cp = self._btn_primary(act, "Start Co-Pilot", self._on_start_copilot, width=124, height=34)
        self.btn_start_cp.pack(side="left", padx=(0, 8))

        self.btn_stop_cp = self._btn_secondary(act, "Stop", self._on_stop_copilot, width=72, height=34, hover=ERR_HOVER)
        self.btn_stop_cp.configure(state="disabled")
        self.btn_stop_cp.pack(side="left", padx=(0, 8))

        self._btn_secondary(act, "Test Overlay", self._on_test_copilot_overlay, width=106, height=34).pack(side="left")

        ctk.CTkLabel(act, text="Double-Esc: Kill-Switch  •  Move >50px / Type: 2s Pause", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED).pack(side="right")

        log_card = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        log_card.grid(row=2, column=0, sticky="nsew")
        log_card.grid_rowconfigure(1, weight=1)
        log_card.grid_columnconfigure(0, weight=1)

        lhdr = ctk.CTkFrame(log_card, fg_color="transparent")
        lhdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        ctk.CTkLabel(lhdr, text="Activity", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=TEXT_DIM).pack(side="left")
        self._btn_secondary(lhdr, "Clear", self._on_clear_cp_logs, width=60, height=26).pack(side="right")

        self.cp_log_box = ctk.CTkTextbox(log_card, font=ctk.CTkFont(family=FONT_MONO, size=11), fg_color=BG, text_color=TEXT_DIM, corner_radius=8)
        self.cp_log_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self._append_cp_log("Ready. Click 'Test Overlay' to preview the click-through highlight, or enter an API key and start.\n")

        return page

    # ------------------------------------------------------------------ AI Clients Page
    def _build_clients_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        hdr = self._section_header(page, "AI Clients", "19 built-in harnesses (JSON, TOML, YAML) with automatic backups.")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 10))

        right_hdr = ctk.CTkFrame(hdr, fg_color="transparent")
        right_hdr.grid(row=0, column=1, rowspan=2, sticky="e")

        self.transport_seg = ctk.CTkSegmentedButton(
            right_hdr,
            values=["stdio", "streamable-http"],
            fg_color=SURFACE,
            selected_color=ACCENT,
            selected_hover_color=ACCENT_HOVER,
            unselected_color=SURFACE,
            unselected_hover_color=SURFACE_2,
            command=self._on_transport_change,
        )
        self.transport_seg.set(self.settings.transport)
        self.transport_seg.pack(side="left", padx=(0, 8))
        self._btn_secondary(right_hdr, "+ Custom", self._on_add_custom_client, width=88, height=30).pack(side="left")

        filter_row = ctk.CTkFrame(page, fg_color="transparent")
        filter_row.grid(row=1, column=0, sticky="ew", pady=(0, 8))

        self.client_search_entry = ctk.CTkEntry(filter_row, placeholder_text="Filter harnesses...", height=32, fg_color=SURFACE, border_color=BORDER)
        self.client_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.client_search_entry.bind("<KeyRelease>", lambda _: self._render_client_cards())

        self.detected_only_var = ctk.BooleanVar(value=False)
        ctk.CTkSwitch(filter_row, text="Detected only", variable=self.detected_only_var, progress_color=ACCENT, button_color=TEXT, command=self._render_client_cards).pack(side="right")

        self.clients_scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.clients_scroll.grid(row=2, column=0, sticky="nsew")
        self.clients_scroll.grid_columnconfigure(0, weight=1)

        self._render_client_cards()

        footer = ctk.CTkFrame(page, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self._btn_secondary(footer, "Refresh", self._refresh_all, width=78, height=30).pack(side="right", padx=(6, 0))
        self._btn_secondary(footer, "Remove All", self._on_remove_all, width=92, height=30, hover=ERR_HOVER).pack(side="right", padx=(6, 0))
        self._btn_primary(footer, "Install All Detected", self._on_install_all_detected, width=142, height=30).pack(side="right")

        return page

    def _render_client_cards(self) -> None:
        for w in self.clients_scroll.winfo_children():
            w.destroy()
        self._client_status_labels.clear()
        self.clients = get_client_targets(self.settings)

        query = self.client_search_entry.get().strip().lower() if hasattr(self, "client_search_entry") else ""
        detected_only = bool(self.detected_only_var.get()) if hasattr(self, "detected_only_var") else False

        visible = [
            c
            for c in self.clients
            if (not query or query in c.name.lower() or query in c.description.lower() or query in c.id.lower())
            and (not detected_only or c.is_app_likely_installed() or is_client_configured(c))
        ]
        visible.sort(key=lambda c: (0 if is_client_configured(c) else (1 if c.is_app_likely_installed() else 2), c.name.lower()))

        for idx, client in enumerate(visible):
            card = ctk.CTkFrame(self.clients_scroll, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
            card.grid(row=idx, column=0, sticky="ew", pady=4)
            card.grid_columnconfigure(0, weight=1)

            left = ctk.CTkFrame(card, fg_color="transparent")
            left.grid(row=0, column=0, sticky="w", padx=14, pady=10)

            top = ctk.CTkFrame(left, fg_color="transparent")
            top.pack(anchor="w")

            ctk.CTkLabel(top, text=client.name, font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=TEXT).pack(side="left")
            if client.is_custom:
                ctk.CTkLabel(top, text="CUSTOM", font=ctk.CTkFont(family=FONT_UI, size=9, weight="bold"), text_color=ACCENT).pack(side="left", padx=(8, 0))
            elif client.format in ("toml", "yaml"):
                ctk.CTkLabel(top, text=client.format.upper(), font=ctk.CTkFont(family=FONT_UI, size=9, weight="bold"), text_color=TEXT_MUTED).pack(side="left", padx=(8, 0))

            status_lbl = ctk.CTkLabel(top, text="", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED)
            status_lbl.pack(side="left", padx=(10, 0))
            self._client_status_labels[client.id] = status_lbl

            ctk.CTkLabel(left, text=str(client.config_path), font=ctk.CTkFont(family=FONT_MONO, size=10), text_color=TEXT_MUTED).pack(anchor="w", pady=(2, 0))

            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.grid(row=0, column=1, sticky="e", padx=12, pady=10)

            self._btn_secondary(btns, "Open", lambda c=client: open_path_in_os(c.config_path), width=56, height=28).pack(side="left", padx=3)
            self._btn_primary(btns, "Install", lambda c=client: self._on_install_client(c), width=68, height=28).pack(side="left", padx=3)
            self._btn_secondary(btns, "Remove", lambda c=client: self._on_remove_client(c), width=68, height=28, hover=ERR_HOVER).pack(side="left", padx=3)
            if client.is_custom:
                self._btn_secondary(btns, "✕", lambda c=client: self._on_delete_custom_client(c), width=30, height=28, hover=ERR_HOVER).pack(side="left", padx=3)

        self._refresh_clients()

    # ------------------------------------------------------------------ Web AI Bridge Page
    def _build_webai_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        hdr = self._section_header(page, "Web AI Bridge", "Temporary HTTPS tunnel with mandatory Bearer authentication for ChatGPT & Claude.ai.")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        ctrl = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        ctrl.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        ctrl.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(ctrl, text="Provider", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=0, column=0, padx=(16, 8), pady=(14, 8), sticky="w")
        self.tunnel_provider_menu = ctk.CTkOptionMenu(ctrl, values=["cloudflare", "tailscale", "ngrok"], width=144, height=30, fg_color=SURFACE_2, button_color=SURFACE_HOVER, command=self._on_tunnel_provider_change)
        self.tunnel_provider_menu.set(self.settings.tunnel_provider)
        self.tunnel_provider_menu.grid(row=0, column=1, pady=(14, 8), sticky="w")

        self.tunnel_bin_badge = ctk.CTkLabel(ctrl, text="Checking...", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_DIM)
        self.tunnel_bin_badge.grid(row=0, column=2, padx=12, pady=(14, 8), sticky="e")

        self.btn_install_cf = self._btn_secondary(ctrl, "Install cloudflared", self._on_install_cloudflared, width=130, height=28)
        self.btn_install_cf.grid(row=0, column=3, padx=(0, 16), pady=(14, 8), sticky="e")

        url_row = ctk.CTkFrame(ctrl, fg_color="transparent")
        url_row.grid(row=1, column=0, columnspan=4, sticky="ew", padx=16, pady=(2, 10))
        url_row.grid_columnconfigure(0, weight=1)

        self.tunnel_url_entry = ctk.CTkEntry(url_row, height=32, fg_color=BG, border_color=BORDER, placeholder_text="Public HTTPS URL appears here...", font=ctk.CTkFont(family=FONT_MONO, size=12))
        self.tunnel_url_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self._btn_secondary(url_row, "Copy URL", self._on_copy_tunnel_url, width=86, height=32).grid(row=0, column=1, padx=(0, 6))
        self._btn_secondary(url_row, "Copy Auth", self._on_copy_auth_header, width=90, height=32).grid(row=0, column=2)

        actions = ctk.CTkFrame(ctrl, fg_color="transparent")
        actions.grid(row=2, column=0, columnspan=4, sticky="ew", padx=16, pady=(0, 14))

        self.btn_start_tunnel = self._btn_primary(actions, "Start Bridge", self._on_start_tunnel, width=120, height=34)
        self.btn_start_tunnel.pack(side="left", padx=(0, 8))

        self.btn_stop_tunnel = self._btn_secondary(actions, "Stop", self._on_stop_tunnel, width=74, height=34, hover=ERR_HOVER)
        self.btn_stop_tunnel.configure(state="disabled")
        self.btn_stop_tunnel.pack(side="left", padx=(0, 14))

        self.tunnel_state_lbl = ctk.CTkLabel(actions, text="Offline", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_MUTED)
        self.tunnel_state_lbl.pack(side="left")

        # Clean 3-card quick guide
        cards = ctk.CTkFrame(page, fg_color="transparent")
        cards.grid(row=2, column=0, sticky="new")
        for i in range(3):
            cards.grid_columnconfigure(i, weight=1)

        steps = [
            ("1. Start Bridge", "Auto-starts the local HTTP server (--stateless-http) with Bearer auth and opens an HTTPS tunnel."),
            ("2. Paste in Web AI", "Claude.ai: Settings → Connectors → Add custom connector.\nChatGPT: Settings → Apps → Developer mode."),
            ("3. Safe Shutdown", "Closing Windows-MCP Hub automatically stops the tunnel and local HTTP server."),
        ]
        for col, (t, desc) in enumerate(steps):
            c = ctk.CTkFrame(cards, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
            c.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 6, 0 if col == 2 else 6))
            ctk.CTkLabel(c, text=t, font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT).pack(anchor="w", padx=14, pady=(14, 6))
            ctk.CTkLabel(c, text=desc, font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_DIM, wraplength=220, justify="left").pack(anchor="w", padx=14, pady=(0, 14))

        return page

    # ------------------------------------------------------------------ HTTP Server Page
    def _build_server_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        hdr = self._section_header(page, "HTTP Server", "Local streamable-http endpoint, Windows login task, and console output.")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        ctrl = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        ctrl.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        ctrl.grid_columnconfigure(1, weight=1)
        ctrl.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(ctrl, text="Host", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=0, column=0, padx=(16, 8), pady=(14, 6), sticky="w")
        self.host_entry = ctk.CTkEntry(ctrl, width=150, height=30, fg_color=BG, border_color=BORDER)
        self.host_entry.insert(0, self.settings.host)
        self.host_entry.grid(row=0, column=1, pady=(14, 6), sticky="w")

        ctk.CTkLabel(ctrl, text="Port", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=0, column=2, padx=(12, 8), pady=(14, 6), sticky="w")
        self.port_entry = ctk.CTkEntry(ctrl, width=90, height=30, fg_color=BG, border_color=BORDER)
        self.port_entry.insert(0, str(self.settings.port))
        self.port_entry.grid(row=0, column=3, pady=(14, 6), sticky="w")

        ctk.CTkLabel(ctrl, text="Auth Key", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).grid(row=1, column=0, padx=(16, 8), pady=6, sticky="w")
        self.auth_entry = ctk.CTkEntry(ctrl, height=30, fg_color=BG, border_color=BORDER, font=ctk.CTkFont(family=FONT_MONO, size=11))
        self.auth_entry.insert(0, self.settings.auth_key)
        self.auth_entry.grid(row=1, column=1, columnspan=2, pady=6, sticky="ew")

        kbtns = ctk.CTkFrame(ctrl, fg_color="transparent")
        kbtns.grid(row=1, column=3, padx=(8, 16), pady=6, sticky="w")
        self._btn_secondary(kbtns, "Regen", self._on_regen_key, width=62, height=30).pack(side="left", padx=(0, 6))
        self._btn_secondary(kbtns, "Copy", self._on_copy_auth_key, width=58, height=30).pack(side="left")

        brow = ctk.CTkFrame(ctrl, fg_color="transparent")
        brow.grid(row=2, column=0, columnspan=4, sticky="ew", padx=16, pady=(6, 14))

        self.btn_start_server = self._btn_primary(brow, "Start Server", self._on_start_server, width=112, height=32)
        self.btn_start_server.pack(side="left", padx=(0, 6))

        self.btn_stop_server = self._btn_secondary(brow, "Stop", self._on_stop_server, width=68, height=32, hover=ERR_HOVER)
        self.btn_stop_server.configure(state="disabled")
        self.btn_stop_server.pack(side="left", padx=(0, 6))

        self._btn_secondary(brow, "Copy URL", self._on_copy_endpoint, width=82, height=32).pack(side="left", padx=(0, 6))
        self._btn_secondary(brow, "Copy curl", self._on_copy_curl, width=82, height=32).pack(side="left")

        self._btn_secondary(brow, "Add Autostart", lambda: self._on_task_action("install"), width=106, height=32).pack(side="right", padx=(6, 0))
        self._btn_secondary(brow, "Remove Autostart", lambda: self._on_task_action("uninstall"), width=124, height=32, hover=ERR_HOVER).pack(side="right")

        log_wrap = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        log_wrap.grid(row=2, column=0, sticky="nsew")
        log_wrap.grid_rowconfigure(1, weight=1)
        log_wrap.grid_columnconfigure(0, weight=1)

        lhdr = ctk.CTkFrame(log_wrap, fg_color="transparent")
        lhdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        ctk.CTkLabel(lhdr, text="Console", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=TEXT_DIM).pack(side="left")
        self._btn_secondary(lhdr, "Clear", self._on_clear_logs, width=60, height=26).pack(side="right", padx=(6, 0))
        self._btn_secondary(lhdr, "Save", self._on_save_logs, width=60, height=26).pack(side="right")

        self.log_box = ctk.CTkTextbox(log_wrap, font=ctk.CTkFont(family=FONT_MONO, size=11), fg_color=BG, text_color=TEXT_DIM, corner_radius=8)
        self.log_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self._append_log(f"Windows-MCP Hub v{APP_VERSION} ready.\n")

        return page

    # ------------------------------------------------------------------ Safety & Tools Page
    def _build_safety_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(3, weight=1)
        page.grid_columnconfigure(0, weight=1)

        hdr = self._section_header(page, "Safety & Tools", "Choose a preset or fine-tune which MCP tools agents may call.")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        preset_row = ctk.CTkFrame(page, fg_color="transparent")
        preset_row.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        for i in range(3):
            preset_row.grid_columnconfigure(i, weight=1)

        for col, (pid, meta) in enumerate(SECURITY_PRESETS.items()):
            pcard = ctk.CTkFrame(preset_row, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
            pcard.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0 if col == 2 else 6))
            ctk.CTkLabel(pcard, text=meta["label"], font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT).pack(anchor="w", padx=14, pady=(12, 4))
            ctk.CTkLabel(pcard, text=meta["description"], font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_DIM, wraplength=220, justify="left").pack(anchor="w", padx=14, pady=(0, 10))
            self._btn_secondary(pcard, "Apply", lambda k=pid: self._apply_preset(k), height=28).pack(fill="x", padx=14, pady=(0, 12))

        opt_card = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        opt_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))

        self.control_var = ctk.BooleanVar(value=self.settings.control_enabled)
        ctk.CTkSwitch(
            opt_card,
            text="Control overlay & mouse-move pause (--control; OFF = fluent mode)",
            variable=self.control_var,
            progress_color=ACCENT,
            button_color=TEXT,
            command=lambda: self._save_safety_settings(trigger_sync=True),
        ).pack(anchor="w", padx=16, pady=(12, 6))

        self.auto_sync_var = ctk.BooleanVar(value=self.settings.auto_sync)
        ctk.CTkSwitch(
            opt_card,
            text="Auto-sync changes to configured AI clients",
            variable=self.auto_sync_var,
            progress_color=ACCENT,
            button_color=TEXT,
            command=lambda: self._save_safety_settings(trigger_sync=True),
        ).pack(anchor="w", padx=16, pady=(0, 10))

        row = ctk.CTkFrame(opt_card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 12))

        ctk.CTkLabel(row, text="Policy", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(side="left", padx=(0, 6))
        self.policy_menu = ctk.CTkOptionMenu(row, values=["relaxed", "balanced", "strict"], width=104, height=28, fg_color=SURFACE_2, button_color=SURFACE_HOVER, command=lambda _: self._save_safety_settings(trigger_sync=True))
        self.policy_menu.set(self.settings.control_policy)
        self.policy_menu.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(row, text="Idle (s)", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(side="left", padx=(0, 6))
        self.idle_entry = ctk.CTkEntry(row, width=56, height=28, fg_color=BG, border_color=BORDER)
        self.idle_entry.insert(0, str(self.settings.control_idle_timeout))
        self.idle_entry.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(row, text="Language", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(side="left", padx=(0, 6))
        self.lang_menu = ctk.CTkOptionMenu(row, values=["en", "auto", "hu", "de", "es", "fr", "zh-CN"], width=86, height=28, fg_color=SURFACE_2, button_color=SURFACE_HOVER, command=lambda _: self._save_safety_settings(trigger_sync=True))
        self.lang_menu.set(self.settings.language)
        self.lang_menu.pack(side="left")

        self._btn_primary(row, "Sync Now", self._on_sync_configured, width=96, height=28).pack(side="right")

        tools_card = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        tools_card.grid(row=3, column=0, sticky="nsew")
        tools_card.grid_rowconfigure(1, weight=1)
        tools_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(tools_card, text="Enabled Tools", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=TEXT_DIM).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 4))

        grid_frame = ctk.CTkScrollableFrame(tools_card, fg_color="transparent")
        grid_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

        cols = 3
        for i, tool_name in enumerate(ALL_OPTIONAL_TOOLS):
            enabled = tool_name not in self.settings.exclude_tools
            var = ctk.BooleanVar(value=enabled)
            self._tool_vars[tool_name] = var
            tcolor = "#FCA5A5" if tool_name in HIGH_RISK_TOOLS else ("#FDE68A" if tool_name in MED_RISK_TOOLS else TEXT)
            cb = ctk.CTkCheckBox(
                grid_frame,
                text=tool_name,
                text_color=tcolor,
                variable=var,
                border_color=BORDER,
                fg_color=ACCENT,
                hover_color=ACCENT_HOVER,
                command=lambda: self._save_safety_settings(trigger_sync=True),
            )
            cb.grid(row=i // cols, column=i % cols, sticky="w", padx=14, pady=5)

        return page

    # ------------------------------------------------------------------ Config & Profiles Page
    def _build_snippet_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        hdr = self._section_header(page, "Config & Profiles", "Copy client snippets or back up and migrate your Hub profile.")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        top = ctk.CTkFrame(page, fg_color="transparent")
        top.grid(row=1, column=0, sticky="ew", pady=(0, 8))

        ctk.CTkLabel(top, text="Client", text_color=TEXT_DIM, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(side="left", padx=(0, 8))
        self.snippet_client_menu = ctk.CTkOptionMenu(top, values=[c.name for c in self.clients], height=30, fg_color=SURFACE_2, button_color=SURFACE_HOVER, command=lambda _: self._update_snippet())
        self.snippet_client_menu.set(self.clients[0].name)
        self.snippet_client_menu.pack(side="left")

        self.btn_copy_snippet = self._btn_primary(top, "Copy JSON", self._on_copy_snippet, width=102, height=30)
        self.btn_copy_snippet.pack(side="right", padx=(6, 0))
        self._btn_secondary(top, "Copy CLI", self._on_copy_cli, width=88, height=30).pack(side="right")

        self.snippet_box = ctk.CTkTextbox(page, font=ctk.CTkFont(family=FONT_MONO, size=12), fg_color=SURFACE, text_color=TEXT, corner_radius=10, border_width=1, border_color=BORDER)
        self.snippet_box.grid(row=2, column=0, sticky="nsew", pady=(0, 12))

        prof = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        prof.grid(row=3, column=0, sticky="ew")
        ctk.CTkLabel(prof, text="Profiles & Backups", font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT).pack(side="left", padx=16, pady=12)
        self._btn_secondary(prof, "Backups Folder", lambda: open_path_in_os(BACKUP_DIR), width=118, height=30).pack(side="right", padx=(6, 14), pady=12)
        self._btn_secondary(prof, "Import", self._on_import_profile, width=84, height=30).pack(side="right", padx=6, pady=12)
        self._btn_primary(prof, "Export", self._on_export_profile, width=84, height=30).pack(side="right", padx=6, pady=12)

        self._update_snippet()
        return page

    # ------------------------------------------------------------------ State & Sync
    def _set_status(self, text: str, color: str = OK) -> None:
        self._show_toast(text, color)

    def _append_log(self, msg: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _append_cp_log(self, msg: str) -> None:
        if not hasattr(self, "cp_log_box"):
            return
        self.cp_log_box.configure(state="normal")
        self.cp_log_box.insert("end", msg)
        self.cp_log_box.see("end")
        self.cp_log_box.configure(state="disabled")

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
            self.uvx_dot.configure(text_color=OK)
            self.env_badge.configure(text="uvx: ready", text_color=TEXT)
        else:
            self.uvx_dot.configure(text_color=ERR)
            self.env_badge.configure(text="uvx: missing", text_color=ERR)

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
                lbl.configure(text=f"● Connected ({tr})", text_color=OK)
            elif client.is_app_likely_installed():
                lbl.configure(text="○ Detected", text_color=TEXT_DIM)
            else:
                lbl.configure(text="Not found", text_color=TEXT_MUTED)

    def _refresh_dashboard_cards(self) -> None:
        configured = sum(1 for c in self.clients if is_client_configured(c))
        detected = sum(1 for c in self.clients if c.is_app_likely_installed())
        self.kpi_clients_val.configure(text=f"{configured} / {detected}")
        self.kpi_clients_sub.configure(text=f"{len(self.clients)} supported")

        cached, detail = detect_windows_mcp_cached()
        self.kpi_cache_val.configure(text="Ready" if cached else "Not cached", text_color=OK if cached else WARN)
        self.kpi_cache_sub.configure(text=detail[:24])

        preset_lbl = self._detect_current_preset_label()
        self.kpi_preset_val.configure(text=preset_lbl)
        enabled_count = len(ALL_OPTIONAL_TOOLS) - len(self.settings.exclude_tools)
        self.kpi_preset_sub.configure(text=f"{enabled_count}/{len(ALL_OPTIONAL_TOOLS)} tools")

        if self.server_proc is not None and self.server_proc.poll() is None:
            self.kpi_server_val.configure(text="Running", text_color=OK)
            self.kpi_server_sub.configure(text=f"{self.settings.host}:{self.settings.port}")
            self.dash_btn_server.configure(text="Stop HTTP Server", hover_color=ERR_HOVER)
        else:
            self.kpi_server_val.configure(text="Stopped", text_color=TEXT_DIM)
            self.kpi_server_sub.configure(text=self.settings.transport)
            self.dash_btn_server.configure(text="Start HTTP Server", hover_color=SURFACE_HOVER)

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
                shot.thumbnail((560, 320), Image.Resampling.LANCZOS)
                ctk_img = ctk.CTkImage(light_image=shot, dark_image=shot, size=shot.size)
                self._preview_ctk_img = ctk_img
                self.preview_label.configure(image=ctk_img, text="")
                self.preview_meta.configure(text=f"Active: {active}")
                self._refresh_displays()
            except Exception as exc:
                self.preview_label.configure(image=None, text=f"Capture failed: {exc}")

        if delay_sec > 0:
            self.preview_meta.configure(text=f"Capturing in {delay_sec}s...")
            self.after(delay_sec * 1000, do_snap)
        else:
            do_snap()

    def _set_server_ui_state(self, running: bool) -> None:
        if running:
            self.server_badge.configure(text=f"HTTP: :{self.settings.port}", text_color=TEXT)
            self.btn_start_server.configure(state="disabled")
            self.btn_stop_server.configure(state="normal")
        else:
            self.server_badge.configure(text="HTTP: stopped", text_color=TEXT_DIM)
            self.btn_start_server.configure(state="normal")
            self.btn_stop_server.configure(state="disabled")
        self._refresh_dashboard_cards()

    def _poll_logs(self) -> None:
        try:
            while True:
                self._append_log(self.log_queue.get_nowait())
        except queue.Empty:
            pass
        if self.server_proc and self.server_proc.poll() is not None:
            code = self.server_proc.returncode
            self.server_proc = None
            self._server_running_args = None
            self._append_log(f"\n[server exited {code}]\n")
            self._set_server_ui_state(False)
        if self.tunnel_proc and self.tunnel_proc.poll() is not None:
            code = self.tunnel_proc.returncode
            self.tunnel_proc = None
            if self.settings.tunnel_provider != "tailscale":
                self._append_log(f"\n[tunnel exited {code}]\n")
                self.tunnel_state_lbl.configure(text="Offline", text_color=TEXT_MUTED)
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
                        self.copilot_badge.configure(text=f"Co-Pilot: {st.lower()}", text_color=TEXT)
        except queue.Empty:
            pass
        if self.copilot_proc and self.copilot_proc.poll() is not None:
            code = self.copilot_proc.returncode
            self.copilot_proc = None
            self._append_cp_log(f"\n[co-pilot exited {code}]\n")
            self.copilot_badge.configure(text="Co-Pilot: stopped", text_color=TEXT_DIM)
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
            self._set_status(f"Transport set to {value}.")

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
            self._set_status(f"Applied '{meta['label']}'.")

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
            self._schedule_auto_sync("Settings updated")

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
            self._append_log(f"\n--- Restarting HTTP server ({reason}) ---\n")
            self.after(500, self._on_start_server)
            restarted = True

        extra = " • server restarting" if restarted else ""
        if count > 0:
            self._set_status(f"{reason} — synced {count} client(s){extra}", OK)
        else:
            self._set_status(f"{reason} — saved{extra}", OK)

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
        self._set_status(msg, OK if ok else ERR)
        if not ok:
            messagebox.showerror(APP_NAME, msg)

    def _on_remove_client(self, client: ClientTarget) -> None:
        ok, msg = remove_from_client(client)
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(msg, OK if ok else ERR)

    def _on_sync_configured(self) -> None:
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        count = sum(1 for c in self.clients if is_client_configured(c) and install_to_client(c, self.settings)[0])
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(f"Synced {count} configured client(s).", OK)

    def _on_install_all_detected(self) -> None:
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        count = sum(1 for c in self.clients if c.is_app_likely_installed() and install_to_client(c, self.settings)[0])
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(f"Installed to {count} detected client(s).", OK)

    def _on_remove_all(self) -> None:
        if not messagebox.askyesno(APP_NAME, "Remove windows-mcp from all configured AI clients?"):
            return
        count = sum(1 for c in self.clients if is_client_configured(c) and remove_from_client(c)[0])
        self._refresh_clients()
        self._refresh_dashboard_cards()
        self._set_status(f"Removed from {count} client(s).", OK)

    def _on_add_custom_client(self) -> None:
        def handle_add(item: dict) -> None:
            self.settings.custom_clients.append(item)
            save_settings(self.settings)
            self._render_client_cards()
            self._refresh_dashboard_cards()
            self.snippet_client_menu.configure(values=[c.name for c in self.clients])
            self._set_status(f"Added '{item['name']}'.", OK)

        AddCustomClientDialog(self, handle_add)

    def _on_delete_custom_client(self, client: ClientTarget) -> None:
        self.settings.custom_clients = [c for c in self.settings.custom_clients if c.get("id") != client.id]
        save_settings(self.settings)
        self._render_client_cards()
        self._refresh_dashboard_cards()
        self.snippet_client_menu.configure(values=[c.name for c in self.clients])
        self._set_status(f"Deleted '{client.name}'.", TEXT_DIM)

    def _on_setup_env(self) -> None:
        def worker() -> None:
            uvx = detect_uvx()
            if not uvx:
                self.log_queue.put("uvx missing — installing uv...\n")
                proc = install_uv_windows()
                if proc.stdout:
                    for line in proc.stdout:
                        self.log_queue.put(line)
                proc.wait()
                uvx = detect_uvx()
            if not uvx:
                self.log_queue.put("Could not locate uvx.\n")
                return
            self.log_queue.put(f"Verifying windows-mcp via {uvx}...\n")
            proc = run_warm_cache(uvx)
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)
            proc.wait()
            self.log_queue.put("Runtime verified.\n")
            self.after(0, self._refresh_all)

        self._show_page("server")
        threading.Thread(target=worker, daemon=True).start()

    def _on_task_action(self, action: str) -> None:
        uvx = detect_uvx()
        if not uvx:
            messagebox.showwarning(APP_NAME, "uvx not found. Click Verify Runtime first.")
            return

        def worker() -> None:
            self.log_queue.put(f"\n--- windows-mcp {action} ---\n")
            proc = run_scheduled_task_cmd(uvx, action)
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)
            proc.wait()
            self.log_queue.put(f"--- Done ({proc.returncode}) ---\n")

        self._show_page("server")
        threading.Thread(target=worker, daemon=True).start()

    def _on_regen_key(self) -> None:
        new_key = secrets.token_urlsafe(24)
        self.auth_entry.delete(0, "end")
        self.auth_entry.insert(0, new_key)
        self._sync_server_fields()
        self._update_snippet()
        self._set_status("Generated new Auth Key.", OK)

    def _on_copy_auth_key(self) -> None:
        self._sync_server_fields()
        self.clipboard_clear()
        self.clipboard_append(self.settings.auth_key)
        self._set_status("Copied Auth Key.", OK)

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
        self._server_running_args = build_serve_args(self.settings, force_transport="streamable-http")
        try:
            self.server_proc = start_http_server(self.settings)
        except Exception as exc:
            self._server_running_args = None
            messagebox.showerror(APP_NAME, f"Failed to start server:\n{exc}")
            return

        self._set_server_ui_state(True)
        self._append_log(f"\n--- HTTP server started: http://{self.settings.host}:{self.settings.port}/mcp ---\n")

        def reader(proc: subprocess.Popen) -> None:
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)

        threading.Thread(target=reader, args=(self.server_proc,), daemon=True).start()

    def _on_stop_server(self) -> None:
        if self.server_proc is not None:
            self._append_log("\n--- HTTP server stopped ---\n")
            stop_process_tree(self.server_proc)
            self.server_proc = None
            self._server_running_args = None
            self._set_server_ui_state(False)

    def _on_copy_endpoint(self) -> None:
        self._sync_server_fields()
        url = f"http://{self.settings.host}:{self.settings.port}/mcp"
        self.clipboard_clear()
        self.clipboard_append(url)
        self._set_status(f"Copied {url}", OK)

    def _on_copy_curl(self) -> None:
        self._sync_server_fields()
        url = f"http://{self.settings.host}:{self.settings.port}/mcp"
        self.clipboard_clear()
        self.clipboard_append(f'curl -i -H "Authorization: Bearer {self.settings.auth_key}" {url}')
        self._set_status("Copied curl probe.", OK)

    def _on_clear_logs(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _on_save_logs(self) -> None:
        path = filedialog.asksaveasfilename(title="Save Logs", defaultextension=".log", filetypes=[("Log files", "*.log")])
        if path:
            Path(path).write_text(self.log_box.get("1.0", "end"), encoding="utf-8")
            self._set_status("Saved logs.", OK)

    # ------------------------------------------------------------------ Web AI Bridge Actions
    def _refresh_tunnel_status(self) -> None:
        prov = self.tunnel_provider_menu.get()
        if detect_tunnel_binary(prov):
            self.tunnel_bin_badge.configure(text=f"{prov}: ready", text_color=OK)
        else:
            self.tunnel_bin_badge.configure(text=f"{prov}: not installed", text_color=WARN)

    def _on_tunnel_provider_change(self, value: str) -> None:
        self.settings.tunnel_provider = value
        save_settings(self.settings)
        self._refresh_tunnel_status()

    def _on_install_cloudflared(self) -> None:
        def worker() -> None:
            self.log_queue.put("\n--- Installing cloudflared via winget ---\n")
            proc = install_cloudflared_winget()
            if proc.stdout:
                for line in proc.stdout:
                    self.log_queue.put(line)
            proc.wait()
            self.log_queue.put(f"--- Done ({proc.returncode}) ---\n")
            self.after(0, self._refresh_tunnel_status)

        self._show_page("server")
        threading.Thread(target=worker, daemon=True).start()

    def _on_start_tunnel(self) -> None:
        prov = self.tunnel_provider_menu.get()
        if not detect_tunnel_binary(prov):
            messagebox.showwarning(APP_NAME, f"{prov} is not installed. Click 'Install cloudflared' or switch to tailscale.")
            return

        self._sync_server_fields()
        if not self.settings.auth_key:
            self._on_regen_key()
        if self.server_proc is None or self.server_proc.poll() is not None:
            self._on_start_server()

        try:
            self.tunnel_proc = start_tunnel_process(prov, self.settings.port)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Failed to start {prov}:\n{exc}")
            return

        self.tunnel_url = ""
        self.tunnel_url_entry.delete(0, "end")
        self.tunnel_state_lbl.configure(text="Connecting...", text_color=WARN)
        self.btn_start_tunnel.configure(state="disabled")
        self.btn_stop_tunnel.configure(state="normal")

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
                            self.tunnel_state_lbl.configure(text="Live (HTTPS)", text_color=OK)
                            self._set_status("Web AI Bridge live.", OK)

                        self.after(0, apply_url)

        threading.Thread(target=reader, args=(self.tunnel_proc,), daemon=True).start()

    def _on_stop_tunnel(self) -> None:
        if self.tunnel_provider_menu.get() == "tailscale":
            stop_tailscale_funnel(self.settings.port)
        if self.tunnel_proc is not None and self.tunnel_proc.poll() is None:
            stop_process_tree(self.tunnel_proc)
        self.tunnel_proc = None
        self.tunnel_url = ""
        self.tunnel_state_lbl.configure(text="Offline", text_color=TEXT_MUTED)
        self.btn_start_tunnel.configure(state="normal")
        self.btn_stop_tunnel.configure(state="disabled")
        self._set_status("Web AI Bridge stopped.", TEXT_DIM)

    def _on_copy_tunnel_url(self) -> None:
        url = self.tunnel_url_entry.get().strip()
        if not url:
            self._set_status("Start the bridge first.", WARN)
            return
        self.clipboard_clear()
        self.clipboard_append(url)
        self._set_status("Copied public URL.", OK)

    def _on_copy_auth_header(self) -> None:
        self._sync_server_fields()
        self.clipboard_clear()
        self.clipboard_append(f"Authorization: Bearer {self.settings.auth_key}")
        self._set_status("Copied Bearer header.", OK)

    # ------------------------------------------------------------------ Co-Pilot Actions
    def _on_clear_cp_logs(self) -> None:
        self.cp_log_box.configure(state="normal")
        self.cp_log_box.delete("1.0", "end")
        self.cp_log_box.configure(state="disabled")

    def _on_toggle_cp_key(self) -> None:
        self._cp_key_hidden = not self._cp_key_hidden
        self.cp_key_entry.configure(show="•" if self._cp_key_hidden else "")
        self.btn_cp_reveal.configure(text="Show" if self._cp_key_hidden else "Hide")

    def _on_copilot_provider_change(self, provider: str) -> None:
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
        save_copilot_keys(self.copilot_keys.get("OPENAI_API_KEY", ""), self.copilot_keys.get("GEMINI_API_KEY", ""))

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

        self.copilot_badge.configure(text="Co-Pilot: starting", text_color=TEXT)
        self.btn_start_cp.configure(state="disabled")
        self.btn_stop_cp.configure(state="normal")
        self._append_cp_log(f"\n--- Started ({self.settings.copilot_provider} / {self.settings.copilot_model}) ---\n")

        def reader(proc: subprocess.Popen) -> None:
            if proc.stdout:
                for line in proc.stdout:
                    self.copilot_log_queue.put(line)

        threading.Thread(target=reader, args=(self.copilot_proc,), daemon=True).start()

    def _on_stop_copilot(self) -> None:
        if self.copilot_proc is not None:
            self._append_cp_log("\n--- Stopped ---\n")
            stop_process_tree(self.copilot_proc)
            self.copilot_proc = None
            self.copilot_badge.configure(text="Co-Pilot: stopped", text_color=TEXT_DIM)
            self.btn_start_cp.configure(state="normal")
            self.btn_stop_cp.configure(state="disabled")

    def _on_test_copilot_overlay(self) -> None:
        self._sync_copilot_fields()
        self._append_cp_log("\n--- Running overlay test ---\n")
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

    # ------------------------------------------------------------------ Snippet & Profiles
    def _update_snippet(self) -> None:
        name = self.snippet_client_menu.get()
        client = next((c for c in self.clients if c.name == name), self.clients[0])
        snippet = generate_snippet_json(client, self.settings)
        label = "Copy TOML" if client.format == "toml" else ("Copy YAML" if client.format == "yaml" else "Copy JSON")
        self.btn_copy_snippet.configure(text=label)
        self.snippet_box.configure(state="normal")
        self.snippet_box.delete("1.0", "end")
        self.snippet_box.insert("1.0", snippet)
        self.snippet_box.configure(state="disabled")

    def _on_copy_snippet(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.snippet_box.get("1.0", "end").strip())
        self._set_status("Copied snippet.", OK)

    def _on_copy_cli(self) -> None:
        self._save_safety_settings(trigger_sync=False)
        self._sync_server_fields()
        self.clipboard_clear()
        self.clipboard_append(generate_cli_command(self.settings))
        self._set_status("Copied CLI command.", OK)

    def _on_export_profile(self) -> None:
        path = filedialog.asksaveasfilename(title="Export Profile", defaultextension=".json", initialfile="windows-mcp-hub-profile.json", filetypes=[("JSON files", "*.json")])
        if path:
            export_profile(self.settings, Path(path))
            self._set_status("Exported profile.", OK)

    def _on_import_profile(self) -> None:
        path = filedialog.askopenfilename(title="Import Profile", filetypes=[("JSON files", "*.json")])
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
            self._set_status("Imported profile.", OK)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Failed to import:\n{exc}")

    def _on_close(self) -> None:
        for proc in (self.copilot_proc, self.tunnel_proc, self.server_proc):
            if proc is not None and proc.poll() is None:
                stop_process_tree(proc)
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
