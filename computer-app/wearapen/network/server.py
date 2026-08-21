"""Raw stream ingestion: accepts the watch's WebSocket connection and turns
each JSON frame into a Sample. No processing happens here -- just parsing
and handing samples off to whatever is consuming them (calibration or live
rendering), via a thread-safe queue so a Tkinter main loop can poll it.

Wire format, one JSON object per WebSocket text frame:
    {"t": <ms since epoch, float>, "qx": .., "qy": .., "qz": .., "qw": .., "pen": <bool>}

Transport choice: a plain WebSocket-over-WiFi TCP connection, not the Wear
Data Layer API and not BLE GATT notify. The Data Layer API batches/queues
messages for reliability, which adds latency that matters at 50-100Hz;
BLE GATT notify would work but is capped by connection-interval/MTU
negotiation (typically 7.5-30ms intervals, ~20-bytes/notify without
negotiating a larger MTU) and needs separate pairing/bonding flow. A raw
WiFi socket keeps latency low and setup simple since the LTE Galaxy Watch 4
already has WiFi. Swapping in a BLE transport later only touches this file.
"""
from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from dataclasses import dataclass

import numpy as np
import websockets


@dataclass
class Sample:
    t: float
    quat: np.ndarray  # [w, x, y, z], normalized
    pen: bool


class StreamServer:
    def __init__(self, host: str = "0.0.0.0", port: int = 8765):
        self.host = host
        self.port = port
        self.sample_queue: "queue.Queue[Sample]" = queue.Queue()
        self.status_queue: "queue.Queue[str]" = queue.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event: asyncio.Event | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._loop is not None and self._stop_event is not None:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except Exception as exc:  # surface startup failures (e.g. port in use)
            self.status_queue.put(f"error: {exc}")
        finally:
            self._loop.close()

    async def _serve(self) -> None:
        self._stop_event = asyncio.Event()

        async def handler(websocket):
            peer = getattr(websocket, "remote_address", ("?", 0))
            self.status_queue.put(f"connected: {peer[0]}")
            try:
                async for message in websocket:
                    sample = _parse_sample(message)
                    if sample is not None:
                        self.sample_queue.put(sample)
            except websockets.ConnectionClosed:
                pass
            finally:
                self.status_queue.put("disconnected")

        async with websockets.serve(handler, self.host, self.port, max_size=2 ** 16):
            self.status_queue.put(f"listening on {self.host}:{self.port}")
            await self._stop_event.wait()


def _parse_sample(message: str) -> Sample | None:
    try:
        data = json.loads(message)
        quat = np.array(
            [data["qw"], data["qx"], data["qy"], data["qz"]], dtype=np.float64
        )
        norm = np.linalg.norm(quat)
        if norm < 1e-6:
            return None
        quat /= norm
        t = float(data.get("t", time.time() * 1000.0))
        pen = bool(data.get("pen", False))
        return Sample(t=t, quat=quat, pen=pen)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None  # malformed frame -- drop it, don't crash the stream
