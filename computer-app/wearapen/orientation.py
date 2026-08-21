"""Quaternion math shared by calibration fitting and live stroke mapping.

Quaternions are represented as numpy arrays ``[w, x, y, z]``. The watch sends
the raw TYPE_ROTATION_VECTOR components (x, y, z[, w]); everything downstream
here works in the [w, x, y, z] convention.

No calibration or fusion logic lives here -- just the reusable math for
turning two orientations into a small rotation ("how did the wrist move
between these two samples"), which both the calibration fitter and the
live StrokeMapper need in identical form.
"""
from __future__ import annotations

import numpy as np

_EPS = 1e-9


def quat_from_watch_values(x: float, y: float, z: float, w: float | None = None) -> np.ndarray:
    """Build a normalized [w,x,y,z] quaternion from a rotation-vector sample.

    Android's TYPE_ROTATION_VECTOR gives x,y,z = axis*sin(theta/2) and
    optionally a scalar w = cos(theta/2). If the watch didn't include w
    (older devices only send 3 elements), reconstruct it -- this is just
    decoding the sensor's own convention, not fusion or calibration math.
    """
    if w is None:
        s = x * x + y * y + z * z
        w = np.sqrt(max(0.0, 1.0 - s))
    q = np.array([w, x, y, z], dtype=np.float64)
    return quat_normalize(q)


def quat_normalize(q: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(q)
    if n < _EPS:
        return np.array([1.0, 0.0, 0.0, 0.0])
    return q / n


def quat_conjugate(q: np.ndarray) -> np.ndarray:
    w, x, y, z = q
    return np.array([w, -x, -y, -z])


def quat_multiply(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Hamilton product a * b, both [w,x,y,z]."""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ])


def quat_log_delta(q_prev: np.ndarray, q_cur: np.ndarray) -> np.ndarray:
    """Rotation from q_prev to q_cur as an axis-angle vector (3,), i.e. the
    exponential-map / "log" coordinates of q_cur * conj(q_prev).

    Magnitude is the rotation angle in radians; direction is the rotation
    axis. This is the same style of quantity a gyroscopic air-mouse
    integrates -- a small relative rotation, not an absolute position.
    """
    q_rel = quat_multiply(q_cur, quat_conjugate(q_prev))
    q_rel = quat_normalize(q_rel)
    w = float(np.clip(q_rel[0], -1.0, 1.0))
    if w < 0:
        # take the shorter rotation path
        q_rel = -q_rel
        w = -w
    xyz = q_rel[1:]
    s = np.sqrt(max(0.0, 1.0 - w * w))
    angle = 2.0 * np.arccos(w)
    if s < _EPS:
        return np.zeros(3)
    axis = xyz / s
    return axis * angle
