"""End-to-end smoke test: real StreamServer + real websocket client,
no watch hardware needed. Confirms the wire protocol round-trips."""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wearapen.network import StreamServer
from tests.simulate_watch import run as simulate_run


def test_server_receives_streamed_samples():
    server = StreamServer(host="127.0.0.1", port=8799)
    server.start()

    deadline = time.time() + 5
    status = None
    while time.time() < deadline:
        try:
            status = server.status_queue.get(timeout=0.1)
            if status.startswith("listening"):
                break
        except Exception:
            continue
    assert status is not None and status.startswith("listening"), f"server never started listening: {status}"

    asyncio.run(simulate_run("ws://127.0.0.1:8799", "circle", 60.0))

    samples = []
    deadline = time.time() + 2
    while time.time() < deadline:
        try:
            samples.append(server.sample_queue.get(timeout=0.1))
        except Exception:
            continue

    assert len(samples) > 50, f"expected many samples, got {len(samples)}"
    assert any(s.pen for s in samples), "expected some pen-down samples"
    assert any(not s.pen for s in samples), "expected some pen-up samples"
    for s in samples[:5]:
        import numpy as np
        assert abs(np.linalg.norm(s.quat) - 1.0) < 1e-6

    server.stop()


if __name__ == "__main__":
    test_server_receives_streamed_samples()
    print("OK  test_server_receives_streamed_samples")
