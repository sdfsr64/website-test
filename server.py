"""Local config UI for the loadtest-agent.

Serves webui/index.html and a small JSON API on 127.0.0.1 only.
Run:  uv run python server.py   then open http://127.0.0.1:8077
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from runner import MAX_BROWSERS, MAX_URLS, MIN_BROWSERS, RUN_MODES, engine, validate_url

UI_PATH = Path(__file__).parent / "webui" / "index.html"


def save_main_config(payload: dict) -> dict:
    urls = payload.get("target_urls", [])
    if not urls or len(urls) > MAX_URLS:
        return {"ok": False, "error": f"Provide 1 to {MAX_URLS} URLs."}
    bad = {u: validate_url(u) for u in urls if validate_url(u) is not True}
    if bad:
        return {"ok": False, "error": f"Invalid URLs: {bad}"}
    try:
        browser_count = int(payload.get("browser_count", 3))
    except (TypeError, ValueError):
        return {"ok": False, "error": "browser_count must be an integer."}
    if not (MIN_BROWSERS <= browser_count <= MAX_BROWSERS):
        return {"ok": False, "error": f"browser_count must be {MIN_BROWSERS}-{MAX_BROWSERS}."}
    run_mode = payload.get("run_mode", "run_once")
    if run_mode not in RUN_MODES:
        return {"ok": False, "error": f"run_mode must be one of {RUN_MODES}."}
    config = engine.load_config()
    config.update({"target_urls": urls, "browser_count": browser_count, "run_mode": run_mode})
    saved = engine.save_config(config)
    return {"ok": True, "saved": {k: v for k, v in saved.items()}}


def save_proxy(payload: dict) -> dict:
    proxy = payload.get("proxy")
    config = engine.load_config()
    if proxy is None:
        config["proxies"] = []
        engine.save_config(config)
        return {"ok": True, "removed": True}
    required = ("host", "port", "username", "password")
    if not all(proxy.get(k) for k in required):
        return {"ok": False, "error": "Proxy needs host, port, username, password."}
    entry = {
        "host": str(proxy["host"]),
        "port": int(proxy["port"]),
        "username": str(proxy["username"]),
        "password": str(proxy["password"]),
        "country": str(payload.get("country") or "unknown"),
    }
    config["proxies"] = [entry]
    engine.save_config(config)
    return {"ok": True, "saved": {k: v for k, v in entry.items() if k != "password"}}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: dict, code: int = 200) -> None:
        self._send(code, json.dumps(data).encode(), "application/json")

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            self._send(200, UI_PATH.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/config":
            config = engine.load_config()
            config["proxies"] = [
                {k: ("********" if k == "password" else v) for k, v in p.items()}
                for p in config.get("proxies", [])
            ]
            self._json({"ok": True, "config": config})
        elif self.path == "/api/status":
            self._json(engine.status())
        else:
            self._json({"ok": False, "error": "not found"}, 404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._json({"ok": False, "error": "bad JSON"}, 400)
        if self.path == "/api/config":
            self._json(save_main_config(payload))
        elif self.path == "/api/proxy":
            self._json(save_proxy(payload))
        elif self.path == "/api/start":
            self._json(engine.start())
        elif self.path == "/api/stop":
            self._json(engine.stop())
        else:
            self._json({"ok": False, "error": "not found"}, 404)

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 8077), Handler)
    print("Load Test Bot config UI: http://127.0.0.1:8077  (Ctrl+C to quit)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
