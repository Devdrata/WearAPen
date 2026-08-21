"""Wrist-Motion Freehand Stylus -- companion computer app.

Owns all processing: receives the watch's raw quaternion + pen-state stream,
applies the stored calibration to turn orientation deltas into stroke
displacement, and renders strokes live. Calibration is explicitly
user-triggered (the "Recalibrate" button) and fully replaces whatever
calibration was loaded or previously computed -- see wearapen/calibration/.

Run: python main.py
"""
from __future__ import annotations

import queue
import socket
import time
import tkinter as tk
from tkinter import messagebox, ttk

from wearapen.calibration import (
    CalibrationSession,
    load_calibration,
    save_calibration,
)
from wearapen.calibration.calibrator import (
    Calibration,
    CalibrationError,
    DEFAULT_TARGET_AMPLITUDE,
    POINT_STAGES,
    REST_STAGE,
    TOUCH_STAGE,
    target_points,
)
from wearapen.network import StreamServer
from wearapen.rendering.canvas_view import CanvasView
from wearapen.rendering.stroke_mapper import StrokeMapper

HOST = "0.0.0.0"
PORT = 8765
POLL_MS = 10
REST_DURATION_S = 2.0
POINT_DWELL_S = 1.5

POINT_LABELS = {
    "top_left": "top-left corner",
    "top_right": "top-right corner",
    "bottom_left": "bottom-left corner",
    "bottom_right": "bottom-right corner",
    "center": "center",
}


def get_local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # no packet actually sent, just picks the outbound interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class CalibrationWizard(tk.Toplevel):
    """Walks the user through rest/pen-up, touch/pen-down, then 5-point
    calibration (the four corners of their comfortable "paper" plus the
    center), all driven from here while the watch just streams raw data as
    always. Every stage is a short dwell: click Start, hold the pose, it
    auto-advances. On success, replaces (does not merge with) the app's
    active calibration.
    """

    STAGES = [REST_STAGE, TOUCH_STAGE, *POINT_STAGES]

    def __init__(self, app: "App"):
        super().__init__(app.root)
        self.app = app
        self.title("Recalibrate")
        self.geometry("480x260")
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.session = CalibrationSession()
        self._stage_index = -1
        self._recording = False

        self.instruction_var = tk.StringVar()
        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.instruction_var, wraplength=440, font=("", 11)).pack(pady=(20, 8), padx=20)
        ttk.Label(self, textvariable=self.status_var, foreground="#555").pack(pady=4)

        btns = ttk.Frame(self)
        btns.pack(pady=16)
        self.start_btn = ttk.Button(btns, text="Start", command=self._on_start)
        self.start_btn.grid(row=0, column=0, padx=6)
        ttk.Button(btns, text="Cancel", command=self._cancel).grid(row=0, column=1, padx=6)

        app.active_wizard = self
        self._advance()

    def _advance(self) -> None:
        self.app.canvas_view.clear_targets()
        self._stage_index += 1
        if self._stage_index >= len(self.STAGES):
            self._finish()
            return
        stage = self.STAGES[self._stage_index]
        if stage == REST_STAGE:
            self.instruction_var.set(
                "Lift your wrist -- hold it exactly how you naturally rest it\n"
                "when you're NOT writing (pen up). Click Start, hold for 2 seconds."
            )
        elif stage == TOUCH_STAGE:
            self.instruction_var.set(
                "Now touch your pen (wrist) against the wall/surface, in the pose\n"
                "you'd naturally use while actually writing on it. Click Start, hold for 2 seconds."
            )
        else:
            label = POINT_LABELS[stage]
            self.instruction_var.set(
                f"Point your wrist at the {label} of your comfortable writing area\n"
                f"(imagine a sheet of paper). Click Start and hold steady."
            )
            target = target_points(DEFAULT_TARGET_AMPLITUDE)[stage]
            self.app.canvas_view.show_target(target[0], target[1], label=label)
        self.status_var.set("")
        self.start_btn.config(state="normal")

    def _on_start(self) -> None:
        stage = self.STAGES[self._stage_index]
        self.session.begin_stage(stage)
        self._recording = True
        self.start_btn.config(state="disabled")
        self.status_var.set("Recording... hold steady")
        duration = POINT_DWELL_S if stage in POINT_STAGES else REST_DURATION_S
        self.after(int(duration * 1000), self._auto_stop)

    def _auto_stop(self) -> None:
        if not self._recording:
            return
        self._recording = False
        self.session.end_stage()
        self._advance()

    def feed(self, quat) -> None:
        if self._recording:
            self.session.feed(quat)
            counts = self.session.sample_counts()
            stage = self.STAGES[self._stage_index]
            self.status_var.set(f"Recording... {counts.get(stage, 0)} samples")

    def _finish(self) -> None:
        self.app.canvas_view.clear_targets()
        try:
            calibration = self.session.compute()
        except CalibrationError as exc:
            messagebox.showerror("Calibration failed", str(exc), parent=self)
            self._stage_index = -1
            self._advance()
            return
        save_calibration(calibration)
        self.app.set_calibration(calibration)
        messagebox.showinfo(
            "Calibration complete",
            f"New calibration saved and active.\nFit error: {calibration.fit_residual_px:.1f}px "
            "(lower is better -- recalibrate if this feels off).",
            parent=self,
        )
        self._close()

    def _cancel(self) -> None:
        self._close()

    def _close(self) -> None:
        self.app.canvas_view.clear_targets()
        self.app.active_wizard = None
        self.destroy()


class App:
    def __init__(self, port: int = PORT):
        self.port = port
        self.root = tk.Tk()
        self.root.title("Wrist-Motion Freehand Stylus")

        self.calibration = load_calibration() or Calibration.identity()
        self.stroke_mapper = StrokeMapper(self.calibration)
        self.active_wizard: CalibrationWizard | None = None

        self.server = StreamServer(host=HOST, port=port)

        self._recent_sample_times: list[float] = []

        self._build_ui()
        self.server.start()
        self.root.after(POLL_MS, self._poll)

    def _build_ui(self) -> None:
        top = ttk.Frame(self.root)
        top.pack(fill="x", padx=10, pady=8)

        ip = get_local_ip()
        ttk.Label(top, text=f"Pair the watch to: ws://{ip}:{self.port}", font=("", 10, "bold")).pack(side="left")

        self.status_var = tk.StringVar(value="waiting for connection...")
        ttk.Label(top, textvariable=self.status_var, foreground="#555").pack(side="right")

        self.canvas_view = CanvasView(self.root, width=900, height=600)
        self.canvas_view.pack(padx=10, pady=(0, 10))

        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(bottom, text="Recalibrate", command=self._open_wizard).pack(side="left")
        ttk.Button(bottom, text="Clear Canvas", command=self.canvas_view.clear).pack(side="left", padx=8)
        self.rate_var = tk.StringVar(value="0 Hz")
        ttk.Label(bottom, textvariable=self.rate_var, foreground="#555").pack(side="right")

    def set_calibration(self, calibration: Calibration) -> None:
        self.calibration = calibration
        self.stroke_mapper.set_calibration(calibration)

    def _open_wizard(self) -> None:
        CalibrationWizard(self)

    def _poll(self) -> None:
        while True:
            try:
                status = self.server.status_queue.get_nowait()
            except queue.Empty:
                break
            self.status_var.set(status)

        drained = 0
        while True:
            try:
                sample = self.server.sample_queue.get_nowait()
            except queue.Empty:
                break
            drained += 1
            self._recent_sample_times.append(time.monotonic())

            if self.active_wizard is not None:
                self.active_wizard.feed(sample.quat)
            else:
                for event in self.stroke_mapper.feed(sample.quat, sample.pen):
                    self.canvas_view.handle_event(event)

        cutoff = time.monotonic() - 1.0
        self._recent_sample_times = [t for t in self._recent_sample_times if t > cutoff]
        self.rate_var.set(f"{len(self._recent_sample_times)} Hz")

        self.root.after(POLL_MS, self._poll)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
