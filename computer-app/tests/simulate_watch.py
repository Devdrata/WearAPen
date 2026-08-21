"""Stand-in for the physical watch: connects to the computer app's WebSocket
server and streams synthetic TYPE_ROTATION_VECTOR samples, so the network,
calibration, and rendering pipeline can be exercised without real hardware.

Usage:
    python tests/simulate_watch.py --uri ws://localhost:8765 --gesture rest
    python tests/simulate_watch.py --gesture point:top_left
    python tests/simulate_watch.py --gesture touch
    python tests/simulate_watch.py --gesture calibration   # rest + touch + all 5 point stages

Run the computer app (or tests/test_server_smoke.py) first so something is
listening on the target URI.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import time

import websockets

# Distinguishable, plausible offsets (axis-angle, radians) for each
# calibration point, relative to identity/rest -- doesn't need to match the
# real app's target_points() geometry exactly, just needs 5 well-separated
# orientations to exercise the pipeline end to end.
POINT_OFFSETS = {
    "top_left": (-0.25, 0.20, 0.0),
    "top_right": (0.25, 0.20, 0.0),
    "bottom_left": (-0.25, -0.20, 0.0),
    "bottom_right": (0.25, -0.20, 0.0),
    "center": (0.0, 0.0, 0.0),
}

# A "touch the wall" tilt, deliberately off the writing plane the point
# offsets above live in (nonzero z), so it doesn't overlap the 5 points.
TOUCH_OFFSET = (0.0, 0.0, 0.18)


def _quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def _axis_angle_quat(axis, angle):
    n = math.sqrt(sum(c * c for c in axis))
    if n < 1e-12:
        return (1.0, 0.0, 0.0, 0.0)
    ax, ay, az = (c / n for c in axis)
    half = angle / 2.0
    s = math.sin(half)
    return (math.cos(half), ax * s, ay * s, az * s)


def _gesture_deltas(name: str, n: int):
    """Yield small per-sample axis-angle rotation deltas (radians)."""
    if name == "line-h":
        for i in range(n):
            yield (0.0, 0.006, 0.002)
    elif name == "line-v":
        for i in range(n):
            yield (0.006, 0.0, -0.001)
    elif name == "circle":
        step = 2 * math.pi / n
        for i in range(n):
            yield (0.006 * math.cos(i * step), 0.006 * math.sin(i * step), 0.0)
    elif name in ("still", "rest"):
        for i in range(n):
            yield (0.0002 * math.sin(i), 0.0001 * math.cos(i * 2), 0.0001)
    else:
        raise ValueError(f"unknown gesture {name}")


def _hold_point_deltas(point_name: str, n: int):
    """Jump straight to a point's target orientation (as a delta from
    wherever the caller resets `q` to), then hold with tiny jitter --
    stands in for "user points at the spot and holds steady"."""
    if point_name not in POINT_OFFSETS:
        raise ValueError(f"unknown calibration point {point_name}")
    yield POINT_OFFSETS[point_name]
    for i in range(1, n):
        yield (0.0003 * math.sin(i), 0.0002 * math.cos(i * 2), 0.0001 * math.sin(i * 3))


def _hold_touch_deltas(n: int):
    """Jump to the calibrated "touching the surface" tilt and hold --
    stands in for "user presses their wrist into the touching pose"."""
    yield TOUCH_OFFSET
    for i in range(1, n):
        yield (0.0002 * math.sin(i), 0.0001 * math.cos(i * 2), 0.0003 * math.sin(i * 3))


async def _stream_stage(ws, deltas, pen: bool, hz: float, q):
    period = 1.0 / hz
    for d in deltas:
        step = _axis_angle_quat(d, math.sqrt(sum(c * c for c in d)))
        q[:] = _quat_mul(step, tuple(q))
        msg = {
            "t": time.time() * 1000.0,
            "qw": q[0], "qx": q[1], "qy": q[2], "qz": q[3],
            "pen": pen,
        }
        await ws.send(json.dumps(msg))
        await asyncio.sleep(period)


async def run(uri: str, gesture: str, hz: float):
    q = [1.0, 0.0, 0.0, 0.0]
    async with websockets.connect(uri) as ws:
        if gesture == "calibration":
            print("streaming rest stage...")
            q[:] = [1.0, 0.0, 0.0, 0.0]
            await _stream_stage(ws, list(_gesture_deltas("rest", int(hz * 2))), False, hz, q)

            print("streaming touch stage...")
            q[:] = [1.0, 0.0, 0.0, 0.0]
            await _stream_stage(ws, list(_hold_touch_deltas(int(hz * 2))), False, hz, q)

            for point_name in ("top_left", "top_right", "bottom_left", "bottom_right", "center"):
                print(f"streaming point stage '{point_name}' (pen down)...")
                q[:] = [1.0, 0.0, 0.0, 0.0]  # fresh from identity, like a distinct pointing gesture
                await _stream_stage(ws, list(_hold_point_deltas(point_name, int(hz * 2))), True, hz, q)
                await _stream_stage(ws, [(0, 0, 0)], False, hz, q)  # pen up between points
        elif gesture == "touch":
            print("streaming touch gesture...")
            await _stream_stage(ws, list(_hold_touch_deltas(int(hz * 3))), False, hz, q)
            await _stream_stage(ws, [(0, 0, 0)], False, hz, q)
        elif gesture.startswith("point:"):
            point_name = gesture.split(":", 1)[1]
            print(f"streaming point '{point_name}' (pen down)...")
            await _stream_stage(ws, list(_hold_point_deltas(point_name, int(hz * 3))), True, hz, q)
            await _stream_stage(ws, [(0, 0, 0)], False, hz, q)
        elif gesture in ("still", "rest"):
            print("streaming rest gesture (pen up)...")
            await _stream_stage(ws, list(_gesture_deltas(gesture, int(hz * 3))), False, hz, q)
        else:
            print(f"streaming '{gesture}' gesture (pen down)...")
            await _stream_stage(ws, list(_gesture_deltas(gesture, int(hz * 3))), True, hz, q)
            await _stream_stage(ws, [(0, 0, 0)], False, hz, q)
    print("done")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--uri", default="ws://localhost:8765")
    parser.add_argument(
        "--gesture",
        default="circle",
        help="line-h | line-v | circle | rest | touch | point:<top_left|top_right|bottom_left|bottom_right|center> | calibration",
    )
    parser.add_argument("--hz", type=float, default=60.0)
    args = parser.parse_args()
    asyncio.run(run(args.uri, args.gesture, args.hz))
