import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wearapen.calibration import CalibrationSession, load_calibration, save_calibration
from wearapen.calibration.calibrator import Calibration, POINT_STAGES, REST_STAGE, TOUCH_STAGE, target_points
from wearapen.orientation import quat_normalize

BASELINE_QUAT = np.array([1.0, 0.0, 0.0, 0.0])


def _quat_from_rotvec(v: np.ndarray) -> np.ndarray:
    """Inverse of quat_log_delta(identity, .): builds the quaternion whose
    rotation-from-identity is exactly the given axis*angle vector."""
    angle = np.linalg.norm(v)
    if angle < 1e-12:
        return BASELINE_QUAT.copy()
    axis = v / angle
    half = angle / 2.0
    return quat_normalize(np.array([math.cos(half), *(axis * math.sin(half))]))


def test_calibration_recovers_known_affine_mapping():
    rng = np.random.default_rng(0)

    # Arbitrary orthonormal embedding of the "writing plane" into 3D rotation
    # space -- stands in for "however the watch happens to sit on the wrist".
    raw = rng.normal(size=(3, 3))
    q_embed, _ = np.linalg.qr(raw)
    embed = q_embed[:, :2]  # (3,2)

    # A rotation+shear+gain+offset the calibration should discover.
    true_matrix = np.array([[80.0, 20.0], [-15.0, 95.0]])
    true_translation = np.array([5.0, -8.0])
    inv_true_matrix = np.linalg.inv(true_matrix)

    targets = target_points(150.0)

    def quat_for_target(target):
        raw2d_true = inv_true_matrix @ (target - true_translation)
        rotation_vector_true = embed @ raw2d_true
        return rotation_vector_true, _quat_from_rotvec(rotation_vector_true)

    touch_offset = np.array([0.0, 0.0, 0.18])

    session = CalibrationSession()

    session.begin_stage(REST_STAGE)
    for _ in range(60):
        noise = rng.normal(scale=1e-4, size=3)
        session.feed(_quat_from_rotvec(noise))
    session.end_stage()

    session.begin_stage(TOUCH_STAGE)
    for _ in range(30):
        noisy = touch_offset + rng.normal(scale=1e-4, size=3)
        session.feed(_quat_from_rotvec(noisy))
    session.end_stage()

    for name, target in targets.items():
        rotation_vector_true, _ = quat_for_target(target)
        session.begin_stage(name)
        for _ in range(30):
            noisy = rotation_vector_true + rng.normal(scale=1e-4, size=3)
            session.feed(_quat_from_rotvec(noisy))
        session.end_stage()

    calibration = session.compute(target_amplitude=150.0)

    assert calibration.fit_residual_px < 2.0, f"fit residual too high: {calibration.fit_residual_px}"

    for name, target in targets.items():
        _, q_target = quat_for_target(target)
        pos = calibration.absolute_position(q_target)
        assert np.linalg.norm(pos - target) < 3.0, f"{name}: {pos} vs {target}"

    # is_touching should threshold cleanly along the rest->touch axis.
    assert calibration.is_touching(_quat_from_rotvec(np.zeros(3))) is False
    assert calibration.is_touching(_quat_from_rotvec(touch_offset)) is True
    assert calibration.is_touching(_quat_from_rotvec(touch_offset * 0.3)) is False
    assert calibration.is_touching(_quat_from_rotvec(touch_offset * 0.7)) is True


def test_touch_pose_too_close_to_rest_raises():
    rng = np.random.default_rng(2)
    session = CalibrationSession()
    session.begin_stage(REST_STAGE)
    for _ in range(20):
        session.feed(_quat_from_rotvec(rng.normal(scale=1e-4, size=3)))
    session.end_stage()

    # Touch pose barely differs from rest -- no usable pen-down direction.
    session.begin_stage(TOUCH_STAGE)
    for _ in range(20):
        session.feed(_quat_from_rotvec(rng.normal(scale=1e-5, size=3)))
    session.end_stage()

    # Enough (well-separated) point samples so the touch check -- not the
    # point-count or point-degeneracy check -- is what actually fires.
    for i, name in enumerate(POINT_STAGES):
        offset = np.array([0.2 * (i + 1), 0.1 * (i + 1), 0.0])
        session.begin_stage(name)
        for _ in range(20):
            session.feed(_quat_from_rotvec(offset + rng.normal(scale=1e-4, size=3)))
        session.end_stage()

    try:
        session.compute()
    except Exception as e:
        assert "touch" in str(e).lower()
    else:
        raise AssertionError("expected CalibrationError for touch pose too close to rest")


def test_calibration_requires_enough_samples():
    session = CalibrationSession()
    session.begin_stage(REST_STAGE)
    session.feed(BASELINE_QUAT)
    session.end_stage()
    try:
        session.compute()
    except Exception as e:
        assert "rest" in str(e).lower() or "not enough" in str(e).lower()
    else:
        raise AssertionError("expected CalibrationError for insufficient samples")


def test_degenerate_points_raise_calibration_error():
    rng = np.random.default_rng(1)
    session = CalibrationSession()
    session.begin_stage(REST_STAGE)
    for _ in range(20):
        session.feed(_quat_from_rotvec(rng.normal(scale=1e-4, size=3)))
    session.end_stage()

    session.begin_stage(TOUCH_STAGE)
    for _ in range(20):
        session.feed(_quat_from_rotvec(np.array([0.0, 0.0, 0.18]) + rng.normal(scale=1e-4, size=3)))
    session.end_stage()

    # All 5 "point" stages recorded at the exact same orientation -- no
    # information to fit a mapping from.
    for name in POINT_STAGES:
        session.begin_stage(name)
        for _ in range(20):
            session.feed(_quat_from_rotvec(rng.normal(scale=1e-5, size=3)))
        session.end_stage()

    try:
        session.compute()
    except Exception as e:
        assert "similar" in str(e).lower() or "distinct" in str(e).lower()
    else:
        raise AssertionError("expected CalibrationError for degenerate (identical) points")


def test_storage_round_trip():
    cal = Calibration.identity(target_amplitude=123.0)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "calibration.json"
        save_calibration(cal, path)
        loaded = load_calibration(path)
        assert loaded is not None
        assert np.allclose(loaded.matrix, cal.matrix)
        assert np.allclose(loaded.projection, cal.projection)
        assert np.allclose(loaded.translation, cal.translation)
        assert np.allclose(loaded.touch_axis, cal.touch_axis)
        assert abs(loaded.touch_threshold - cal.touch_threshold) < 1e-9
        assert abs(loaded.fit_residual_px - cal.fit_residual_px) < 1e-9
        assert abs(loaded.target_amplitude - 123.0) < 1e-9


def test_old_calibration_json_without_touch_fields_loads_with_detection_disabled():
    # Simulates a calibration.json saved before the touch stage existed.
    legacy = Calibration.identity(target_amplitude=100.0).to_dict()
    del legacy["touch_axis"]
    del legacy["touch_threshold"]
    loaded = Calibration.from_dict(legacy)
    assert loaded.touch_threshold == 0.0
    assert loaded.is_touching(np.array([1.0, 0.0, 0.0, 0.0])) is False


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"OK  {name}")
    print("all calibration tests passed")
