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
    """Move cursor along a smooth quadratic Bezier path before clicking."""
    loc = page.locator(selector).first
    await loc.wait_for(state="visible", timeout=timeout_ms)
    box = await loc.bounding_box()
    if box:
        target_x = box["x"] + box["width"] * random.uniform(0.35, 0.65)
        target_y = box["y"] + box["height"] * random.uniform(0.35, 0.65)
        start_x = max(10.0, target_x - random.uniform(120, 260))
        start_y = max(10.0, target_y - random.uniform(60, 180))
        ctrl_x = (start_x + target_x) / 2 + random.uniform(-40, 40)
        ctrl_y = (start_y + target_y) / 2 + random.uniform(-40, 40)

        steps = random.randint(10, 16)
        for i in range(1, steps + 1):
            t = i / steps
            x = (1 - t) ** 2 * start_x + 2 * (1 - t) * t * ctrl_x + t**2 * target_x
            y = (1 - t) ** 2 * start_y + 2 * (1 - t) * t * ctrl_y + t**2 * target_y
            await page.mouse.move(x, y)
            await asyncio.sleep(random.uniform(0.008, 0.02))
    await asyncio.sleep(random.uniform(0.12, 0.35))
    await loc.click()


async def human_type(page: Any, selector: str, text: str, timeout_ms: int = 8000) -> None:
    """Type character-by-character with 40-120ms randomized cadence."""
    await human_move_and_click(page, selector, timeout_ms=timeout_ms)
    await page.keyboard.press("Control+A")
    await asyncio.sleep(random.uniform(0.08, 0.2))
    await page.keyboard.press("Backspace")
    for ch in text:
        await page.keyboard.type(ch, delay=random.randint(40, 115))


async def detect_auth_required(page: Any, auth_indicators: list[str]) -> str | None:
    """Detect login wall, 2FA, or platform verification without ever bypassing it."""
    current_url = (page.url or "").lower()
    for ind in auth_indicators:
        if ind.lower() in current_url:
            return f"URL indicates authentication/verification required ({current_url})"
    try:
        body_text = (await page.inner_text("body"))[:3000].lower()
        auth_verbs = ("sign in", "verify", "login", "captcha", "đăng nhập", "xác minh", "mã xác thực")
        for ind in auth_indicators:
            if ind.lower() in body_text and any(v in body_text for v in auth_verbs):
                return f"Page requires manual user verification/login ('{ind}')"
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
            await page.screenshot(path=str(diag_dir / f"{platform}_{ts}_screen.png"), full_page=False)
        except Exception:
            pass
        try:
            html = await page.content()
            (diag_dir / f"{platform}_{ts}_dom.html").write_text(html[:250_000], encoding="utf-8")
        except Exception:
            pass
    return diag_dir
