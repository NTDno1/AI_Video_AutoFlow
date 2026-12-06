from __future__ import annotations

import asyncio
import json
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def load_selectors(name: str) -> dict[str, Any]:
    path = Path(__file__).resolve().parent / "selectors" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


async def human_move_and_click(page: Any, selector: str, timeout_ms: int = 8000) -> None:
    """Scroll target into view, move cursor along a smooth Bezier path, and click."""
    loc = page.locator(selector).first
    await loc.wait_for(state="visible", timeout=timeout_ms)
    await loc.scroll_into_view_if_needed(timeout=timeout_ms)
    box = await loc.bounding_box()
    if box:
        target_x = box["x"] + box["width"] * random.uniform(0.35, 0.65)
        target_y = box["y"] + box["height"] * random.uniform(0.35, 0.65)
        start_x = max(10.0, target_x - random.uniform(120, 260))
        start_y = max(10.0, target_y - random.uniform(60, 180))
        ctrl_x = (start_x + target_x) / 2 + random.uniform(-40, 40)
        ctrl_y = (start_y + target_y) / 2 + random.uniform(-40, 40)

        steps = random.randint(8, 14)
        for i in range(1, steps + 1):
            t = i / steps
            x = (1 - t) ** 2 * start_x + 2 * (1 - t) * t * ctrl_x + t**2 * target_x
            y = (1 - t) ** 2 * start_y + 2 * (1 - t) * t * ctrl_y + t**2 * target_y
            await page.mouse.move(x, y)
            await asyncio.sleep(random.uniform(0.006, 0.015))
    await asyncio.sleep(random.uniform(0.1, 0.25))
    await loc.click()


async def human_type(page: Any, selector: str, text: str, timeout_ms: int = 10000) -> None:
    """Focus field, clear existing content, and insert text cleanly without triggering # hashtag popups."""
    await human_move_and_click(page, selector, timeout_ms=timeout_ms)
    await page.keyboard.press("Control+A")
    await asyncio.sleep(random.uniform(0.06, 0.15))
    await page.keyboard.press("Backspace")
    await page.keyboard.insert_text(text)
    await asyncio.sleep(0.3)


async def ensure_radio_checked(page: Any, selector: str, timeout_ms: int = 12000) -> None:
    """Click a Polymer/HTML radio button and confirm aria-checked/checked state."""
    loc = page.locator(selector).first
    await loc.wait_for(state="visible", timeout=timeout_ms)
    await loc.scroll_into_view_if_needed(timeout=timeout_ms)
    await human_move_and_click(page, selector, timeout_ms=timeout_ms)
    await asyncio.sleep(0.4)
    aria_checked = await loc.get_attribute("aria-checked")
    checked_attr = await loc.get_attribute("checked")
    if aria_checked != "true" and checked_attr is None:
        await loc.click(force=True)
        await asyncio.sleep(0.4)


async def detect_auth_required(page: Any, auth_indicators: list[str]) -> str | None:
    """Detect login wall, 2FA, or platform verification without false positives on logged-in pages."""
    current_url = (page.url or "").lower()
    strict_url_tokens = ("accounts.google.com", "youtube.com/signin", "tiktok.com/login", "/signin", "/challenge")
    for tok in set(strict_url_tokens) | {x.lower() for x in auth_indicators}:
        if tok in current_url:
            return f"URL indicates authentication/verification required ({current_url})"

    try:
        if "studio.youtube.com" in current_url:
            if await page.locator("ytcp-app, #create-icon, ytcp-uploads-dialog, input[type='file']").count() > 0:
                return None
        if "tiktok.com/tiktokstudio" in current_url:
            if await page.locator("input[type='file']").count() > 0:
                return None

        if await page.locator("input[type='email'], input[type='password'], [data-e2e='login-modal']").count() > 0:
            return "Login form detected on page."
    except Exception:
        pass
    return None


async def save_diagnostic_bundle(
    page: Any | None,
    job_dir: Path,
    platform: str,
    step: str,
    error: str,
) -> Path:
    """Save screenshot, DOM snapshot, and step log when Stage 7 encounters an error."""
    diag_dir = job_dir / "diagnostics"
    diag_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    meta_path = diag_dir / f"{platform}_{ts}_error.json"
    meta_path.write_text(
        json.dumps(
            {
                "platform": platform,
                "step": step,
                "error": error,
                "url": page.url if page else None,
                "timestamp": ts,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if page is not None:
        try:
            await page.screenshot(path=str(diag_dir / f"{platform}_{ts}_screen.png"), full_page=False, timeout=8000)
        except Exception:
            pass
        try:
            html = await page.content()
            (diag_dir / f"{platform}_{ts}_dom.html").write_text(html[:250_000], encoding="utf-8")
        except Exception:
            pass
    return diag_dir
