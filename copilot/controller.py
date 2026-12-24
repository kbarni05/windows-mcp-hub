"""OS Control (pyautogui) + Hardware Interrupt & Double-Esc Kill-Switch (pynput)."""

from __future__ import annotations

import math
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import pyautogui
from pynput import keyboard as pynput_kb
from pynput import mouse as pynput_mouse

from copilot.capture import CoordinateMapper

# Prevent pyautogui's corner fail-safe from crashing background worker;
# we enforce our own much stronger Double-Esc kill-switch & 50px hardware interrupt.
pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.03


@dataclass
class ActionResult:
    ok: bool
    message: str
    screen_coords: Optional[Tuple[int, int]] = None


class OSController:
    """Thread-safe OS input controller with non-negotiable user-override safety:

    1. Global kill-switch: pressing Esc twice quickly cancels all queued actions and
       mutes tool execution until explicitly reset.
    2. Hardware interrupt: manual mouse movement (>50px from last programmatic position)
       or any manual keystroke pauses automated OS actions for 2.0 seconds so the user
       always wins control.
    """

    def __init__(
        self,
        mapper: CoordinateMapper,
        pause_seconds: float = 2.0,
        mouse_interrupt_px: float = 50.0,
        double_esc_window: float = 0.45,
        on_mode_change: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.mapper = mapper
        self.pause_seconds = max(0.5, float(pause_seconds))
        self.mouse_interrupt_px = max(10.0, float(mouse_interrupt_px))
        self.double_esc_window = max(0.15, float(double_esc_window))
        self.on_mode_change = on_mode_change

        self._lock = threading.Lock()
        self._killed = False
        self._manual_pause = False
        self._paused_until = 0.0
        self._last_esc_time = 0.0

        # Synthetic-event filtering so our own mouse/keyboard actions don't trip interrupts
        self._synth_active_until = 0.0
        self._expected_mouse_pos: Optional[Tuple[int, int]] = None
        self._last_user_mouse_pos: Optional[Tuple[int, int]] = None

        self._action_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._mouse_listener: Optional[pynput_mouse.Listener] = None
        self._kb_listener: Optional[pynput_kb.Listener] = None
        self._started = False

    # ------------------------------------------------------------------ Lifecycle
    def start_listeners(self) -> None:
        if self._started:
            return
        self._started = True
        self._mouse_listener = pynput_mouse.Listener(on_move=self._on_mouse_move)
        self._kb_listener = pynput_kb.Listener(on_press=self._on_key_press)
        self._mouse_listener.start()
        self._kb_listener.start()
        self._emit_mode("Listening", "Double-Esc kill-switch active")

    def stop_listeners(self) -> None:
        self._started = False
        for lst in (self._mouse_listener, self._kb_listener):
            if lst is not None:
                try:
                    lst.stop()
                except Exception:
                    pass
        self._mouse_listener = None
        self._kb_listener = None

    # ------------------------------------------------------------------ Safety State
    @property
    def is_killed(self) -> bool:
        with self._lock:
            return self._killed

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._manual_pause or (time.perf_counter() < self._paused_until)

    def current_mode(self) -> Tuple[str, str]:
        with self._lock:
            if self._killed:
                return "Killed", "Double-Esc pressed (tools muted)"
            if self._manual_pause:
                return "Paused", "Manually paused"
            rem = self._paused_until - time.perf_counter()
            if rem > 0:
                return "Paused", f"User override ({rem:.1f}s)"
            return "Listening", "Ready"

    def _emit_mode(self, mode: str, detail: str = "") -> None:
        if self.on_mode_change:
            try:
                self.on_mode_change(mode, detail)
            except Exception:
                pass

    def trigger_kill_switch(self) -> None:
        with self._lock:
            self._killed = True
            self._clear_queue_locked()
        self._emit_mode("Killed", "Double-Esc kill-switch triggered")

    def reset_kill_switch(self) -> None:
        with self._lock:
            self._killed = False
            self._manual_pause = False
            self._paused_until = 0.0
        self._emit_mode("Listening", "Kill-switch reset")

    def toggle_manual_pause(self) -> bool:
        with self._lock:
            self._manual_pause = not self._manual_pause
            paused = self._manual_pause
            if paused:
                self._clear_queue_locked()
        if paused:
            self._emit_mode("Paused", "Paused from tray")
        else:
            self._emit_mode("Listening", "Resumed")
        return paused

    def yield_control(self) -> ActionResult:
        with self._lock:
            self._clear_queue_locked()
            self._paused_until = max(self._paused_until, time.perf_counter() + self.pause_seconds)
        self._emit_mode("Paused", "Yielded control to user")
        return ActionResult(True, "Cleared pending actions and yielded control to the user.")

    def _clear_queue_locked(self) -> None:
        while True:
            try:
                self._action_queue.get_nowait()
            except queue.Empty:
                break

    def _trigger_user_interrupt(self, reason: str) -> None:
        with self._lock:
            if self._killed:
                return
            self._paused_until = time.perf_counter() + self.pause_seconds
            self._clear_queue_locked()
        self._emit_mode("Paused", f"{reason} ({self.pause_seconds:.0f}s)")

    # ------------------------------------------------------------------ pynput Callbacks
    def _on_mouse_move(self, x: int, y: int) -> None:
        now = time.perf_counter()
        with self._lock:
            if now < self._synth_active_until and self._expected_mouse_pos is not None:
                dist = math.hypot(x - self._expected_mouse_pos[0], y - self._expected_mouse_pos[1])
                if dist <= self.mouse_interrupt_px:
                    self._last_user_mouse_pos = (x, y)
                    return

            prev = self._last_user_mouse_pos
            if prev is None:
                self._last_user_mouse_pos = (x, y)
                return

            moved = math.hypot(x - prev[0], y - prev[1])
            if moved > self.mouse_interrupt_px:
                self._last_user_mouse_pos = (x, y)
                should_pause = True
            else:
                should_pause = False

        if should_pause:
            self._trigger_user_interrupt("Mouse moved")

    def _on_key_press(self, key) -> None:
        now = time.perf_counter()

        # Global Double-Esc kill-switch ALWAYS wins (even during synthetic input!)
        if key == pynput_kb.Key.esc:
            with self._lock:
                delta = now - self._last_esc_time
                self._last_esc_time = now
            if 0.02 < delta <= self.double_esc_window:
                self.trigger_kill_switch()
                return

        with self._lock:
            if now < self._synth_active_until:
                return

        self._trigger_user_interrupt("Keyboard input")

    # ------------------------------------------------------------------ Safety Gate
    def _check_can_act(self) -> Optional[ActionResult]:
        with self._lock:
            if self._killed:
                return ActionResult(False, "BLOCKED: Global kill-switch (Double-Esc) is active.")
            if self._manual_pause:
                return ActionResult(False, "BLOCKED: Automation is manually paused.")
            rem = self._paused_until - time.perf_counter()
            if rem > 0:
                return ActionResult(False, f"PAUSED: User hardware interrupt active ({rem:.1f}s left).")
        return None

    def _begin_synth(self, target_pos: Optional[Tuple[int, int]] = None, window: float = 0.25) -> None:
        with self._lock:
            self._synth_active_until = time.perf_counter() + window
            if target_pos is not None:
                self._expected_mouse_pos = target_pos
                self._last_user_mouse_pos = target_pos

    # ------------------------------------------------------------------ OS Tool Implementations
    def move_mouse(self, x: float, y: float, coord_space: str = "frame") -> ActionResult:
        blocked = self._check_can_act()
        if blocked:
            return blocked
        sx, sy = self.mapper.to_screen(x, y, coord_space=coord_space)
        self._emit_mode("Acting", f"Move → ({sx}, {sy})")
        self._begin_synth((sx, sy), window=0.35)
        pyautogui.moveTo(sx, sy, duration=0.12)
        self._emit_mode("Listening", "Ready")
        return ActionResult(True, f"Moved mouse to ({sx}, {sy}).", (sx, sy))

    def click(
        self,
        x: float,
        y: float,
        button: str = "left",
        double: bool = False,
        coord_space: str = "frame",
    ) -> ActionResult:
        blocked = self._check_can_act()
        if blocked:
            return blocked
        btn = button if button in ("left", "right", "middle") else "left"
        sx, sy = self.mapper.to_screen(x, y, coord_space=coord_space)
        clicks = 2 if double else 1
        self._emit_mode("Acting", f"{'Double-click' if double else 'Click'} {btn} @ ({sx}, {sy})")
        self._begin_synth((sx, sy), window=0.4)
        pyautogui.click(x=sx, y=sy, clicks=clicks, interval=0.06, button=btn)
        self._emit_mode("Listening", "Ready")
        return ActionResult(True, f"Clicked {btn} ({clicks}x) at ({sx}, {sy}).", (sx, sy))

    def type_text(self, text: str) -> ActionResult:
        blocked = self._check_can_act()
        if blocked:
            return blocked
        if not text:
            return ActionResult(True, "Nothing to type.")
        self._emit_mode("Acting", f"Typing {len(text)} chars")
        self._begin_synth(window=max(0.4, len(text) * 0.03 + 0.3))
        pyautogui.write(text, interval=0.015)
        self._emit_mode("Listening", "Ready")
        return ActionResult(True, f"Typed {len(text)} characters.")

    def press_hotkey(self, keys: List[str]) -> ActionResult:
        blocked = self._check_can_act()
        if blocked:
            return blocked
        norm = [k.strip().lower() for k in keys if str(k).strip()]
        if not norm:
            return ActionResult(False, "No keys provided.")
        self._emit_mode("Acting", f"Hotkey {'+'.join(norm)}")
        self._begin_synth(window=0.35)
        if len(norm) == 1:
            pyautogui.press(norm[0])
        else:
            pyautogui.hotkey(*norm)
        self._emit_mode("Listening", "Ready")
        return ActionResult(True, f"Pressed hotkey {'+'.join(norm)}.")

    def scroll(self, dx: int = 0, dy: int = 0) -> ActionResult:
        blocked = self._check_can_act()
        if blocked:
            return blocked
        self._emit_mode("Acting", f"Scroll ({dx}, {dy})")
        self._begin_synth(window=0.3)
        if dy:
            pyautogui.scroll(int(dy))
        if dx and hasattr(pyautogui, "hscroll"):
            pyautogui.hscroll(int(dx))
        self._emit_mode("Listening", "Ready")
        return ActionResult(True, f"Scrolled dx={dx}, dy={dy}.")
