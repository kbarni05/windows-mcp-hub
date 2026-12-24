"""Transparent, click-through PyQt6 always-on-top overlay + system tray status indicator."""

from __future__ import annotations

import ctypes
import math
import sys
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget


MODE_COLORS = {
    "Listening": QColor("#10B981"),
    "Acting": QColor("#3B82F6"),
    "Paused": QColor("#F59E0B"),
    "Killed": QColor("#EF4444"),
    "Idle": QColor("#9CA3AF"),
}


@dataclass
class OverlayAnnotation:
    x: int
    y: int
    label: str
    created_at: float
    expires_at: float
    radius: int = 34


class OverlayBridge(QObject):
    """Thread-safe signal bridge so background agent threads can drive PyQt6 GUI."""

    add_annotation_sig = pyqtSignal(int, int, str, int)
    clear_annotations_sig = pyqtSignal()
    set_mode_sig = pyqtSignal(str, str)


def _apply_win32_clickthrough(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd,
            GWL_EXSTYLE,
            style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        )
    except Exception:
        pass


class TransparentOverlayWindow(QWidget):
    """Frameless, transparent, click-through full-monitor overlay for visual guidance."""

    def __init__(self, bridge: OverlayBridge, show_status_pill: bool = True) -> None:
        super().__init__(None)
        self.bridge = bridge
        self.show_status_pill = show_status_pill
        self.annotations: List[OverlayAnnotation] = []
        self.mode: str = "Listening"
        self.detail: str = "Double-Esc kill-switch ready"

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        screen = QApplication.primaryScreen()
        if screen:
            self.setGeometry(screen.geometry())
        else:
            self.setGeometry(0, 0, 1920, 1080)

        self.bridge.add_annotation_sig.connect(self._on_add_annotation)
        self.bridge.clear_annotations_sig.connect(self._on_clear_annotations)
        self.bridge.set_mode_sig.connect(self._on_set_mode)

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start(16)  # ~60 FPS smooth eased animations

    def showEvent(self, event) -> None:
        super().showEvent(event)
        _apply_win32_clickthrough(int(self.winId()))

    def _on_add_annotation(self, x: int, y: int, label: str, duration_ms: int) -> None:
        now = time.perf_counter()
        dur = max(0.4, min(30.0, duration_ms / 1000.0))
        self.annotations.append(
            OverlayAnnotation(
                x=x,
                y=y,
                label=label or "",
                created_at=now,
                expires_at=now + dur,
            )
        )
        self.update()

    def _on_clear_annotations(self) -> None:
        self.annotations.clear()
        self.update()

    def _on_set_mode(self, mode: str, detail: str) -> None:
        self.mode = mode
        self.detail = detail
        self.update()

    def _tick(self) -> None:
        now = time.perf_counter()
        before = len(self.annotations)
        self.annotations = [a for a in self.annotations if a.expires_at > now]
        if self.annotations or before != len(self.annotations):
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.perf_counter()

        # Draw active visual guidance callouts with smooth cubic-eased motion
        for ann in self.annotations:
            remaining = max(0.0, ann.expires_at - now)
            age = max(0.0, now - ann.created_at)

            # Smooth ease-out entrance (0.22s) and ease-out exit (0.30s)
            enter_t = min(1.0, age / 0.22)
            enter_ease = 1.0 - (1.0 - enter_t) ** 3
            exit_t = min(1.0, remaining / 0.30) if remaining < 0.30 else 1.0
            exit_ease = exit_t * exit_t * (3.0 - 2.0 * exit_t)
            alpha = enter_ease * exit_ease

            # Subtle initial ripple expand + gentle breathing (no jarring bounce)
            breathe = 1.0 + 0.04 * math.sin(age * 3.8)
            r = (ann.radius * (0.72 + 0.28 * enter_ease)) * breathe

            # One-shot subtle ripple ring on appear
            if age < 0.55:
                rip_t = age / 0.55
                rip_e = 1.0 - (1.0 - rip_t) ** 3
                rip_r = ann.radius + 26.0 * rip_e
                rip_a = int(130 * (1.0 - rip_t))
                painter.setPen(QPen(QColor(79, 125, 243, rip_a), 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(ann.x, ann.y), rip_r, rip_r)

            # Soft dark backdrop halo for contrast on bright/white windows
            painter.setPen(QPen(QColor(11, 13, 17, int(140 * alpha)), 6.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(ann.x, ann.y), r, r)

            # Crisp single-accent ring
            painter.setPen(QPen(QColor(79, 125, 243, int(245 * alpha)), 2.6))
            painter.drawEllipse(QPointF(ann.x, ann.y), r, r)

            # Subtle center dot
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(243, 244, 246, int(230 * alpha))))
            painter.drawEllipse(QPointF(ann.x, ann.y), 3.2, 3.2)

            if ann.label:
                font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
                painter.setFont(font)
                fm = QFontMetrics(font)
                pad_x, pad_y = 12, 6
                tw = fm.horizontalAdvance(ann.label)
                th = fm.height()
                box_w = tw + pad_x * 2
                box_h = th + pad_y * 2

                # Smooth slight upward settle on enter
                slide = (1.0 - enter_ease) * 6.0
                bx = ann.x - box_w / 2
                by = ann.y - r - box_h - 12 + slide
                if by < 12:
                    by = ann.y + r + 12 - slide
                bx = max(12.0, min(self.width() - box_w - 12.0, bx))

                rect = QRectF(bx, by, box_w, box_h)
                path = QPainterPath()
                path.addRoundedRect(rect, 8, 8)
                painter.fillPath(path, QBrush(QColor(17, 20, 28, int(235 * alpha))))
                painter.setPen(QPen(QColor(45, 53, 72, int(230 * alpha)), 1.0))
                painter.drawPath(path)

                painter.setPen(QColor(243, 244, 246, int(245 * alpha)))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, ann.label)

        # Compact non-intrusive top-right status pill
        if self.show_status_pill:
            dot_color = MODE_COLORS.get(self.mode, QColor("#9CA3AF"))
            font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = QFontMetrics(font)
            text = f"Co-Pilot: {self.mode}"
            if self.detail:
                text += f"  •  {self.detail}"
            tw = fm.horizontalAdvance(text)
            pill_w = tw + 34
            pill_h = 28
            rect = QRectF(self.width() - pill_w - 16, 14, pill_w, pill_h)

            path = QPainterPath()
            path.addRoundedRect(rect, 14, 14)
            painter.fillPath(path, QBrush(QColor(15, 18, 26, 200)))
            painter.setPen(QPen(QColor(43, 50, 66, 220), 1.0))
            painter.drawPath(path)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(dot_color))
            painter.drawEllipse(QPointF(rect.left() + 14, rect.center().y()), 5, 5)

            painter.setPen(QColor(243, 244, 246, 235))
            text_rect = QRectF(rect.left() + 26, rect.top(), rect.width() - 30, rect.height())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


def _make_tray_icon(color: QColor) -> QIcon:
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QBrush(QColor("#161B26")))
    p.setPen(QPen(color, 3))
    p.drawRoundedRect(3, 3, 26, 26, 7, 7)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(color))
    p.drawEllipse(11, 11, 10, 10)
    p.end()
    return QIcon(pix)


class CoPilotTray(QSystemTrayIcon):
    """Minimal Windows tray icon showing live Co-Pilot mode with Start/Stop/Resume/Test."""

    def __init__(
        self,
        bridge: OverlayBridge,
        on_toggle_pause: Callable[[], None],
        on_resume_kill: Callable[[], None],
        on_test_highlight: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        super().__init__(_make_tray_icon(MODE_COLORS["Listening"]))
        self.setToolTip("Windows-MCP Co-Pilot: Listening")

        menu = QMenu()
        self.status_action = QAction("Mode: Listening", menu)
        self.status_action.setEnabled(False)
        menu.addAction(self.status_action)
        menu.addSeparator()

        act_toggle = QAction("Pause / Resume Automation", menu)
        act_toggle.triggered.connect(on_toggle_pause)
        menu.addAction(act_toggle)

        act_unkill = QAction("Reset Kill-Switch", menu)
        act_unkill.triggered.connect(on_resume_kill)
        menu.addAction(act_unkill)

        act_test = QAction("Test Visual Overlay", menu)
        act_test.triggered.connect(on_test_highlight)
        menu.addAction(act_test)

        menu.addSeparator()
        act_quit = QAction("Stop Co-Pilot", menu)
        act_quit.triggered.connect(on_quit)
        menu.addAction(act_quit)

        self.setContextMenu(menu)
        bridge.set_mode_sig.connect(self._on_mode)

    def _on_mode(self, mode: str, detail: str) -> None:
        color = MODE_COLORS.get(mode, QColor("#9CA3AF"))
        self.setIcon(_make_tray_icon(color))
        tip = f"Windows-MCP Co-Pilot: {mode}" + (f" ({detail})" if detail else "")
        self.setToolTip(tip)
        self.status_action.setText(f"Mode: {mode}")
