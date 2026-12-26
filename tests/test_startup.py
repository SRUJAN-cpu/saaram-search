import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from app.core.config import HOST


@pytest.mark.parametrize("cli", [True, False])
def test_start(cli):
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = str(sock.getsockname()[1])
    args = [sys.executable, "server.py"]
    if cli:
        args.extend(["--port", port])
    server = subprocess.Popen(args, cwd=Path(__file__).resolve().parents[1],
                              env={**os.environ, "PORT": "invalid" if cli else port})
    try:
        end = time.monotonic() + 10
        with httpx.Client(trust_env=False, timeout=1) as client:
            while time.monotonic() < end:
                assert server.poll() is None
                try:
                    response = client.post(f"http://{HOST}:{port}/inspect", json={
                        "contract": "agent-search/1", "url": "https://example.org", "query": "",
                    })
                except httpx.ConnectError:
                    time.sleep(0.05)
                    continue
                assert response.status_code == 200
                assert response.json()["error"]["code"] == "unsupported"
                return
            pytest.fail("Loopback startup timed out")
    finally:
        server.terminate()
        server.wait(timeout=5)
