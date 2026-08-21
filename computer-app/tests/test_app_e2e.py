"""Integration smoke test for the glue code in main.py: does App._poll route
real Sample objects to the right place (live stroke_mapper+canvas when idle,
the open CalibrationWizard when calibrating), and does a full click-through
of the wizard produce and activate a new calibration? No real network or
Tkinter mainloop needed -- samples are pushed straight onto the same
thread-safe queue the WebSocket server would use, and the Tk event loop is
pumped manually instead of via mainloop().

This is the layer where a wiring bug (e.g. a stray attribute name) would
hide, since the math (calibration fit, quaternion delta, deadzone) and the
transport (StreamServer) each already have their own focused tests.
"""
import math
import os
import sys
from unittest.mock import patch

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main as main_module
from main import App, CalibrationWizard
from wearapen.calibration.calibrator import POINT_STAGES, REST_STAGE, TOUCH_STAGE
from wearapen.network.server import Sample
from tests.simulate_watch import (
    _axis_angle_quat,
    _gesture_deltas,
    _hold_point_deltas,
    _hold_touch_deltas,
    _quat_mul,
)


def _push_and_process(app: App, quats, pen: bool):
    import time
    for q in quats:
        app.server.sample_queue.put(Sample(t=time.time() * 1000.0, quat=np.array(q), pen=pen))
    app._poll()  # calling directly (not via root.after) drains synchronously for the test


def _integrate(q0, deltas):
    q = list(q0)
    out = []
    for d in deltas:
        mag = math.sqrt(sum(c * c for c in d))
        step = _axis_angle_quat(d, mag) if mag > 0 else (1.0, 0.0, 0.0, 0.0)
        q = list(_quat_mul(step, tuple(q)))
        out.append(tuple(q))
    return out


def test_live_drawing_path_reaches_canvas():
    app = App(port=8798)
    app.root.withdraw()
    app.root.update()
    app.calibration.deadzone_rad = 0.0  # isolate routing/rendering; deadzone behavior has its own test
    try:
        q0 = (1.0, 0.0, 0.0, 0.0)
        quats = _integrate(q0, list(_gesture_deltas("circle", 120)))
        _push_and_process(app, [q0, *quats], pen=True)
        _push_and_process(app, [quats[-1]], pen=False)

        assert len(app.canvas_view._stroke_ids) > 5, "expected drawn line segments on the canvas"
    finally:
        app.server.stop()
        app.root.destroy()


def test_wizard_full_flow_produces_active_calibration():
    app = App(port=8797)
    app.root.withdraw()
    app.root.update()
    try:
        with patch.object(main_module.messagebox, "showinfo"), patch.object(main_module.messagebox, "showerror"):
            wizard = CalibrationWizard(app)
            wizard.withdraw()
            app.root.update()
            assert app.active_wizard is wizard

            identity_q = (1.0, 0.0, 0.0, 0.0)

            # Rest/pen-up stage: click Start, feed near-still samples, then
            # fire the same auto-stop the 2s dwell timer would trigger.
            assert wizard.STAGES[wizard._stage_index] == REST_STAGE
            wizard.start_btn.invoke()
            rest_quats = _integrate(identity_q, list(_gesture_deltas("rest", 60)))
            _push_and_process(app, rest_quats, pen=False)
            assert wizard.session.sample_counts()[REST_STAGE] >= 5
            wizard._auto_stop()
            app.root.update()

            # Touch/pen-down stage: same dwell pattern, distinct tilt from rest.
            assert wizard.STAGES[wizard._stage_index] == TOUCH_STAGE
            wizard.start_btn.invoke()
            touch_quats = _integrate(identity_q, list(_hold_touch_deltas(60)))
            _push_and_process(app, touch_quats, pen=False)
            assert wizard.session.sample_counts()[TOUCH_STAGE] >= 10
            wizard._auto_stop()
            app.root.update()

            # Each point stage: reset from identity (like simulate_watch's
            # "calibration" gesture) so the 5 points land distinctly apart.
            for stage in POINT_STAGES:
                assert wizard.STAGES[wizard._stage_index] == stage
                wizard.start_btn.invoke()
                pts = _integrate(identity_q, list(_hold_point_deltas(stage, 60)))
                _push_and_process(app, pts, pen=True)
                assert wizard.session.sample_counts()[stage] >= 10
                wizard._auto_stop()
                app.root.update()

            # Wizard should have finished, computed, saved, and activated the calibration.
            assert app.active_wizard is None
            assert app.stroke_mapper.calibration is app.calibration
            assert app.calibration.created_at != ""  # identity() default has empty created_at
            assert app.calibration.fit_residual_px < 5.0
    finally:
        app.server.stop()
        app.root.destroy()


if __name__ == "__main__":
    test_live_drawing_path_reaches_canvas()
    print("OK  test_live_drawing_path_reaches_canvas")
    test_wizard_full_flow_produces_active_calibration()
    print("OK  test_wizard_full_flow_produces_active_calibration")
    print("all app e2e tests passed")
