from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from ...config import get_settings
from ...swarm.pool import BROWSER_SEMAPHORE, ProfileMutexManager
from ...uploader.human import (
    detect_auth_required,
    ensure_radio_checked,
    human_move_and_click,
    human_type,
    load_selectors,
    save_diagnostic_bundle,
)

_SHARED_PW: Any = None
_SHARED_BROWSER: Any = None


@dataclass
class UploadResult:
    status: str  # "COMPLETED" | "PAUSED_AUTH_REQUIRED" | "UPLOAD_SUBMITTED_UNVERIFIED" | "FAILED_RETRYABLE"
    url: str | None = None
    message: str = ""
    diagnostic_dir: str | None = None


async def _resolve_cdp_endpoint(raw_cdp: str) -> str:
    """Resolve direct ws:// URL or Chrome 146+/158 DevToolsActivePort WebSocket path."""
    cleaned = raw_cdp.strip()
    if cleaned.startswith(("ws://", "wss://")):
        return cleaned

    if cleaned.startswith("http://"):
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(f"{cleaned.rstrip('/')}/json/version")
                if resp.status_code == 200:
                    return cleaned
        except Exception:
            pass

    active_port_file = (
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Google"
        / "Chrome"
        / "User Data"
        / "DevToolsActivePort"
    )
    if active_port_file.exists():
        lines = [ln.strip() for ln in active_port_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if len(lines) >= 2:
            return f"ws://127.0.0.1:{lines[0]}{lines[1]}"

    return cleaned


async def close_shared_cdp() -> None:
    """Detach cached CDP browser and stop Playwright cleanly at process/script end."""
    global _SHARED_PW, _SHARED_BROWSER
    if _SHARED_BROWSER is not None:
        try:
            await _SHARED_BROWSER.close()
        except Exception:
            pass
        _SHARED_BROWSER = None
    if _SHARED_PW is not None:
        try:
            await _SHARED_PW.stop()
        except Exception:
            pass
        _SHARED_PW = None


async def _launch_persistent_context(playwright: Any, profile_dir: Path) -> Any:
    settings = get_settings()
    args = [f"--disk-cache-size={settings.browser_disk_cache_bytes}"]
    channels_to_try = [settings.browser_channel]
    if settings.browser_channel != "chrome":
        channels_to_try.append("chrome")
    if "msedge" not in channels_to_try:
        channels_to_try.append("msedge")
    last_exc: Exception | None = None
    for ch in channels_to_try:
        try:
            return await playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel=ch,
                headless=False,
                args=args,
                viewport={"width": 1280, "height": 820},
            )
        except Exception as exc:
            last_exc = exc
    raise RuntimeError(f"Could not launch Chrome or Edge persistent context: {last_exc}")


@asynccontextmanager
async def _open_chrome_session(profile_dir: Path) -> AsyncIterator[tuple[Any, Any]]:
    """Reuse cached CDP browser when CHROME_CDP_URL is set (only 1 Allow prompt), else launch persistent Chrome."""
    global _SHARED_PW, _SHARED_BROWSER
    from playwright.async_api import async_playwright

    settings = get_settings()
    raw_cdp = settings.chrome_cdp_url.strip()
    if raw_cdp:
        endpoint = await _resolve_cdp_endpoint(raw_cdp)
        if _SHARED_BROWSER is None or not _SHARED_BROWSER.is_connected():
            if _SHARED_PW is None:
                _SHARED_PW = await async_playwright().start()
            _SHARED_BROWSER = await _SHARED_PW.chromium.connect_over_cdp(endpoint, timeout=60000)

        context = _SHARED_BROWSER.contexts[0] if _SHARED_BROWSER.contexts else await _SHARED_BROWSER.new_context()
        page = await context.new_page()
        try:
            yield context, page
        finally:
            try:
                await page.close()
            except Exception:
                pass
        return

    async with async_playwright() as p:
        context = await _launch_persistent_context(p, profile_dir)
        page = context.pages[0] if context.pages else await context.new_page()
        try:
            yield context, page
        finally:
            try:
                await context.close()
            except Exception:
                pass


async def _wait_until_enabled(page: Any, selector: str, timeout_ms: int = 60000) -> None:
    loc = page.locator(selector).first
    await loc.wait_for(state="visible", timeout=timeout_ms)
    deadline = asyncio.get_running_loop().time() + (timeout_ms / 1000.0)
    while asyncio.get_running_loop().time() < deadline:
        disabled = await loc.get_attribute("disabled")
        aria_disabled = await loc.get_attribute("aria-disabled")
        if disabled is None and aria_disabled != "true":
            return
        await asyncio.sleep(0.5)


async def upload_to_youtube_studio(
    db: Any,
    channel_id: str,
    job_id: str,
    job_dir: Path,
    video_path: Path,
    metadata: dict[str, Any],
    visibility: str = "private",
    is_unverified_retry: bool = False,
    dry_run: bool = False,
) -> UploadResult:
    if dry_run:
        return UploadResult(
            status="COMPLETED",
            url=f"https://studio.youtube.com/video/dryrun_{job_id}/edit",
            message="Dry-run YouTube Studio upload verified.",
        )

    selectors = load_selectors("youtube_studio")
    mutex = ProfileMutexManager(db)
    step = "init"

    async with BROWSER_SEMAPHORE:
        with mutex.lock_scope(channel_id, f"upload_yt_{job_id}") as profile_dir:
            try:
                async with _open_chrome_session(profile_dir) as (_context, page):
                    try:
                        step = "navigate_studio"
                        await page.goto(selectors["studio_url"], wait_until="domcontentloaded", timeout=45000)
                        await asyncio.sleep(4.0)

                        auth_reason = await detect_auth_required(page, selectors["auth_indicators"])
                        if auth_reason:
                            diag = await save_diagnostic_bundle(page, job_dir, "youtube", "auth_required", auth_reason)
                            return UploadResult(
                                status="PAUSED_AUTH_REQUIRED",
                                message=auth_reason,
                                diagnostic_dir=str(diag),
                            )

                        title_text = str(metadata.get("title") or job_id)[:95]
                        if is_unverified_retry:
                            step = "idempotency_check"
                            body = (await page.inner_text("body"))[:8000]
                            if title_text[:30].lower() in body.lower():
                                return UploadResult(
                                    status="COMPLETED",
                                    url=page.url,
                                    message="Idempotency check found previously submitted video on YouTube Studio.",
                                )

                        step = "open_upload_dialog"
                        file_input = page.locator(selectors["file_input"]).first
                        if await file_input.count() == 0:
                            await human_move_and_click(page, selectors["create_button"], timeout_ms=15000)
                            await human_move_and_click(page, selectors["upload_menu_item"], timeout_ms=10000)
                            await file_input.wait_for(state="attached", timeout=15000)

                        step = "select_file"
                        await file_input.set_input_files(str(video_path))
                        await page.locator(selectors["title_textbox"]).first.wait_for(state="visible", timeout=30000)

                        step = "fill_metadata"
                        await human_type(page, selectors["title_textbox"], title_text)
                        desc_text = str(metadata.get("description") or "")[:4500]
                        if desc_text:
                            await human_type(page, selectors["description_textbox"], desc_text)

                        await ensure_radio_checked(page, selectors["not_made_for_kids_radio"], timeout_ms=12000)

                        if metadata.get("ai_disclosure", True):
                            try:
                                await human_move_and_click(page, selectors["show_more_button"], timeout_ms=5000)
                                await ensure_radio_checked(page, selectors["altered_content_yes"], timeout_ms=5000)
                            except Exception:
                                pass

                        step = "wizard_next"
                        vis_key = f"visibility_{visibility}" if f"visibility_{visibility}" in selectors else "visibility_private"
                        for _ in range(4):
                            if await page.locator(selectors[vis_key]).first.is_visible():
                                break
                            await human_move_and_click(page, selectors["next_button"], timeout_ms=10000)
                            await asyncio.sleep(1.5)

                        if not await page.locator(selectors[vis_key]).first.is_visible():
                            try:
                                await human_move_and_click(page, selectors["visibility_step_badge"], timeout_ms=5000)
                                await asyncio.sleep(1.5)
                            except Exception:
                                pass

                        step = "set_visibility_and_publish"
                        await ensure_radio_checked(page, selectors[vis_key], timeout_ms=15000)
                        await asyncio.sleep(1.0)

                        await _wait_until_enabled(page, selectors["done_button"], timeout_ms=60000)
                        url_out = page.url
                        try:
                            link_loc = page.locator(selectors["published_link"]).first
                            href = await link_loc.get_attribute("href", timeout=3000)
                            if href:
                                url_out = href
                        except Exception:
                            pass

                        step = "submit_done"
                        await human_move_and_click(page, selectors["done_button"], timeout_ms=15000)
                        await asyncio.sleep(5.0)

                        if url_out == page.url:
                            try:
                                link_loc = page.locator(selectors["published_link"]).first
                                href = await link_loc.get_attribute("href", timeout=4000)
                                if href:
                                    url_out = href
                            except Exception:
                                pass

                        await page.screenshot(path=str(job_dir / "yt_upload_confirm.png"))
                        return UploadResult(status="COMPLETED", url=url_out, message="Uploaded to YouTube Studio.")
                    except Exception as exc:
                        diag = await save_diagnostic_bundle(page, job_dir, "youtube", step, str(exc))
                        status = "UPLOAD_SUBMITTED_UNVERIFIED" if step == "submit_done" else "FAILED_RETRYABLE"
                        return UploadResult(
                            status=status,
                            message=f"YouTube upload interrupted at '{step}': {exc}",
                            diagnostic_dir=str(diag),
                        )
            except Exception as exc:
                diag = await save_diagnostic_bundle(None, job_dir, "youtube", step, str(exc))
                return UploadResult(
                    status="FAILED_RETRYABLE",
                    message=f"YouTube upload session failed at '{step}': {exc}",
                    diagnostic_dir=str(diag),
                )
