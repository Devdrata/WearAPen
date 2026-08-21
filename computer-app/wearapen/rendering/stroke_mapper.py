"""Live orientation-to-stroke conversion: the only place a calibration gets
applied to real-time samples. Structured so its output (a stream of stroke
start/point/end events with plain (x, y) floats) can be consumed by the
Tkinter canvas today, or forwarded to something else (virtual HID, another
renderer) later without touching this file.

Position is an absolute function of the current orientation + calibration
(see Calibration.absolute_position) -- like a real pen mapping to a fixed
spot on paper -- not an accumulated sum of deltas. That means lifting the
pen and pointing somewhere else on the "paper" before the next pen-down
draws starting from wherever you're now pointing, exactly like picking a
real pen back up. The previous-sample delta is only used as a jitter
filter (is this motion big enough to bother drawing), never accumulated.

Pen-down/up itself comes from two independent signals, OR'd together:
the watch's manual double-tap/button toggle (`pen`, as streamed) and a
level-based "is the wrist currently tilted into its calibrated touching
pose" signal (`Calibration.is_touching`). Either one alone can trigger a
stroke -- the tilt detection makes drawing feel like actually touching a
pen to a surface, and the manual toggle is a fallback if that detection
is ever unreliable (auto-detect is disabled entirely, always False, until
a touch stage has been calibrated -- see Calibration.identity()).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

import numpy as np

from ..calibration.calibrator import Calibration
from ..orientation import quat_log_delta


class StrokeEventType(Enum):
    START = auto()
    POINT = auto()
    END = auto()


@dataclass
class StrokeEvent:
    type: StrokeEventType
    x: float = 0.0
    y: float = 0.0


class StrokeMapper:
    def __init__(self, calibration: Calibration):
        self.calibration = calibration
        self._prev_quat: np.ndarray | None = None
        self._pen_down = False

    def set_calibration(self, calibration: Calibration) -> None:
        """Swap in a freshly (re)computed calibration. Takes effect on the
        next sample; doesn't retroactively change strokes already drawn."""
        self.calibration = calibration

    def feed(self, quat: np.ndarray, pen: bool) -> list[StrokeEvent]:
        pos = self.calibration.absolute_position(quat)
        pen = pen or self.calibration.is_touching(quat)

        moved_enough = True
        if self._prev_quat is not None:
            delta = quat_log_delta(self._prev_quat, quat)
            moved_enough = np.linalg.norm(delta) >= self.calibration.deadzone_rad
        self._prev_quat = quat

        events: list[StrokeEvent] = []

        if pen and not self._pen_down:
            self._pen_down = True
            events.append(StrokeEvent(StrokeEventType.START, float(pos[0]), float(pos[1])))
        elif not pen and self._pen_down:
            self._pen_down = False
            events.append(StrokeEvent(StrokeEventType.END))
        elif pen and self._pen_down and moved_enough:
            events.append(StrokeEvent(StrokeEventType.POINT, float(pos[0]), float(pos[1])))

        return events
