import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wearapen.calibration.calibrator import Calibration
from wearapen.orientation import quat_multiply, quat_normalize
from wearapen.rendering.stroke_mapper import StrokeMapper, StrokeEventType


def _quat_from_axis_angle(axis, angle):
    axis = np.array(axis, dtype=float)
    axis = axis / np.linalg.norm(axis)
    half = angle / 2.0
    return quat_normalize(np.array([math.cos(half), *(axis * math.sin(half))]))


def _identity_calibration():
    """Auto touch-detection disabled (touch_threshold=0) -- pen state comes
    purely from the manual `pen` bit, matching pre-touch-stage behavior."""
    return Calibration(
        projection=np.array([[1.0, 0.0], [0.0, 1.0], [0.0, 0.0]]),
        matrix=np.eye(2) * 100.0,
        translation=np.zeros(2),
        deadzone_rad=0.005,
        baseline_quat=np.array([1.0, 0.0, 0.0, 0.0]),
        touch_axis=np.zeros(3),
        touch_threshold=0.0,
        target_amplitude=100.0,
        fit_residual_px=0.0,
        created_at="",
    )


def _calibration_with_touch():
    """Touch calibrated along +X: tilting past 0.1 rad on that axis counts
    as 'touching' regardless of the manual pen bit."""
    cal = _identity_calibration()
    cal.touch_axis = np.array([1.0, 0.0, 0.0])
    cal.touch_threshold = 0.1
    return cal


def test_pen_down_starts_at_current_absolute_position():
    cal = _identity_calibration()
    mapper = StrokeMapper(cal)
    q = _quat_from_axis_angle([0, 1, 0], 0.1)
    events = mapper.feed(q, pen=True)
    assert len(events) == 1
    assert events[0].type is StrokeEventType.START
    expected = cal.absolute_position(q)
    assert abs(events[0].x - expected[0]) < 1e-6
    assert abs(events[0].y - expected[1]) < 1e-6
    assert math.hypot(events[0].x, events[0].y) > 1.0  # not just reset to origin


def test_motion_below_deadzone_is_ignored():
    cal = _identity_calibration()
    mapper = StrokeMapper(cal)
    q = np.array([1.0, 0.0, 0.0, 0.0])
    mapper.feed(q, pen=True)
    tiny_step = _quat_from_axis_angle([1, 0, 0], 0.0005)  # well under 0.005 deadzone
    q2 = quat_multiply(tiny_step, q)
    events = mapper.feed(q2, pen=True)
    assert events == []


def test_motion_above_deadzone_produces_point_at_absolute_position():
    cal = _identity_calibration()
    mapper = StrokeMapper(cal)
    q = np.array([1.0, 0.0, 0.0, 0.0])
    mapper.feed(q, pen=True)
    step = _quat_from_axis_angle([0, 1, 0], 0.05)
    q2 = quat_multiply(step, q)
    events = mapper.feed(q2, pen=True)
    assert len(events) == 1
    assert events[0].type is StrokeEventType.POINT
    expected = cal.absolute_position(q2)
    assert abs(events[0].x - expected[0]) < 1e-6
    assert abs(events[0].y - expected[1]) < 1e-6


def test_pen_up_then_new_pen_down_starts_at_wherever_pen_now_points():
    cal = _identity_calibration()
    mapper = StrokeMapper(cal)
    q = np.array([1.0, 0.0, 0.0, 0.0])

    start1 = mapper.feed(q, pen=True)[0]
    end1 = mapper.feed(q, pen=False)
    assert end1[0].type is StrokeEventType.END

    # Move to a totally different spot on the "paper" while pen is up.
    step = _quat_from_axis_angle([1, 0, 0], 0.2)
    q2 = quat_multiply(step, q)
    assert mapper.feed(q2, pen=False) == []  # pen up: no stray events while moving

    start2 = mapper.feed(q2, pen=True)
    assert start2[0].type is StrokeEventType.START
    expected2 = cal.absolute_position(q2)
    assert abs(start2[0].x - expected2[0]) < 1e-6
    assert abs(start2[0].y - expected2[1]) < 1e-6
    # The second stroke starts at the new absolute position, not back at stroke 1's start.
    assert math.hypot(start2[0].x - start1.x, start2[0].y - start1.y) > 1.0


def test_tilt_past_touch_threshold_triggers_pen_down_without_manual_bit():
    cal = _calibration_with_touch()
    mapper = StrokeMapper(cal)
    # Manual pen bit stays False throughout -- only the tilt should matter.
    q_rest = np.array([1.0, 0.0, 0.0, 0.0])
    assert mapper.feed(q_rest, pen=False) == []

    q_touching = _quat_from_axis_angle([1, 0, 0], 0.2)  # past the 0.1 threshold
    events = mapper.feed(q_touching, pen=False)
    assert len(events) == 1
    assert events[0].type is StrokeEventType.START


def test_manual_pen_bit_alone_still_works_when_touch_calibrated():
    cal = _calibration_with_touch()
    mapper = StrokeMapper(cal)
    # Wrist stays well below the touch threshold; manual bit does the triggering.
    q_rest = np.array([1.0, 0.0, 0.0, 0.0])
    events = mapper.feed(q_rest, pen=True)
    assert len(events) == 1
    assert events[0].type is StrokeEventType.START


def test_neither_signal_means_no_stroke():
    cal = _calibration_with_touch()
    mapper = StrokeMapper(cal)
    q_rest = np.array([1.0, 0.0, 0.0, 0.0])
    assert mapper.feed(q_rest, pen=False) == []
    q_slight_tilt = _quat_from_axis_angle([1, 0, 0], 0.02)  # under the 0.1 threshold
    assert mapper.feed(q_slight_tilt, pen=False) == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"OK  {name}")
    print("all stroke_mapper tests passed")
