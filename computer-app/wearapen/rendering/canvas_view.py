"""Tkinter drawing surface. Purely a renderer for StrokeEvent objects -- it
doesn't know anything about calibration, sensors, or networking. Swappable
for a different canvas (or an HID forwarder alongside it) without touching
StrokeMapper.

Coordinate convention: StrokeMapper now emits absolute canvas-space
coordinates (x right, y up, origin at the calibrated "paper" center) --
not stroke-relative offsets. This view just flips y (Tkinter canvas is
y-down) and offsets by a single fixed origin (the canvas center); there's
no per-stroke re-anchoring anymore, since positions are already meaningful
and continuous across strokes (lifting the pen and pointing elsewhere
really does move you to a different spot on the "paper").
"""
from __future__ import annotations

import tkinter as tk

from .stroke_mapper import StrokeEvent, StrokeEventType

DEFAULT_LINE_WIDTH = 3
DEFAULT_LINE_COLOR = "#1a1a1a"
TARGET_COLOR = "#cc0000"
TARGET_RADIUS = 8


class CanvasView:
    def __init__(self, parent: tk.Widget, width: int = 800, height: int = 600):
        self.canvas = tk.Canvas(parent, width=width, height=height, bg="white", highlightthickness=0)
        self._last_point: tuple[float, float] | None = None
        self._stroke_ids: list[int] = []
        self._target_ids: list[int] = []

    def pack(self, **kwargs):
        self.canvas.pack(**kwargs)
        return self.canvas

    def clear(self) -> None:
        self.canvas.delete("all")
        self._stroke_ids.clear()
        self._target_ids.clear()
        self._last_point = None

    def _center(self) -> tuple[float, float]:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        return (w / 2 if w > 1 else 400.0, h / 2 if h > 1 else 300.0)

    def _to_pixels(self, x: float, y: float) -> tuple[float, float]:
        cx, cy = self._center()
        return cx + x, cy - y  # flip y: math-up becomes screen-up

    def handle_event(self, event: StrokeEvent) -> None:
        if event.type is StrokeEventType.START:
            self._last_point = self._to_pixels(event.x, event.y)
        elif event.type is StrokeEventType.POINT:
            px, py = self._to_pixels(event.x, event.y)
            if self._last_point is not None:
                line_id = self.canvas.create_line(
                    *self._last_point, px, py,
                    width=DEFAULT_LINE_WIDTH, fill=DEFAULT_LINE_COLOR,
                    capstyle=tk.ROUND, joinstyle=tk.ROUND,
                )
                self._stroke_ids.append(line_id)
            self._last_point = (px, py)
        elif event.type is StrokeEventType.END:
            self._last_point = None

    def show_target(self, x: float, y: float, label: str | None = None) -> None:
        """Draw a crosshair at a calibration target position (math-space
        coords, same convention as StrokeEvent) so the user knows where on
        the real canvas to point during the calibration wizard."""
        px, py = self._to_pixels(x, y)
        r = TARGET_RADIUS
        self._target_ids.append(
            self.canvas.create_line(px - r, py, px + r, py, fill=TARGET_COLOR, width=2, tags="target")
        )
        self._target_ids.append(
            self.canvas.create_line(px, py - r, px, py + r, fill=TARGET_COLOR, width=2, tags="target")
        )
        if label:
            self._target_ids.append(
                self.canvas.create_text(
                    px, py - r - 10, text=label, fill=TARGET_COLOR, font=("", 9), tags="target"
                )
            )

    def clear_targets(self) -> None:
        self.canvas.delete("target")
        self._target_ids.clear()
