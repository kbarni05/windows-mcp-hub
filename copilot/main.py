"""Main entry point for the Real-Time Desktop Co-Pilot (Skydive Mode).

Run standalone:
    python -m copilot.main
    python -m copilot.main --test-overlay
    python -m copilot.main --provider gemini --guide-only
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
from pathlib import Path

from dotenv import load_dotenv
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

# Ensure project root is importable when invoked as `python copilot/main.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from copilot.agent import AgentConfig, RealtimeCoPilotAgent, ToolDispatcher
from copilot.capture import CoordinateMapper, ScreenCapturer, enable_windows_dpi_awareness
from copilot.controller import OSController
from copilot.overlay import CoPilotTray, OverlayBridge, TransparentOverlayWindow


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Real-Time Desktop Co-Pilot (Skydive Mode)")
    p.add_argument("--provider", choices=["openai", "gemini"], default=None, help="Realtime API provider")
    p.add_argument("--fps", type=float, default=None, help="Screen capture FPS (default from .env or 1.5)")
    p.add_argument("--width", type=int, default=None, help="Downscaled capture width (default 1280)")
    p.add_argument("--quality", type=int, default=None, help="JPEG quality 30..95 (default 70)")
    p.add_argument("--no-audio", action="store_true", help="Disable live mic/speaker audio")
    p.add_argument("--guide-only", action="store_true", help="Allow draw_overlay only (disable OS clicks/typing)")
    p.add_argument("--no-pill", action="store_true", help="Hide corner status pill (keep tray + terminal status)")
    p.add_argument("--test-overlay", action="store_true", help="Show a 4s click-through overlay demo and exit")
    return p.parse_args()


def main() -> int:
    # Load .env from project root or current directory
    load_dotenv(ROOT_DIR / ".env")
    load_dotenv()

    args = parse_args()
    dpi_scale = enable_windows_dpi_awareness()

    qt_app = QApplication(sys.argv)
    qt_app.setQuitOnLastWindowClosed(False)

    bridge = OverlayBridge()
    overlay = TransparentOverlayWindow(bridge, show_status_pill=not args.no_pill)
    overlay.show()

    mapper = CoordinateMapper(dpi_scale=dpi_scale)
    target_width = args.width or int(os.getenv("COPILOT_TARGET_WIDTH", "1280"))
    fps = args.fps or float(os.getenv("COPILOT_FPS", "1.5"))
    jpeg_quality = args.quality or int(os.getenv("COPILOT_JPEG_QUALITY", "70"))

    def log_status(mode: str, detail: str = "") -> None:
        bridge.set_mode_sig.emit(mode, detail)
        print(f"[STATUS: {mode.upper()}] {detail}", flush=True)

    # Quick self-test mode for verifying transparent click-through overlay without an API key
    if args.test_overlay:
        capturer = ScreenCapturer(mapper=mapper, target_width=target_width, fps=fps, jpeg_quality=jpeg_quality)
        frame = capturer.capture_once()
        print(f"[test-overlay] Captured {mapper.describe()} ({len(frame.jpeg_bytes) // 1024} KB JPEG)", flush=True)
        cx, cy = mapper.to_screen(frame.frame_width * 0.5, frame.frame_height * 0.5)
        lx, ly = mapper.to_overlay_local(cx, cy)
        bridge.set_mode_sig.emit("Listening", "Overlay Self-Test (click-through)")
        bridge.add_annotation_sig.emit(lx, ly, "Skydive Overlay Ready (Click-Through!)", 3500)
        QTimer.singleShot(3800, qt_app.quit)
        return qt_app.exec()

    pause_sec = float(os.getenv("COPILOT_PAUSE_SECONDS", "2.0"))
    interrupt_px = float(os.getenv("COPILOT_MOUSE_INTERRUPT_PX", "50"))
    double_esc = float(os.getenv("COPILOT_DOUBLE_ESC_WINDOW", "0.45"))

    controller = OSController(
        mapper=mapper,
        pause_seconds=pause_sec,
        mouse_interrupt_px=interrupt_px,
        double_esc_window=double_esc,
        on_mode_change=log_status,
    )
    controller.start_listeners()

    config = AgentConfig.from_env()
    if args.provider:
        config.provider = args.provider
    if args.no_audio:
        config.audio_enabled = False
    if args.guide_only:
        config.guide_only = True

    dispatcher = ToolDispatcher(
        mapper=mapper,
        controller=controller,
        on_draw_overlay=lambda x, y, lbl, dur: bridge.add_annotation_sig.emit(x, y, lbl, dur),
        on_clear_overlay=lambda: bridge.clear_annotations_sig.emit(),
        guide_only=config.guide_only,
        log=lambda m: print(m, flush=True),
    )

    agent: RealtimeCoPilotAgent

    capturer = ScreenCapturer(
        mapper=mapper,
        target_width=target_width,
        fps=fps,
        jpeg_quality=jpeg_quality,
        on_frame=lambda f: agent.push_frame(f),
    )

    agent = RealtimeCoPilotAgent(
        config=config,
        capturer=capturer,
        dispatcher=dispatcher,
        on_log=lambda m: print(m, flush=True),
        on_mode=log_status,
    )

    # Initial frame so mapper has exact monitor geometry immediately
    first = capturer.capture_once()
    print(f"[copilot] Monitor ready: {mapper.describe()} ({len(first.jpeg_bytes) // 1024} KB JPEG)", flush=True)
    print("[copilot] Safety active: Double-Esc = Kill-Switch | Mouse >50px or Keystroke = 2s Auto-Pause", flush=True)

    def shutdown() -> None:
        print("[copilot] Shutting down...", flush=True)
        agent.stop()
        capturer.stop()
        controller.stop_listeners()
        tray.hide()
        qt_app.quit()

    def test_highlight() -> None:
        f = capturer.latest_frame or first
        sx, sy = mapper.to_screen(f.frame_width * 0.5, f.frame_height * 0.5)
        lx, ly = mapper.to_overlay_local(sx, sy)
        bridge.add_annotation_sig.emit(lx, ly, "Co-Pilot Visual Guide Test", 3000)

    tray = CoPilotTray(
        bridge=bridge,
        on_toggle_pause=controller.toggle_manual_pause,
        on_resume_kill=controller.reset_kill_switch,
        on_test_highlight=test_highlight,
        on_quit=shutdown,
    )
    tray.show()

    # Periodic refresh so "Paused (2s)" visually transitions back to "Listening" automatically
    def _sync_mode() -> None:
        mode, detail = controller.current_mode()
        if mode == "Listening" and overlay.mode == "Paused":
            log_status("Listening", "User override ended")

    mode_timer = QTimer()
    mode_timer.timeout.connect(_sync_mode)
    mode_timer.start(350)

    signal.signal(signal.SIGINT, lambda *_: shutdown())

    capturer.start()
    agent.start()
    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
