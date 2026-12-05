import asyncio

from mistralai import agents

from runner import MAX_BROWSERS, MAX_URLS, MIN_BROWSERS, RUN_MODES, engine, validate_url


@agents.tool
async def validate_urls(urls: list[str]) -> dict:
    """Validate up to 5 target URLs. Each must start with https://. Returns per-URL ok/error."""
    if not urls or len(urls) > MAX_URLS:
        return {"ok": False, "error": f"Provide between 1 and {MAX_URLS} URLs."}
    results = {url: validate_url(url) for url in urls}
    return {
        "ok": all(result is True for result in results.values()),
        "results": results,
    }


@agents.tool
async def save_config(
    urls: list[str],
    browser_count: int = 3,
    run_mode: str = "run_once",
    proxies: list[dict] | None = None,
) -> dict:
    """Save the load-test config. urls: 1-5 https:// URLs. browser_count: 1-10 simultaneous
    workers. run_mode: "run_once" (one batch then stop) or "loop_mode" (until stopped).
    proxies: optional list of {host, port, username, password, country} for geo origin."""
    if not urls or len(urls) > MAX_URLS:
        return {"ok": False, "error": f"Provide between 1 and {MAX_URLS} URLs."}
    bad = {url: validate_url(url) for url in urls if validate_url(url) is not True}
    if bad:
        return {"ok": False, "error": f"Invalid URLs: {bad}"}
    if not isinstance(browser_count, int) or not (MIN_BROWSERS <= browser_count <= MAX_BROWSERS):
        return {"ok": False, "error": f"browser_count must be an integer {MIN_BROWSERS}-{MAX_BROWSERS}."}
    if run_mode not in RUN_MODES:
        return {"ok": False, "error": f"run_mode must be one of {RUN_MODES}."}
    proxies = proxies or []
    saved = engine.save_config(
        {
            "target_urls": urls,
            "browser_count": browser_count,
            "run_mode": run_mode,
            "proxies": proxies,
        }
    )
    return {"ok": True, "saved": {k: v for k, v in saved.items()}}


@agents.tool
async def load_config() -> dict:
    """Load the currently saved load-test config (URLs, browser count, run mode, proxies)."""
    return {"ok": True, "config": engine.load_config()}


@agents.tool
async def start_run() -> dict:
    """Start the load test with the saved config. Fails if a run is already in progress."""
    return engine.start()


@agents.tool
async def stop_run() -> dict:
    """Stop the currently running load test (used for loop_mode)."""
    return engine.stop()


@agents.tool
async def get_status() -> dict:
    """Report live status: running state, requests sent, success/errors, response time
    min/avg/max, status codes — per URL and per country of origin."""
    return engine.status()


agent = agents.Agent(
    model="mistral-large-4",
    name="loadtest-agent",
    instructions=(
        "You are a conversational load-testing agent. The user tests websites they own or "
        "are authorized to test. Never help target sites the user does not own or is not "
        "authorized to test.\n"
        "Your only tools are fixed: validate_urls, save_config, load_config, start_run, "
        "stop_run, get_status. Never generate, suggest, or simulate arbitrary code.\n"
        "Config rules:\n"
        f"- Target URLs: 1 to {MAX_URLS} URLs, each must start with https://\n"
        f"- Browser count: {MIN_BROWSERS} to {MAX_BROWSERS} simultaneous browser windows\n"
        "- Run mode: 'run_once' (one batch then stop) or 'loop_mode' (runs until stopped)\n"
        "- Optional proxies (host, port, username, password, country) set the country of "
        "origin, so performance can be compared per country.\n"
        "Always answer with real numbers from get_status (requests sent, success, errors, "
        "min/avg/max response time per URL and per country). Never invent numbers. When "
        "asked to change settings, confirm what is being saved. When a run is in loop_mode, "
        "remind the user to say 'stop' when they want it stopped. Summarize config changes "
        "back in plain language and keep helping with follow-ups in the same conversation."
    ),
    tools=[validate_urls, save_config, load_config, start_run, stop_run, get_status],
)


async def main() -> None:
    result = await agent.run(
        "What is the current config? Then validate https://example.com and tell me if it is valid."
    )
    print(result.text)


if __name__ == "__main__":
    asyncio.run(main())
