"""Low-latency primary-monitor screen capture & DPI-aware coordinate mapping."""

from __future__ import annotations

import base64
import ctypes
import io
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import mss
from PIL import Image


def enable_windows_dpi_awareness() -> float:
    """Enable Per-Monitor V2 DPI awareness on Windows and return primary scale factor."""
    if sys.platform != "win32":
        return 1.0
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    try:
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, hdc)
        return max(1.0, dpi / 96.0)
    except Exception:
        return 1.0


@dataclass(frozen=True)
class CapturedFrame:
    jpeg_bytes: bytes
    b64_jpeg: str
    frame_width: int
    frame_height: int
    monitor_left: int
    monitor_top: int
    monitor_width: int
    monitor_height: int
    dpi_scale: float
    timestamp: float


class CoordinateMapper:
    """Maps coordinates from downscaled capture frames (or normalized 0..1 / 0..1000)
    back to real physical Windows virtual-desktop pixel coordinates (DPI-aware)."""

    def __init__(
        self,
        monitor_left: int = 0,
        monitor_top: int = 0,
        monitor_width: int = 1920,
        monitor_height: int = 1080,
        frame_width: int = 1280,
        frame_height: int = 720,
        dpi_scale: float = 1.0,
    ) -> None:
        self._lock = threading.Lock()
        self.monitor_left = monitor_left
        self.monitor_top = monitor_top
        self.monitor_width = max(1, monitor_width)
        self.monitor_height = max(1, monitor_height)
        self.frame_width = max(1, frame_width)
        self.frame_height = max(1, frame_height)
        self.dpi_scale = max(1.0, dpi_scale)

    def update_from_frame(self, frame: CapturedFrame) -> None:
        with self._lock:
            self.monitor_left = frame.monitor_left
            self.monitor_top = frame.monitor_top
            self.monitor_width = max(1, frame.monitor_width)
            self.monitor_height = max(1, frame.monitor_height)
            self.frame_width = max(1, frame.frame_width)
            self.frame_height = max(1, frame.frame_height)
            self.dpi_scale = max(1.0, frame.dpi_scale)

    def to_screen(self, x: float, y: float, coord_space: str = "frame") -> Tuple[int, int]:
        """Convert (x, y) into physical screen coordinates clamped to the active monitor.

        coord_space:
          - "frame": pixel coordinates in the downscaled ~1280px image sent to the model
          - "normalized": 0.0..1.0 range
          - "norm1000": 0..1000 normalized range
          - "screen": already physical screen coordinates
        """
        with self._lock:
            if coord_space == "screen":
                sx, sy = x, y
            elif coord_space == "normalized" or (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and coord_space == "auto"):
                sx = self.monitor_left + x * self.monitor_width
                sy = self.monitor_top + y * self.monitor_height
            elif coord_space == "norm1000":
                sx = self.monitor_left + (x / 1000.0) * self.monitor_width
                sy = self.monitor_top + (y / 1000.0) * self.monitor_height
            else:
                # Default: downscaled frame coordinates (e.g. 1280x720) -> real monitor pixels
                scale_x = self.monitor_width / float(self.frame_width)
                scale_y = self.monitor_height / float(self.frame_height)
                sx = self.monitor_left + x * scale_x
                sy = self.monitor_top + y * scale_y

            clamped_x = int(round(max(self.monitor_left, min(self.monitor_left + self.monitor_width - 1, sx))))
            clamped_y = int(round(max(self.monitor_top, min(self.monitor_top + self.monitor_height - 1, sy))))
            return clamped_x, clamped_y

    def to_overlay_local(self, screen_x: int, screen_y: int) -> Tuple[int, int]:
        """Convert physical screen coordinates to logical Qt coordinates on the overlay."""
        with self._lock:
            lx = (screen_x - self.monitor_left) / self.dpi_scale
            ly = (screen_y - self.monitor_top) / self.dpi_scale
            return int(round(lx)), int(round(ly))

    def describe(self) -> str:
        with self._lock:
            return (
                f"frame={self.frame_width}x{self.frame_height} -> "
                f"monitor={self.monitor_width}x{self.monitor_height} "
                f"@ ({self.monitor_left},{self.monitor_top}), dpi={self.dpi_scale:.2f}x"
            )


class ScreenCapturer:
    """Continuous low-latency screen capture loop using mss + Pillow JPEG compression."""

    def __init__(
        self,
        mapper: CoordinateMapper,
        target_width: int = 1280,
        fps: float = 1.5,
        jpeg_quality: int = 70,
        monitor_index: int = 1,
        on_frame: Optional[Callable[[CapturedFrame], None]] = None,
    ) -> None:
        self.mapper = mapper
        self.target_width = max(320, int(target_width))
        self.fps = max(0.2, min(10.0, float(fps)))
        self.jpeg_quality = max(30, min(95, int(jpeg_quality)))
        self.monitor_index = monitor_index
        self.on_frame = on_frame
        self.dpi_scale = enable_windows_dpi_awareness()

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._latest: Optional[CapturedFrame] = None
        self._lock = threading.Lock()

    def capture_once(self) -> CapturedFrame:
        with mss.mss() as sct:
            idx = self.monitor_index if self.monitor_index < len(sct.monitors) else 1
            mon = sct.monitors[idx]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        mon_w, mon_h = img.size
        if mon_w > self.target_width:
            new_h = max(1, int(round(mon_h * (self.target_width / float(mon_w)))))
            img = img.resize((self.target_width, new_h), Image.Resampling.BILINEAR)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=True)
        jpeg_bytes = buf.getvalue()

        frame = CapturedFrame(
            jpeg_bytes=jpeg_bytes,
            b64_jpeg=base64.b64encode(jpeg_bytes).decode("ascii"),
            frame_width=img.width,
            frame_height=img.height,
            monitor_left=int(mon["left"]),
            monitor_top=int(mon["top"]),
            monitor_width=int(mon["width"]),
            monitor_height=int(mon["height"]),
            dpi_scale=self.dpi_scale,
            timestamp=time.time(),
        )
        self.mapper.update_from_frame(frame)
        with self._lock:
            self._latest = frame
        return frame

    @property
    def latest_frame(self) -> Optional[CapturedFrame]:
        with self._lock:
            return self._latest

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="ScreenCapturer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        interval = 1.0 / self.fps
        with mss.mss() as sct:
            while not self._stop_event.is_set():
                t0 = time.perf_counter()
                try:
                    idx = self.monitor_index if self.monitor_index < len(sct.monitors) else 1
                    mon = sct.monitors[idx]
                    raw = sct.grab(mon)
                    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                    mon_w, mon_h = img.size
                    if mon_w > self.target_width:
                        new_h = max(1, int(round(mon_h * (self.target_width / float(mon_w)))))
                        img = img.resize((self.target_width, new_h), Image.Resampling.BILINEAR)

                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=True)
                    jpeg_bytes = buf.getvalue()

                    frame = CapturedFrame(
                        jpeg_bytes=jpeg_bytes,
                        b64_jpeg=base64.b64encode(jpeg_bytes).decode("ascii"),
                        frame_width=img.width,
                        frame_height=img.height,
                        monitor_left=int(mon["left"]),
                        monitor_top=int(mon["top"]),
                        monitor_width=int(mon["width"]),
                        monitor_height=int(mon["height"]),
                        dpi_scale=self.dpi_scale,
                        timestamp=time.time(),
                    )
                    self.mapper.update_from_frame(frame)
                    with self._lock:
                        self._latest = frame
                    if self.on_frame:
                        self.on_frame(frame)
                except Exception:
                    pass
                elapsed = time.perf_counter() - t0
                wait = max(0.02, interval - elapsed)
                self._stop_event.wait(wait)
