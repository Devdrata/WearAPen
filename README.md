# WearAPen -- Wrist-Motion Freehand Stylus

Turns wrist motion (captured by a Wear OS watch) into freehand drawing on a
computer. The watch is a dumb sensor: it reads the fused rotation-vector
sensor and streams it over WiFi. All the real work -- calibration, turning
orientation changes into stroke displacement, rendering -- happens on the
computer.

## Why orientation, not position

Double-integrating the accelerometer to get an absolute pen-tip XY position
drifts unusably within a couple of seconds -- that's standard IMU
dead-reckoning behavior, not something specific to this watch. Instead this
project reads `TYPE_ROTATION_VECTOR` (accel+gyro+magnetometer fused into a
drift-corrected quaternion), which *is* stable enough to anchor to directly.

The mapping is **absolute**, not relative: your calibrated wrist orientation
maps straight to a fixed spot on a calibrated "sheet of paper" -- point your
wrist the same way twice and you land on the same spot on the canvas both
times, the way a real pen maps to a fixed spot on real paper. That's
different from a relative/air-mouse model (where only *changes* in
orientation matter and there's no fixed origin) -- the earlier version of
this project worked that way, but it meant lifting the pen and moving your
wrist didn't correspond to anything on screen. See
[`wearapen/orientation.py`](computer-app/wearapen/orientation.py) for the
quaternion math, `Calibration.absolute_position()` in
[`wearapen/calibration/calibrator.py`](computer-app/wearapen/calibration/calibrator.py)
for where orientation becomes a canvas position, and
[`wearapen/rendering/stroke_mapper.py`](computer-app/wearapen/rendering/stroke_mapper.py)
for how that turns into strokes.

## Layout

```
watch-app/       Wear OS app (Kotlin/Compose) -- capture + stream only, no processing
computer-app/    Companion app (Python/Tkinter) -- all processing + rendering
  wearapen/
    orientation.py        quaternion math shared by calibration and live mapping
    network/               raw stream ingestion (WebSocket server -> Sample queue)
    calibration/            calibration fitting (rest + touch + 5-point stages) + persistence
    rendering/              live orientation-to-stroke conversion + Tkinter canvas
  main.py                  wires the above together, calibration wizard UI
  tests/                    unit + integration tests (no watch hardware needed, see below)
```

Those three computer-app packages (`network`, `calibration`, `rendering`) are
intentionally separate: the calibration math and the renderer can each be
iterated on without touching stream ingestion or the watch app at all.

## Running the computer app

```bash
cd computer-app
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # .venv/bin/pip on macOS/Linux
.venv/Scripts/python main.py                    # .venv/bin/python on macOS/Linux
```

The window shows `Pair the watch to: ws://<your-computer-ip>:8765` -- that's
what you type into the watch app's host/port fields.

Run the test suite (no watch or Android tooling needed -- a simulated watch
client drives the real network/calibration/rendering code):

```bash
cd computer-app
for f in tests/test_*.py; do .venv/Scripts/python "$f"; done
```

`tests/simulate_watch.py` is also runnable standalone against a running
`main.py` instance if you want to see strokes appear without a physical
watch: `python tests/simulate_watch.py --gesture circle`. It also has
`--gesture touch`, `--gesture point:top_left` (etc.), and
`--gesture calibration` (streams a full rest + touch + 5-point sequence) for
exercising the calibration wizard without a watch.

## Pairing watch <-> computer

1. Make sure the watch and computer are on the same WiFi network (the LTE
   Galaxy Watch 4 still has WiFi -- LTE isn't used here).
2. Start the computer app; note the `ws://ip:port` it prints.
3. Open the watch app, tap the host field (opens the Wear OS keyboard/voice/
   handwriting input picker), enter the IP, tap the port field, enter the
   port (defaults to `8765`). These are saved locally so you only do this
   once per network.
4. Tap **Start**. The watch shows `CONNECTED` and a live samples/sec count
   once the socket is open.

Transport is a plain WebSocket over WiFi, not the Wear Data Layer API and
not BLE GATT notify -- see the comment at the top of
[`wearapen/network/server.py`](computer-app/wearapen/network/server.py) for
why (latency budget at 50-100Hz vs. Data Layer batching and BLE's
connection-interval/MTU limits).

## Pen-down / pen-up trigger

Two independent signals can trigger pen-down, OR'd together -- either one
alone is enough:

1. **Tilt/touch detection (automatic)**: once you've calibrated a touch
   pose (see Calibration below), the app continuously checks whether your
   current wrist tilt is past the midpoint toward that pose -- like sensing
   contact with a surface, the way a real pen's ink only flows while it's
   actually touching paper. No watch-side gesture needed; just tilt your
   wrist into the "touching" pose.
2. **Double-tap the watch screen** (or the customizable side button,
   `KEYCODE_STEM_1`) to manually toggle pen state. This is a fallback --
   if the tilt detection is ever unreliable (touch pose too close to rest,
   compass drift, etc.), you can always force pen down/up by hand instead.

Both signals stream/compute independently and get OR'd in
[`StrokeMapper.feed()`](computer-app/wearapen/rendering/stroke_mapper.py) --
the watch still just streams the raw double-tap bit as part of every
sample; the tilt side is entirely computed on the computer from calibration.

## Calibration

Calibration is **not** a one-time setup wizard -- click **Recalibrate** in
the computer app any time (fit changed, watch moved on your wrist, writing
posture changed, whatever). Running it always fully replaces the previous
calibration; it never merges/averages with an old one.

Three stages, all driven from the computer app while the watch just streams
raw data like normal, and all dwell-based: click Start, hold the pose, it
auto-advances after a couple of seconds.

1. **Rest / pen-up**: lift your wrist and hold it exactly how you naturally
   rest it when you're *not* writing. This becomes the coordinate origin
   (everything else is measured as a rotation from this pose) and seeds the
   deadzone, so resting tremor doesn't register as drawing.
2. **Touch / pen-down**: touch your pen (wrist) against the writing surface,
   in the pose you'd naturally hold while actually drawing on it. Together
   with the rest pose, this defines a pen-up -> pen-down axis; a live
   sample's projection past the midpoint of that axis means "currently
   touching" (`Calibration.is_touching`) -- see Pen-down / pen-up trigger
   above for how that combines with the manual double-tap.
3. **Point calibration**: point your wrist at 5 marked spots on the real
   canvas, one at a time -- the four corners of your comfortable "paper"
   plus the center -- holding each for about 1.5s. That's 5 known
   correspondences between wrist orientation and canvas position, which the
   app fits via ordinary least squares into:
   - a 3D->2D projection picking out whatever plane of wrist rotation you
     actually point in (so it doesn't matter exactly how the watch sits on
     your wrist),
   - an affine transform (rotation + gain + offset, folded into one 2x2
     matrix and a translation) mapping that plane onto the canvas.

   5 points is deliberately more data than the minimum (an affine fit only
   needs 3) -- the extra points make it a genuine overdetermined
   least-squares fit rather than an exact-but-fragile interpolation, and let
   the app report a **fit residual** (shown after calibration completes) as
   a rough "how good was this calibration" signal: low is a tight fit,
   high means recalibrate.

The result is saved to `~/.wearapen/calibration.json` and loaded
automatically next launch. The math lives in
[`wearapen/calibration/calibrator.py`](computer-app/wearapen/calibration/calibrator.py)
and is covered by a unit test that synthesizes a known affine mapping and
checks the fit recovers it
([`tests/test_calibration.py`](computer-app/tests/test_calibration.py)).

This is entirely a computer-app change -- the watch still just streams raw
orientation + pen state exactly as before, so there's no need to touch or
redeploy the watch app when the calibration model changes.

## Building/running the watch app

The watch app is a standard Gradle/Android Studio project
(`watch-app/`, package `com.wearapen.watch`, minSdk 30 for Wear OS 3+).
Open `watch-app/` in Android Studio and let it sync -- Android Studio will
generate the Gradle wrapper jar (not checked in here, since it's a binary)
the first time it opens the project. From there: Run on a paired Galaxy
Watch 4 Classic (Developer Options -> ADB debugging over WiFi, or a USB/dock
connection) the normal way you'd deploy any Wear OS app.

**Not compiled here** -- this environment has no Android SDK, so the Kotlin
was written and carefully reviewed by hand but not built by a real Gradle/
Kotlin compiler. Expect to fix minor issues (dependency version bumps,
the odd typo) on first sync; the architecture and logic (sensor -> JSON ->
WebSocket, double-tap/button pen toggle) are the parts that matter and were
the focus of the review.

## Known limitations

- **This is wrist-orientation pointing, not a pixel-perfect literal
  reproduction of pen-on-paper handwriting.** The "paper" is only as big as
  the comfortable range of motion you calibrated with the 5 points -- writing
  bigger than that clips at the edges of your calibrated area, and the whole
  mapping degrades gracefully but noticeably the further you stray from it
  (the fit is only guaranteed accurate near the calibrated points; far
  outside them you're extrapolating).
- Only small-to-moderate wrist rotations from the rest pose are well-behaved
  -- the quaternion delta math (`quat_log_delta`) uses an axis-angle
  approximation that degrades for very large rotations (fine for a
  comfortable wrist range; don't expect it to behave sensibly if you spin
  your wrist most of the way around).
- The rest/pen-up pose has to stay reasonably consistent between calibration
  and actual use -- since it's the coordinate origin, if your resting wrist
  angle drifts a lot between calibrating and writing, everything shifts with
  it. Recalibrate if that happens (it's cheap, no averaging with old data).
  The same goes for the touch/pen-down pose: if it drifts closer to your
  rest pose over time (posture fatigue, e.g.), tilt-based pen detection gets
  less reliable -- that's what the manual double-tap/button fallback is for.
- No handwriting/character recognition -- this is motion-to-stroke mapping
  only.
- No virtual HID/tablet driver yet. `StrokeMapper` emits a clean
  start/point/end event stream
  ([`wearapen/rendering/stroke_mapper.py`](computer-app/wearapen/rendering/stroke_mapper.py))
  that's structured to be forwarded to one later, but today it only drives
  the Tkinter canvas.
- Watch app battery: it keeps the screen on for the duration of an active
  streaming session (screen timeout would otherwise interrupt sensor
  delivery mid-stroke) -- expect it to drain faster than idle watch use.
