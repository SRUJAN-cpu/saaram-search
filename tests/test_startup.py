import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
import pytest

from app.core.config import HOST


def wait_ready(server, client, port):
    """Retry only transport startup failures, within the original ten seconds."""
    end = time.monotonic() + 10
    while (remaining := end - time.monotonic()) > 0:
        assert server.poll() is None, f"Server exited during startup ({server.returncode})"
        try:
            return client.post(f"http://{HOST}:{port}/inspect", timeout=min(1, remaining), json={
                "contract": "agent-search/1", "url": "http://127.0.0.1/", "query": "",
            })
        except (httpx.ConnectError, httpx.TimeoutException):
            time.sleep(max(0, min(.05, end - time.monotonic())))
    pytest.fail("Loopback startup timed out")


def test_readiness_retries_transient_transport_errors():
    client = Mock()
    ready = httpx.Response(200)
    client.post.side_effect = [httpx.ConnectError("starting"), httpx.ConnectTimeout("starting"),
                               httpx.ReadTimeout("starting"), ready]
    with patch(f"{__name__}.time.sleep"):
        assert wait_ready(Mock(poll=lambda: None), client, "1234") is ready
    assert client.post.call_count == 4


def test_readiness_deadline_bounds_last_request():
    client = Mock()
    client.post.side_effect = httpx.ConnectTimeout("starting")
    with patch(f"{__name__}.time") as clock:
        clock.monotonic.side_effect = [0, 9.75, 10, 10]
        with pytest.raises(pytest.fail.Exception, match="Loopback startup timed out"):
            wait_ready(Mock(poll=lambda: None), client, "1234")
    assert client.post.call_count == 1
    assert client.post.call_args.kwargs["timeout"] == .25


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
        with httpx.Client(trust_env=False, timeout=1) as client:
            response = wait_ready(server, client, port)
            assert response.status_code == 200
            assert response.json()["error"]["code"] == "blocked"
    finally:
        server.terminate()
        server.wait(timeout=5)
