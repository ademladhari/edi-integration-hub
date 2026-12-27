"""Pictures of the Grafana dashboards for a stretch of time."""

from collections.abc import Mapping
from pathlib import Path

from playwright.async_api import async_playwright

DASHBOARDS = {"hub-overview": 1180, "hub-partners": 1500, "hub-queues": 900}


async def take(
    env: Mapping[str, str],
    folder: Path,
    start: float,
    end: float,
    prefix: str = "",
    dashboards: Mapping[str, int] = DASHBOARDS,
) -> list[Path]:
    """`start` and `end` in seconds since 1970. Returns the files."""
    folder.mkdir(parents=True, exist_ok=True)
    base, made = f"http://127.0.0.1:{env['GRAFANA_PORT']}", []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page(viewport={"width": 1500, "height": 1000})
        login = {"user": env["GRAFANA_USER"], "password": env["GRAFANA_PASSWORD"]}
        await page.request.post(f"{base}/login", data=login)
        for uid, height in dashboards.items():
            await page.set_viewport_size({"width": 1500, "height": height})
            span = f"from={int(start * 1000)}&to={int(end * 1000)}"
            await page.goto(f"{base}/d/{uid}?{span}&kiosk")
            await page.wait_for_timeout(6000)  # the panels load one after the other
            path = folder / f"{prefix}{uid.removeprefix('hub-')}.png"
            await page.screenshot(path=str(path))
            made.append(path)
        await browser.close()
    return made
