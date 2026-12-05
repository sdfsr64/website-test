"""Smoke test for the loadtest-agent: engine + tools, against a loopback HTTPS target."""

import asyncio
import http.server
import json
import ssl
import sys
import threading
from pathlib import Path

sys.path.insert(0, "/workspace/loadtest-agent")
from runner import engine  # noqa: E402

HITS = {"count": 0}


class Target(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        HITS["count"] += 1
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def start_target():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 8901), Target)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain("/tmp/cert.pem", "/tmp/key.pem")
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def main():
    server = start_target()

    engine.save_config(
        {
            "target_urls": ["https://127.0.0.1:8901/", "https://127.0.0.1:8901/slow"],
            "browser_count": 3,
            "run_mode": "run_once",
            "proxies": [],
        }
    )
    result = engine.start()
    assert result["ok"], result
    while engine.is_running():
        await asyncio.sleep(0.2)
    status = engine.status()
    print("run_once:", json.dumps(status["totals"]))
    assert status["totals"]["requests_sent"] == 6, status["totals"]
    assert status["totals"]["success"] == 6, status["totals"]
    assert HITS["count"] == 6
    assert status["per_url"]["https://127.0.0.1:8901/"]["requests_sent"] == 3

    engine.save_config(
        {
            "target_urls": ["https://127.0.0.1:8901/"],
            "browser_count": 2,
            "run_mode": "loop_mode",
            "proxies": [],
        }
    )
    result = engine.start()
    assert result["ok"], result
    await asyncio.sleep(1)
    assert engine.is_running()
    first = engine.status()["totals"]["requests_sent"]
    await asyncio.sleep(1.5)
    assert engine.is_running()
    status = engine.status()
    print("loop_mode mid-run:", json.dumps(status["totals"]))
    assert first >= 2, first
    assert status["totals"]["requests_sent"] > first, (first, status["totals"])
    engine.stop()
    while engine.is_running():
        await asyncio.sleep(0.2)
    stopped = engine.status()
    print("loop_mode after stop:", json.dumps(stopped["totals"]))
    assert not engine.is_running()

    saved = json.loads((Path(engine.__module__ and "/workspace/loadtest-agent/config.json")).read_text())
    assert saved["run_mode"] == "loop_mode" and saved["browser_count"] == 2

    server.shutdown()
    print("SMOKE TEST PASSED")


asyncio.run(main())
