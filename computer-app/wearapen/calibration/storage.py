"""Persistence for the last-run calibration, so users don't have to
recalibrate every session -- but recalibrating always fully overwrites this."""
from __future__ import annotations

import json
from pathlib import Path

from .calibrator import Calibration


def default_calibration_path() -> Path:
    return Path.home() / ".wearapen" / "calibration.json"


def save_calibration(calibration: Calibration, path: Path | None = None) -> Path:
    path = path or default_calibration_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(calibration.to_dict(), indent=2))
    return path


def load_calibration(path: Path | None = None) -> Calibration | None:
    path = path or default_calibration_path()
    if not path.exists():
        return None
    try:
        return Calibration.from_dict(json.loads(path.read_text()))
    except (json.JSONDecodeError, KeyError, ValueError):
        return None
