import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wearapen.orientation import (
    quat_from_watch_values,
    quat_log_delta,
    quat_multiply,
    quat_normalize,
)


def quat_from_axis_angle(axis, angle):
    axis = np.array(axis, dtype=float)
    axis = axis / np.linalg.norm(axis)
    half = angle / 2.0
    return quat_normalize(np.array([math.cos(half), *(axis * math.sin(half))]))


def test_identity_delta_is_zero():
    q = quat_from_axis_angle([0, 0, 1], 0.3)
    delta = quat_log_delta(q, q)
    assert np.allclose(delta, 0, atol=1e-9)


def test_known_rotation_recovered():
    q0 = quat_from_axis_angle([0, 0, 1], 0.0)
    axis = np.array([0.0, 1.0, 0.0])
    angle = 0.2
    q1 = quat_multiply(quat_from_axis_angle(axis, angle), q0)
    delta = quat_log_delta(q0, q1)
    assert abs(np.linalg.norm(delta) - angle) < 1e-6
    assert np.allclose(delta / np.linalg.norm(delta), axis, atol=1e-6)


def test_composition_of_small_steps_matches_single_step():
    # 10 small steps of 0.01 rad about X should sum to ~0.1 rad about X
    axis = np.array([1.0, 0.0, 0.0])
    step = quat_from_axis_angle(axis, 0.01)
    q = quat_from_axis_angle([0, 0, 1], 0.0)
    total = np.zeros(3)
    prev = q
    for _ in range(10):
        nxt = quat_multiply(step, prev)
        total += quat_log_delta(prev, nxt)
        prev = nxt
    assert abs(np.linalg.norm(total) - 0.1) < 1e-4


def test_watch_values_reconstructs_w():
    axis = np.array([0.0, 0.0, 1.0])
    angle = 0.5
    half = angle / 2.0
    x, y, z = axis * math.sin(half)
    q = quat_from_watch_values(x, y, z)  # w omitted, should reconstruct
    assert abs(q[0] - math.cos(half)) < 1e-9


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"OK  {name}")
    print("all orientation tests passed")
