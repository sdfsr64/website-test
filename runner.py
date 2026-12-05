"""Load-test engine for the loadtest-agent.

Runs HTTP requests against target URLs with N concurrent workers ("browsers"),
optionally through proxies that determine the country of origin. Supports
Run Once and Loop Mode. All state lives in config.json + an in-memory status
dict that the agent tools read.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import statistics
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import aiohttp

CONFIG_PATH = Path(__file__).parent / "config.json"

MAX_URLS = 5
MIN_BROWSERS = 1
MAX_BROWSERS = 10
RUN_MODES = ("run_once", "loop_mode")

DEFAULT_CONFIG: dict = {
    "target_urls": [],
    "browser_count": 3,
    "run_mode": "run_once",
    "proxies": [],
}


@dataclass
class Proxy:
    host: str
    port: int
    username: str
    password: str
    country: str = "unknown"

    def url(self) -> str:
        return f"http://{self.username}:{self.password}@{self.host}:{self.port}"

    def to_dict(self) -> dict:
        return {
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "country": self.country,
        }


@dataclass
class Stats:
    requests: int = 0
    success: int = 0
    errors: int = 0
    latencies: list[float] = field(default_factory=list)
    status_codes: dict[int, int] = field(default_factory=dict)

    def record(self, ok: bool, latency: float, code: int | None) -> None:
        self.requests += 1
        if ok:
            self.success += 1
        else:
            self.errors += 1
        self.latencies.append(latency)
        if code is not None:
            self.status_codes[code] = self.status_codes.get(code, 0) + 1

    def summary(self) -> dict:
        lat = self.latencies
        return {
            "requests_sent": self.requests,
            "success": self.success,
            "errors": self.errors,
            "min_ms": round(min(lat) * 1000) if lat else None,
            "avg_ms": round(statistics.mean(lat) * 1000) if lat else None,
            "max_ms": round(max(lat) * 1000) if lat else None,
            "status_codes": dict(self.status_codes),
        }


class LoadTestEngine:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop = asyncio.Event()
        self._run_future: concurrent.futures.Future | None = None
        self._running = False
        self._started_at: float | None = None
        self._batch: int = 0
        self._url_stats: dict[str, Stats] = {}
        self._country_stats: dict[str, Stats] = {}
        self._errors_by_url: dict[str, list[str]] = {}

    # ----- config -----

    def load_config(self) -> dict:
        if CONFIG_PATH.exists():
            config = json.loads(CONFIG_PATH.read_text())
        else:
            config = dict(DEFAULT_CONFIG)
        return {**DEFAULT_CONFIG, **config}

    def save_config(self, config: dict) -> dict:
        clean = {
            "target_urls": config.get("target_urls", []),
            "browser_count": int(config.get("browser_count", DEFAULT_CONFIG["browser_count"])),
            "run_mode": config.get("run_mode", DEFAULT_CONFIG["run_mode"]),
            "proxies": config.get("proxies", []),
        }
        CONFIG_PATH.write_text(json.dumps(clean, indent=2))
        return clean

    # ----- lifecycle -----

    def is_running(self) -> bool:
        return self._running

    def start(self) -> dict:
        if self._running:
            return {"ok": False, "error": "A run is already in progress. Stop it first."}
        config = self.load_config()
        urls = config["target_urls"]
        if not urls:
            return {"ok": False, "error": "No target URLs configured. Save at least one URL first."}
        bad = [u for u in urls if validate_url(u) is not True]
        if bad:
            return {"ok": False, "error": f"Invalid URLs in config: {bad}"}
        if not (MIN_BROWSERS <= config["browser_count"] <= MAX_BROWSERS):
            return {"ok": False, "error": f"browser_count must be {MIN_BROWSERS}-{MAX_BROWSERS}"}
        if config["run_mode"] not in RUN_MODES:
            return {"ok": False, "error": f"run_mode must be one of {RUN_MODES}"}

        self._ensure_loop()
        self._stop = asyncio.Event()
        self._running = True
        self._started_at = time.monotonic()
        self._batch = 0
        self._url_stats = {u: Stats() for u in urls}
        self._country_stats = {}
        self._errors_by_url = {u: [] for u in urls}
        self._run_future = asyncio.run_coroutine_threadsafe(self._run(config), self._loop)
        return {
            "ok": True,
            "started": True,
            "target_urls": urls,
            "browser_count": config["browser_count"],
            "run_mode": config["run_mode"],
            "countries": [p.get("country", "unknown") for p in config["proxies"]] or ["direct (no proxy)"],
        }

    def stop(self) -> dict:
        if not self._running:
            return {"ok": False, "error": "No run is currently in progress."}
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._run_future is not None:
            self._run_future.cancel()
        return {"ok": True, "stopping": True}

    def _ensure_loop(self) -> None:
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
            self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
            self._thread.start()

    # ----- engine -----

    async def _run(self, config: dict) -> None:
        try:
            proxies = [_proxy_from_dict(p) for p in config["proxies"]]
            urls = config["target_urls"]
            workers = [
                (url, proxies[i % len(proxies)] if proxies else None)
                for i in range(config["browser_count"])
                for url in urls
            ]
            connector = aiohttp.TCPConnector(limit=config["browser_count"] * 4)
            async with aiohttp.ClientSession(connector=connector) as session:
                if config["run_mode"] == "run_once":
                    self._batch += 1
                    await self._one_batch(session, config, workers)
                else:
                    while not self._stop.is_set():
                        self._batch += 1
                        await self._one_batch(session, config, workers)
        except asyncio.CancelledError:
            pass
        finally:
            self._running = False

    async def _one_batch(self, session: aiohttp.ClientSession, config: dict, workers: list) -> None:
        async def one(url: str, proxy: Proxy | None) -> None:
            if self._stop.is_set():
                return
            stats_url = self._url_stats[url]
            country = proxy.country if proxy else "direct"
            stats_country = self._country_stats.setdefault(country, Stats())
            start = time.monotonic()
            try:
                async with session.get(
                    url,
                    proxy=proxy.url() if proxy else None,
                    timeout=aiohttp.ClientTimeout(total=30),
                    ssl=False,
                ) as resp:
                    await resp.read()
                    latency = time.monotonic() - start
                    ok = resp.status < 400
                    stats_url.record(ok, latency, resp.status)
                    stats_country.record(ok, latency, resp.status)
                    if not ok:
                        self._note_error(url, f"HTTP {resp.status}")
            except Exception as exc:
                latency = time.monotonic() - start
                stats_url.record(False, latency, None)
                stats_country.record(False, latency, None)
                self._note_error(url, type(exc).__name__)

        async with asyncio.TaskGroup() as tg:
            for url, proxy in workers:
                tg.create_task(one(url, proxy))
        if config["run_mode"] == "loop_mode" and not self._stop.is_set():
            await asyncio.sleep(1)

    def _note_error(self, url: str, message: str) -> None:
        errors = self._errors_by_url[url]
        if message not in errors and len(errors) < 5:
            errors.append(message)

    # ----- reporting -----

    def status(self) -> dict:
        config = self.load_config()
        total = Stats()
        per_url = {}
        for url, s in self._url_stats.items():
            per_url[url] = s.summary()
            total.requests += s.requests
            total.success += s.success
            total.errors += s.errors
            total.latencies.extend(s.latencies)
            for code, count in s.status_codes.items():
                total.status_codes[code] = total.status_codes.get(code, 0) + count
        elapsed = round(time.monotonic() - self._started_at) if self._started_at else 0
        return {
            "running": self._running,
            "run_mode": config.get("run_mode"),
            "browser_count": config.get("browser_count"),
            "batches_completed": self._batch,
            "elapsed_seconds": elapsed,
            "totals": total.summary(),
            "per_url": per_url,
            "per_country": {c: s.summary() for c, s in self._country_stats.items()},
            "recent_errors_by_url": self._errors_by_url,
        }


def _proxy_from_dict(p: dict) -> Proxy | None:
    if not p or not p.get("host"):
        return None
    return Proxy(
        host=p["host"],
        port=int(p["port"]),
        username=p.get("username", ""),
        password=p.get("password", ""),
        country=p.get("country", "unknown"),
    )


def validate_url(url: str) -> bool | str:
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https":
            return "must start with https://"
        if not parsed.netloc:
            return "missing host"
        return True
    except Exception:
        return "unparseable URL"


engine = LoadTestEngine()
