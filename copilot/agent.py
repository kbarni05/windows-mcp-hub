"""Realtime multimodal AI backend (OpenAI Realtime + Gemini Live) with audio I/O & tool calling."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import sounddevice as sd
import websockets

from copilot.capture import CapturedFrame, CoordinateMapper, ScreenCapturer
from copilot.controller import OSController


GUIDE_VS_ACT_SYSTEM_PROMPT = """You are a real-time Windows desktop co-pilot (Skydive mode).
You continuously see the user's primary monitor (downscaled to ~1280px wide) and hear the user's voice.

## Core Policy: Guide vs. Act
1. **GUIDE (Visual Highlight Only)** — When the user asks "where is...", "how do I...", "show me...", or asks an exploratory question:
   - Use ONLY `draw_overlay(x, y, label, duration_ms)` to draw a non-blocking visual highlight ring + short label directly on the target UI element.
   - Do NOT move the cursor or click unless the user explicitly asks you to perform the action.
2. **ACT (Direct OS Control)** — When the user gives an explicit command ("click X", "type Y", "open Z", "scroll down", "close that tab"):
   - Optionally call `draw_overlay` briefly to show intent, then execute the requested OS tool (`click`, `move_mouse`, `type_text`, `press_hotkey`, `scroll`).
   - Keep actions crisp, one step at a time, and observe the updated screen before chaining risky steps.
3. **CONFIRM DESTRUCTIVE ACTIONS** — Before deleting files, uninstalling programs, sending messages/emails, submitting payments, changing BIOS/system/security settings, or running destructive commands:
   - STOP and verbally ask the user for explicit confirmation first.
4. **INSTANT USER OVERRIDE** — If any tool returns `PAUSED` or `BLOCKED` (user moved the mouse, typed, or hit Double-Esc), immediately call `yield_control()` or stop acting, acknowledge calmly, and wait for the user's next instruction.
5. **COORDINATES** — Always pass `(x, y)` coordinates in the pixel space of the current screen frame you see (width ~1280px, origin at top-left `(0, 0)`). Keep voice responses concise, friendly, and natural.
"""


TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "name": "draw_overlay",
        "description": "Draw a non-blocking visual highlight circle and label on the screen without moving the user's mouse. Use this for 'where/how' guidance.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Horizontal pixel coordinate in the current screen frame."},
                "y": {"type": "number", "description": "Vertical pixel coordinate in the current screen frame."},
                "label": {"type": "string", "description": "Short callout label shown next to the highlight."},
                "duration_ms": {
                    "type": "integer",
                    "description": "How long to show the highlight in milliseconds (default 3500).",
                    "default": 3500,
                },
            },
            "required": ["x", "y", "label"],
        },
    },
    {
        "type": "function",
        "name": "click",
        "description": "Click at (x, y) in the current screen frame. Only use when the user explicitly asks to perform an action.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Horizontal pixel coordinate in the current screen frame."},
                "y": {"type": "number", "description": "Vertical pixel coordinate in the current screen frame."},
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "default": "left",
                },
                "double": {"type": "boolean", "default": False},
            },
            "required": ["x", "y"],
        },
    },
    {
        "type": "function",
        "name": "move_mouse",
        "description": "Move the mouse cursor to (x, y) in the current screen frame without clicking.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
            },
            "required": ["x", "y"],
        },
    },
    {
        "type": "function",
        "name": "type_text",
        "description": "Type text into the currently focused field.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to type."},
            },
            "required": ["text"],
        },
    },
    {
        "type": "function",
        "name": "press_hotkey",
        "description": "Press a key or key combination, e.g. ['ctrl', 'c'], ['alt', 'tab'], ['enter'].",
        "parameters": {
            "type": "object",
            "properties": {
                "keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ordered list of key names to press together.",
                }
            },
            "required": ["keys"],
        },
    },
    {
        "type": "function",
        "name": "scroll",
        "description": "Scroll horizontally (dx) and/or vertically (dy). Positive dy scrolls up, negative dy scrolls down.",
        "parameters": {
            "type": "object",
            "properties": {
                "dx": {"type": "integer", "default": 0},
                "dy": {"type": "integer", "default": 0},
            },
            "required": ["dx", "dy"],
        },
    },
    {
        "type": "function",
        "name": "yield_control",
        "description": "Clear all pending automated actions and immediately hand control back to the user.",
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
]


def gemini_tool_declarations() -> List[Dict[str, Any]]:
    """Convert canonical OpenAI-style tool schemas into Gemini Live functionDeclarations."""
    decls = []
    for t in TOOL_SCHEMAS:
        params = dict(t["parameters"])
        decls.append(
            {
                "name": t["name"],
                "description": t["description"],
                "parameters": params,
            }
        )
    return [{"functionDeclarations": decls}]


@dataclass
class AgentConfig:
    provider: str = "openai"  # "openai" | "gemini"
    openai_api_key: str = ""
    openai_model: str = "gpt-realtime"
    openai_voice: str = "alloy"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash-native-audio-preview-12-2025"
    gemini_voice: str = "Aoede"
    audio_enabled: bool = True
    mic_device: Optional[str] = None
    speaker_device: Optional[str] = None
    guide_only: bool = False

    @classmethod
    def from_env(cls) -> "AgentConfig":
        return cls(
            provider=os.getenv("COPILOT_PROVIDER", "openai").strip().lower() or "openai",
            openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            openai_model=os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime").strip(),
            openai_voice=os.getenv("OPENAI_VOICE", "alloy").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025").strip(),
            gemini_voice=os.getenv("GEMINI_VOICE", "Aoede").strip(),
            audio_enabled=os.getenv("COPILOT_AUDIO_ENABLED", "true").strip().lower() != "false",
            mic_device=os.getenv("COPILOT_MIC_DEVICE", "").strip() or None,
            speaker_device=os.getenv("COPILOT_SPEAKER_DEVICE", "").strip() or None,
            guide_only=os.getenv("COPILOT_GUIDE_ONLY", "false").strip().lower() == "true",
        )


class AudioIO:
    """Low-latency PCM16 microphone input & speaker output using sounddevice."""

    def __init__(
        self,
        in_sample_rate: int = 24000,
        out_sample_rate: int = 24000,
        mic_device: Optional[str] = None,
        speaker_device: Optional[str] = None,
        on_mic_chunk: Optional[Callable[[bytes], None]] = None,
    ) -> None:
        self.in_sample_rate = in_sample_rate
        self.out_sample_rate = out_sample_rate
        self.mic_device = mic_device
        self.speaker_device = speaker_device
        self.on_mic_chunk = on_mic_chunk

        self._play_queue: "queue.Queue[bytes]" = queue.Queue(maxsize=200)
        self._in_stream: Optional[sd.RawInputStream] = None
        self._out_stream: Optional[sd.RawOutputStream] = None
        self._play_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def start(self) -> None:
        self._stop.clear()

        def _in_cb(indata, frames, time_info, status):
            if self.on_mic_chunk and not self._stop.is_set():
                try:
                    self.on_mic_chunk(bytes(indata))
                except Exception:
                    pass

        self._in_stream = sd.RawInputStream(
            samplerate=self.in_sample_rate,
            channels=1,
            dtype="int16",
            blocksize=int(self.in_sample_rate * 0.06),  # 60ms low-latency chunks
            device=self.mic_device,
            callback=_in_cb,
        )
        self._out_stream = sd.RawOutputStream(
            samplerate=self.out_sample_rate,
            channels=1,
            dtype="int16",
            device=self.speaker_device,
        )
        self._in_stream.start()
        self._out_stream.start()

        self._play_thread = threading.Thread(target=self._playback_loop, name="AudioPlayback", daemon=True)
        self._play_thread.start()

    def enqueue_audio(self, pcm16: bytes) -> None:
        if not pcm16 or self._stop.is_set():
            return
        try:
            self._play_queue.put_nowait(pcm16)
        except queue.Full:
            try:
                self._play_queue.get_nowait()
                self._play_queue.put_nowait(pcm16)
            except Exception:
                pass

    def flush_playback(self) -> None:
        while True:
            try:
                self._play_queue.get_nowait()
            except queue.Empty:
                break

    def _playback_loop(self) -> None:
        while not self._stop.is_set():
            try:
                chunk = self._play_queue.get(timeout=0.1)
                if self._out_stream is not None:
                    self._out_stream.write(chunk)
            except queue.Empty:
                continue
            except Exception:
                continue

    def stop(self) -> None:
        self._stop.set()
        self.flush_playback()
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None


class ToolDispatcher:
    """Routes AI function calls to Overlay (Guide) and OSController (Act)."""

    def __init__(
        self,
        mapper: CoordinateMapper,
        controller: OSController,
        on_draw_overlay: Callable[[int, int, str, int], None],
        on_clear_overlay: Callable[[], None],
        guide_only: bool = False,
        log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.mapper = mapper
        self.controller = controller
        self.on_draw_overlay = on_draw_overlay
        self.on_clear_overlay = on_clear_overlay
        self.guide_only = guide_only
        self.log = log or (lambda msg: None)

    def execute(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        self.log(f"[tool] {name}({json.dumps(args)})")

        if name == "draw_overlay":
            sx, sy = self.mapper.to_screen(float(args["x"]), float(args["y"]), coord_space="frame")
            lx, ly = self.mapper.to_overlay_local(sx, sy)
            label = str(args.get("label", ""))
            duration_ms = int(args.get("duration_ms", 3500))
            self.on_draw_overlay(lx, ly, label, duration_ms)
            return {"ok": True, "message": f"Highlighted '{label}' at screen ({sx}, {sy}) for {duration_ms}ms."}

        if name == "yield_control":
            self.on_clear_overlay()
            res = self.controller.yield_control()
            return {"ok": res.ok, "message": res.message}

        if self.guide_only:
            return {
                "ok": False,
                "message": "Guide-Only mode is enabled. Use draw_overlay to guide the user instead of OS control.",
            }

        if name == "click":
            res = self.controller.click(
                x=float(args["x"]),
                y=float(args["y"]),
                button=str(args.get("button", "left")),
                double=bool(args.get("double", False)),
            )
            return {"ok": res.ok, "message": res.message}

        if name == "move_mouse":
            res = self.controller.move_mouse(x=float(args["x"]), y=float(args["y"]))
            return {"ok": res.ok, "message": res.message}

        if name == "type_text":
            res = self.controller.type_text(str(args.get("text", "")))
            return {"ok": res.ok, "message": res.message}

        if name == "press_hotkey":
            keys = args.get("keys", [])
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+") if k.strip()]
            res = self.controller.press_hotkey(list(keys))
            return {"ok": res.ok, "message": res.message}

        if name == "scroll":
            res = self.controller.scroll(dx=int(args.get("dx", 0)), dy=int(args.get("dy", 0)))
            return {"ok": res.ok, "message": res.message}

        return {"ok": False, "message": f"Unknown tool: {name}"}


class RealtimeCoPilotAgent:
    """Async WebSocket client streaming live screen frames + mic audio to OpenAI Realtime or Gemini Live."""

    def __init__(
        self,
        config: AgentConfig,
        capturer: ScreenCapturer,
        dispatcher: ToolDispatcher,
        on_log: Optional[Callable[[str], None]] = None,
        on_mode: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.config = config
        self.capturer = capturer
        self.dispatcher = dispatcher
        self.on_log = on_log or (lambda msg: print(msg, flush=True))
        self.on_mode = on_mode or (lambda m, d: None)

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._audio: Optional[AudioIO] = None
        self._mic_queue: Optional[asyncio.Queue] = None
        self._frame_queue: Optional[asyncio.Queue] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_thread, name="RealtimeAgent", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._audio:
            self._audio.stop()
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(lambda: None)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def push_frame(self, frame: CapturedFrame) -> None:
        if self._loop and self._frame_queue and not self._stop_event.is_set():
            def _put():
                assert self._frame_queue is not None
                if self._frame_queue.full():
                    try:
                        self._frame_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    self._frame_queue.put_nowait(frame)
                except asyncio.QueueFull:
                    pass
            self._loop.call_soon_threadsafe(_put)

    def _run_thread(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._async_main())
        except Exception as exc:
            self.on_log(f"[agent] Fatal error: {exc}")
        finally:
            if self._audio:
                self._audio.stop()
            self._loop.close()

    async def _async_main(self) -> None:
        self._mic_queue = asyncio.Queue(maxsize=64)
        self._frame_queue = asyncio.Queue(maxsize=2)

        in_rate = 16000 if self.config.provider == "gemini" else 24000
        out_rate = 24000

        if self.config.audio_enabled:
            def _on_mic(pcm: bytes) -> None:
                if self._loop and self._mic_queue and not self._stop_event.is_set():
                    def _q():
                        assert self._mic_queue is not None
                        if not self._mic_queue.full():
                            self._mic_queue.put_nowait(pcm)
                    self._loop.call_soon_threadsafe(_q)

            try:
                self._audio = AudioIO(
                    in_sample_rate=in_rate,
                    out_sample_rate=out_rate,
                    mic_device=self.config.mic_device,
                    speaker_device=self.config.speaker_device,
                    on_mic_chunk=_on_mic,
                )
                self._audio.start()
                self.on_log(f"[audio] Mic + speaker active ({in_rate}Hz in / {out_rate}Hz out)")
            except Exception as exc:
                self.on_log(f"[audio] Could not open audio devices ({exc}) — continuing without audio.")
                self._audio = None

        if self.config.provider == "gemini":
            if not self.config.gemini_api_key:
                self.on_log("[agent] Missing GEMINI_API_KEY in .env — running in offline/overlay-only standby.")
                self.on_mode("Paused", "Missing GEMINI_API_KEY")
                while not self._stop_event.is_set():
                    await asyncio.sleep(0.5)
                return
            await self._run_gemini_live()
        else:
            if not self.config.openai_api_key:
                self.on_log("[agent] Missing OPENAI_API_KEY in .env — running in offline/overlay-only standby.")
                self.on_mode("Paused", "Missing OPENAI_API_KEY")
                while not self._stop_event.is_set():
                    await asyncio.sleep(0.5)
                return
            await self._run_openai_realtime()

    # ------------------------------------------------------------------ OpenAI Realtime
    async def _run_openai_realtime(self) -> None:
        url = f"wss://api.openai.com/v1/realtime?model={self.config.openai_model}"
        headers = {
            "Authorization": f"Bearer {self.config.openai_api_key}",
            "OpenAI-Beta": "realtime=v1",
        }
        self.on_log(f"[openai] Connecting to {self.config.openai_model}...")
        async with websockets.connect(url, additional_headers=headers, max_size=16 * 1024 * 1024) as ws:
            await ws.send(
                json.dumps(
                    {
                        "type": "session.update",
                        "session": {
                            "instructions": GUIDE_VS_ACT_SYSTEM_PROMPT,
                            "voice": self.config.openai_voice,
                            "modalities": ["audio", "text"],
                            "input_audio_format": "pcm16",
                            "output_audio_format": "pcm16",
                            "turn_detection": {"type": "server_vad"},
                            "tools": TOOL_SCHEMAS,
                            "tool_choice": "auto",
                        },
                    }
                )
            )
            self.on_log("[openai] Realtime session connected! Listening...")
            self.on_mode("Listening", f"OpenAI ({self.config.openai_model})")

            async def send_mic():
                assert self._mic_queue is not None
                while not self._stop_event.is_set():
                    try:
                        pcm = await asyncio.wait_for(self._mic_queue.get(), timeout=0.2)
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "input_audio_buffer.append",
                                    "audio": base64.b64encode(pcm).decode("ascii"),
                                }
                            )
                        )
                    except asyncio.TimeoutError:
                        continue

            async def send_frames():
                assert self._frame_queue is not None
                while not self._stop_event.is_set():
                    try:
                        frame: CapturedFrame = await asyncio.wait_for(self._frame_queue.get(), timeout=0.5)
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "conversation.item.create",
                                    "item": {
                                        "type": "message",
                                        "role": "user",
                                        "content": [
                                            {
                                                "type": "input_image",
                                                "image_url": f"data:image/jpeg;base64,{frame.b64_jpeg}",
                                            }
                                        ],
                                    },
                                }
                            )
                        )
                    except asyncio.TimeoutError:
                        continue

            async def recv_events():
                async for raw in ws:
                    if self._stop_event.is_set():
                        break
                    ev = json.loads(raw)
                    etype = ev.get("type", "")

                    if etype == "response.audio.delta" and self._audio:
                        delta = ev.get("delta")
                        if delta:
                            self._audio.enqueue_audio(base64.b64decode(delta))
                    elif etype == "input_audio_buffer.speech_started" and self._audio:
                        self._audio.flush_playback()
                    elif etype == "response.audio_transcript.done":
                        txt = ev.get("transcript", "").strip()
                        if txt:
                            self.on_log(f"[ai] {txt}")
                    elif etype == "response.function_call_arguments.done":
                        call_id = ev.get("call_id", "")
                        fn_name = ev.get("name", "")
                        raw_args = ev.get("arguments", "{}")
                        try:
                            fn_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                        except Exception:
                            fn_args = {}
                        result = await asyncio.to_thread(self.dispatcher.execute, fn_name, fn_args)
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "conversation.item.create",
                                    "item": {
                                        "type": "function_call_output",
                                        "call_id": call_id,
                                        "output": json.dumps(result),
                                    },
                                }
                            )
                        )
                        await ws.send(json.dumps({"type": "response.create"}))
                    elif etype == "error":
                        self.on_log(f"[openai error] {ev.get('error', ev)}")

            await asyncio.gather(send_mic(), send_frames(), recv_events())

    # ------------------------------------------------------------------ Gemini Live
    async def _run_gemini_live(self) -> None:
        url = (
            "wss://generativelanguage.googleapis.com/ws/"
            "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
            f"?key={self.config.gemini_api_key}"
        )
        model_path = (
            self.config.gemini_model
            if self.config.gemini_model.startswith("models/")
            else f"models/{self.config.gemini_model}"
        )
        self.on_log(f"[gemini] Connecting to {model_path}...")
        async with websockets.connect(url, max_size=16 * 1024 * 1024) as ws:
            setup_msg = {
                "setup": {
                    "model": model_path,
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {
                                "prebuiltVoiceConfig": {"voiceName": self.config.gemini_voice}
                            }
                        },
                    },
                    "systemInstruction": {
                        "parts": [{"text": GUIDE_VS_ACT_SYSTEM_PROMPT}],
                    },
                    "tools": gemini_tool_declarations(),
                }
            }
            await ws.send(json.dumps(setup_msg))
            self.on_log("[gemini] Live session connected! Listening...")
            self.on_mode("Listening", f"Gemini ({self.config.gemini_model})")

            async def send_mic():
                assert self._mic_queue is not None
                while not self._stop_event.is_set():
                    try:
                        pcm = await asyncio.wait_for(self._mic_queue.get(), timeout=0.2)
                        await ws.send(
                            json.dumps(
                                {
                                    "realtimeInput": {
                                        "mediaChunks": [
                                            {
                                                "mimeType": "audio/pcm;rate=16000",
                                                "data": base64.b64encode(pcm).decode("ascii"),
                                            }
                                        ]
                                    }
                                }
                            )
                        )
                    except asyncio.TimeoutError:
                        continue

            async def send_frames():
                assert self._frame_queue is not None
                while not self._stop_event.is_set():
                    try:
                        frame: CapturedFrame = await asyncio.wait_for(self._frame_queue.get(), timeout=0.5)
                        await ws.send(
                            json.dumps(
                                {
                                    "realtimeInput": {
                                        "mediaChunks": [
                                            {
                                                "mimeType": "image/jpeg",
                                                "data": frame.b64_jpeg,
                                            }
                                        ]
                                    }
                                }
                            )
                        )
                    except asyncio.TimeoutError:
                        continue

            async def recv_events():
                async for raw in ws:
                    if self._stop_event.is_set():
                        break
                    ev = json.loads(raw)

                    server_content = ev.get("serverContent")
                    if server_content:
                        if server_content.get("interrupted") and self._audio:
                            self._audio.flush_playback()
                        model_turn = server_content.get("modelTurn", {})
                        for part in model_turn.get("parts", []):
                            if "text" in part:
                                self.on_log(f"[ai] {part['text']}")
                            inline = part.get("inlineData")
                            if inline and inline.get("mimeType", "").startswith("audio/pcm") and self._audio:
                                self._audio.enqueue_audio(base64.b64decode(inline["data"]))

                    tool_call = ev.get("toolCall")
                    if tool_call:
                        responses = []
                        for fc in tool_call.get("functionCalls", []):
                            call_id = fc.get("id", "")
                            fn_name = fc.get("name", "")
                            fn_args = fc.get("args", {}) or {}
                            result = await asyncio.to_thread(self.dispatcher.execute, fn_name, fn_args)
                            responses.append({"id": call_id, "name": fn_name, "response": result})
                        if responses:
                            await ws.send(json.dumps({"toolResponse": {"functionResponses": responses}}))

            await asyncio.gather(send_mic(), send_frames(), recv_events())
