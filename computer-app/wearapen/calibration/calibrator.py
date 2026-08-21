"""Calibration: turns recorded wrist-orientation samples into a reusable
transform that maps *absolute* wrist orientation to an *absolute* canvas
position -- like a real pen mapping to a fixed spot on a sheet of paper,
not a relative air-mouse. TYPE_ROTATION_VECTOR is already drift-corrected
(accel+gyro+magnetometer fused), so anchoring to one fixed reference
orientation is safe here in a way double-integrated accelerometer position
never would be.

Three stages, all driven by the computer app while the watch just streams
raw TYPE_ROTATION_VECTOR samples as always (see README for the user-facing
flow):

1. Rest / pen-up: the user holds their natural "not writing" wrist pose
   (however they actually rest it) for ~2s. This becomes the coordinate
   origin (everything else is measured as a rotation *from* this pose) and
   seeds the deadzone -- the noise floor that keeps resting tremor from
   registering as drawing.
2. Touch / pen-down: the user touches their pen (wrist) against the writing
   surface, in the pose they'd naturally hold while actually drawing on it,
   for ~2s. Together with the rest pose this defines a "pen-up -> pen-down"
   axis in rotation space; a live sample's projection onto that axis past
   the midpoint means "currently touching" (see `Calibration.is_touching`).
   This is *in addition to* the watch's manual double-tap/button toggle --
   either one can trigger pen-down (see StrokeMapper), so a shaky tilt
   reading doesn't strand you without a way to draw.
3. Point calibration: the user points their wrist at 5 marked spots on the
   real canvas -- the four corners of their comfortable "paper" plus the
   center -- holding each for a dwell window. This gives 5 correspondences
   between raw wrist orientation and known canvas position, fit via
   ordinary least squares into an affine transform (rotation offset + gain
   + translation, all folded into one 2x2 matrix and a 2D translation).
   5 points instead of 2 lines gives an overdetermined, more robust fit and
   a residual error you can sanity-check.

Running calibration again fully replaces the previous result -- there is no
merging/averaging with prior calibrations, by design (see build brief).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np

from ..orientation import quat_log_delta

REST_STAGE = "rest"
TOUCH_STAGE = "touch"
POINT_STAGES = ("top_left", "top_right", "bottom_left", "bottom_right", "center")
ALL_STAGES = (REST_STAGE, TOUCH_STAGE, *POINT_STAGES)

DEFAULT_TARGET_AMPLITUDE = 150.0  # half-width/height of the calibrated "paper", in canvas px
DEFAULT_DEADZONE_SIGMA = 4.0
MIN_TOUCH_SEPARATION_RAD = 1e-3  # touch pose must differ from rest by at least this much


class CalibrationError(Exception):
    """Raised when recorded samples aren't sufficient to fit a calibration."""


def target_points(amplitude: float = DEFAULT_TARGET_AMPLITUDE) -> dict:
    """Canvas-space (x right, y up) targets for the 5 point-calibration stages."""
    return {
        "top_left": np.array([-amplitude, amplitude]),
        "top_right": np.array([amplitude, amplitude]),
        "bottom_left": np.array([-amplitude, -amplitude]),
        "bottom_right": np.array([amplitude, -amplitude]),
        "center": np.array([0.0, 0.0]),
    }


@dataclass
class Calibration:
    projection: np.ndarray       # (3,2): rotation-vector-from-rest -> 2D "writing plane"
    matrix: np.ndarray           # (2,2): writing-plane point -> canvas linear part
    translation: np.ndarray      # (2,): canvas offset
    deadzone_rad: float          # per-sample rotation magnitude below which motion is ignored
    baseline_quat: np.ndarray    # (4,) [w,x,y,z] -- the calibrated "pen up / rest" orientation, used as the absolute origin
    touch_axis: np.ndarray       # (3,) unit vector, rest->touch direction in rotation-vector space
    touch_threshold: float       # projection onto touch_axis past which a sample counts as "touching"; <=0 disables auto-detect
    target_amplitude: float
    fit_residual_px: float       # RMS distance (px) between the fit and the 5 calibration points
    created_at: str

    def absolute_position(self, quat: np.ndarray) -> np.ndarray:
        """The only place calibration actually gets applied to a live sample."""
        rot_vec = quat_log_delta(self.baseline_quat, quat)
        raw2d = self.projection.T @ rot_vec
        return self.matrix @ raw2d + self.translation

    def is_touching(self, quat: np.ndarray) -> bool:
        """Level-based "is the wrist currently in a pen-down/touching tilt"
        signal, independent of absolute_position. Disabled (always False)
        until a touch stage has actually been calibrated."""
        if self.touch_threshold <= 0.0:
            return False
        rot_vec = quat_log_delta(self.baseline_quat, quat)
        projection = float(np.dot(rot_vec, self.touch_axis))
        return projection >= self.touch_threshold

    def to_dict(self) -> dict:
        return {
            "version": 3,
            "created_at": self.created_at,
            "projection": self.projection.tolist(),
            "matrix": self.matrix.tolist(),
            "translation": self.translation.tolist(),
            "deadzone_rad": self.deadzone_rad,
            "baseline_quat": self.baseline_quat.tolist(),
            "touch_axis": self.touch_axis.tolist(),
            "touch_threshold": self.touch_threshold,
            "target_amplitude": self.target_amplitude,
            "fit_residual_px": self.fit_residual_px,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Calibration":
        return cls(
            projection=np.array(d["projection"], dtype=np.float64),
            matrix=np.array(d["matrix"], dtype=np.float64),
            translation=np.array(d.get("translation", [0.0, 0.0]), dtype=np.float64),
            deadzone_rad=float(d["deadzone_rad"]),
            baseline_quat=np.array(d["baseline_quat"], dtype=np.float64),
            # Older (pre-touch-stage) calibration.json files won't have these --
            # default to auto-detect disabled rather than failing to load.
            touch_axis=np.array(d.get("touch_axis", [0.0, 0.0, 0.0]), dtype=np.float64),
            touch_threshold=float(d.get("touch_threshold", 0.0)),
            target_amplitude=float(d.get("target_amplitude", DEFAULT_TARGET_AMPLITUDE)),
            fit_residual_px=float(d.get("fit_residual_px", 0.0)),
            created_at=d.get("created_at", ""),
        )

    @classmethod
    def identity(cls, target_amplitude: float = DEFAULT_TARGET_AMPLITUDE) -> "Calibration":
        """Usable-but-uncalibrated fallback so the app draws *something*
        before the user has ever run calibration."""
        projection = np.array([[1.0, 0.0], [0.0, 1.0], [0.0, 0.0]])
        assumed_comfortable_half_range_rad = 0.4
        matrix = np.eye(2) * (target_amplitude / assumed_comfortable_half_range_rad)
        return cls(
            projection=projection,
            matrix=matrix,
            translation=np.zeros(2),
            deadzone_rad=0.01,
            baseline_quat=np.array([1.0, 0.0, 0.0, 0.0]),
            touch_axis=np.zeros(3),
            touch_threshold=0.0,
            target_amplitude=target_amplitude,
            fit_residual_px=0.0,
            created_at="",
        )


class CalibrationSession:
    """Records samples for one stage at a time; call compute() at the end."""

    def __init__(self):
        self._stage: str | None = None
        self._prev_quat: np.ndarray | None = None
        self._rest_quats: list[np.ndarray] = []
        self._rest_deltas: list[np.ndarray] = []
        self._touch_quats: list[np.ndarray] = []
        self._point_quats: dict[str, list[np.ndarray]] = {s: [] for s in POINT_STAGES}

    @property
    def active_stage(self) -> str | None:
        return self._stage

    def begin_stage(self, stage: str) -> None:
        if stage not in ALL_STAGES:
            raise ValueError(f"unknown calibration stage: {stage}")
        self._stage = stage
        self._prev_quat = None
        if stage == REST_STAGE:
            self._rest_quats.clear()
            self._rest_deltas.clear()
        elif stage == TOUCH_STAGE:
            self._touch_quats.clear()
        else:
            self._point_quats[stage].clear()

    def feed(self, quat: np.ndarray) -> None:
        """Feed one live orientation sample while a stage is active. No-op
        if no stage is active."""
        if self._stage is None:
            return
        if self._stage == REST_STAGE:
            self._rest_quats.append(quat)
            if self._prev_quat is not None:
                self._rest_deltas.append(quat_log_delta(self._prev_quat, quat))
        elif self._stage == TOUCH_STAGE:
            self._touch_quats.append(quat)
        else:
            self._point_quats[self._stage].append(quat)
        self._prev_quat = quat

    def end_stage(self) -> None:
        self._stage = None
        self._prev_quat = None

    def sample_counts(self) -> dict:
        counts = {REST_STAGE: len(self._rest_quats), TOUCH_STAGE: len(self._touch_quats)}
        counts.update({s: len(self._point_quats[s]) for s in POINT_STAGES})
        return counts

    def compute(
        self,
        target_amplitude: float = DEFAULT_TARGET_AMPLITUDE,
        deadzone_sigma: float = DEFAULT_DEADZONE_SIGMA,
    ) -> Calibration:
        if len(self._rest_quats) < 5:
            raise CalibrationError(
                "Not enough rest/pen-up samples -- hold your natural pen-up pose still a little longer."
            )
        if len(self._touch_quats) < 5:
            raise CalibrationError(
                "Not enough touch/pen-down samples -- hold the touching pose still a little longer."
            )
        for s in POINT_STAGES:
            if len(self._point_quats[s]) < 5:
                raise CalibrationError(
                    f"Not enough samples recorded while pointing at '{s}' -- hold steadier or longer."
                )

        baseline = _average_quat(self._rest_quats)
        deadzone_rad = _fit_deadzone(self._rest_deltas, deadzone_sigma)

        touch_quat = _average_quat(self._touch_quats)
        touch_rot_vec = quat_log_delta(baseline, touch_quat)
        touch_magnitude = float(np.linalg.norm(touch_rot_vec))
        if touch_magnitude < MIN_TOUCH_SEPARATION_RAD:
            raise CalibrationError(
                "The touch pose looks too similar to the rest pose -- tilt further when 'touching' the surface."
            )
        touch_axis = touch_rot_vec / touch_magnitude
        touch_threshold = touch_magnitude / 2.0

        target_avg_quats = {s: _average_quat(self._point_quats[s]) for s in POINT_STAGES}
        rotation_vectors = {s: quat_log_delta(baseline, q) for s, q in target_avg_quats.items()}

        all_vecs = np.array([rotation_vectors[s] for s in POINT_STAGES])
        projection = _fit_writing_plane(all_vecs)

        raw2d = {s: projection.T @ rotation_vectors[s] for s in POINT_STAGES}
        targets = target_points(target_amplitude)

        matrix, translation, residual_px = _fit_affine(raw2d, targets)

        return Calibration(
            projection=projection,
            matrix=matrix,
            translation=translation,
            deadzone_rad=deadzone_rad,
            baseline_quat=baseline,
            touch_axis=touch_axis,
            touch_threshold=touch_threshold,
            target_amplitude=target_amplitude,
            fit_residual_px=residual_px,
            created_at=datetime.now(timezone.utc).isoformat(),
        )


def _average_quat(quats: list[np.ndarray]) -> np.ndarray:
    """Arithmetic mean + renormalize, valid for the small spread expected
    while holding one pose (not a general-purpose quaternion averaging method)."""
    arr = np.array(quats)
    ref = arr[0]
    signs = np.sign(arr @ ref)
    signs[signs == 0] = 1.0
    arr = arr * signs[:, None]
    mean = arr.mean(axis=0)
    norm = np.linalg.norm(mean)
    if norm < 1e-9:
        return np.array([1.0, 0.0, 0.0, 0.0])
    return mean / norm


def _fit_deadzone(rest_deltas: list[np.ndarray], sigma: float) -> float:
    if not rest_deltas:
        return 1e-4
    mags = np.array([np.linalg.norm(d) for d in rest_deltas])
    deadzone = float(mags.mean() + sigma * mags.std())
    return max(deadzone, 1e-4)


def _fit_writing_plane(rotation_vectors: np.ndarray) -> np.ndarray:
    """Top-2 principal axes of the 5 calibration-point rotation vectors: the
    3D rotation-space plane that captures however the user actually points,
    regardless of how the watch happens to sit on their wrist."""
    centered = rotation_vectors - rotation_vectors.mean(axis=0)
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    return vt[:2].T  # (3,2)


def _fit_affine(raw2d: dict, targets: dict) -> tuple[np.ndarray, np.ndarray, float]:
    """Ordinary least squares affine fit: canvas ~= matrix @ raw + translation,
    over the 5 (raw, target) correspondence pairs. Overdetermined (5 points,
    6 unknowns -> 10 equations) so it's a genuine least-squares fit, not an
    exact interpolation -- that's the point of using 5 points instead of 2 lines.
    """
    names = list(raw2d.keys())
    x = np.array([raw2d[n] for n in names])       # (N,2)
    y = np.array([targets[n] for n in names])      # (N,2)
    design = np.column_stack([x, np.ones(len(names))])  # (N,3): [rx, ry, 1]

    # A rank check alone won't catch "5 points all at basically the same
    # spot" -- tiny sensor noise keeps the matrix technically full rank.
    # Require the raw points to actually spread out by a physically
    # meaningful amount (well above sensor noise, well below a real point gesture).
    spread = x.max(axis=0) - x.min(axis=0)
    if np.max(spread) < 1e-3 or np.linalg.matrix_rank(design) < 3:
        raise CalibrationError(
            "The 5 calibration points look too similar to fit a mapping -- "
            "point more distinctly at each corner and the center."
        )

    sol_x, *_ = np.linalg.lstsq(design, y[:, 0], rcond=None)  # [a, b, tx]
    sol_y, *_ = np.linalg.lstsq(design, y[:, 1], rcond=None)  # [c, d, ty]
    matrix = np.array([[sol_x[0], sol_x[1]], [sol_y[0], sol_y[1]]])
    translation = np.array([sol_x[2], sol_y[2]])

    predicted = x @ matrix.T + translation
    residual_px = float(np.sqrt(np.mean(np.sum((predicted - y) ** 2, axis=1))))
    return matrix, translation, residual_px
