from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

from ...config import get_settings
from ...swarm.pool import BROWSER_SEMAPHORE, ProfileMutexManager
from ...uploader.human import (
    detect_auth_required,
    human_move_and_click,
    human_type,
    load_selectors,
    save_diagnostic_bundle,
)


@dataclass
class UploadResult:
    status: str  # "COMPLETED" | "PAUSED_AUTH_REQUIRED" | "UPLOAD_SUBMITTED_UNVERIFIED" | "FAILED_RETRYABLE"
    url: str | None = None
    message: str = ""
    diagnostic_dir: str | None = None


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
async def _open_chrome_session(playwright: Any, profile_dir: Path) -> AsyncIterator[tuple[Any, Any]]:
    """Attach via CHROME_CDP_URL if configured, otherwise launch headed Chrome persistent profile."""
    settings = get_settings()
    cdp_url = settings.chrome_cdp_url.strip()
    if cdp_url:
        browser = await playwright.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        page = await context.new_page()
        try:
            yield context, page
        finally:
            try:
                await page.close()
            except Exception:
                pass
        return

    context = await _launch_persistent_context(playwright, profile_dir)
    page = context.pages[0] if context.pages else await context.new_page()
    try:
        yield context, page
    finally:
        try:
            await context.close()
        except Exception:
            pass


async def _wait_until_enabled(page: Any, selector: str, timeout_ms: int = 45000) -> None:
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
            from playwright.async_api import async_playwright

            page = None
            try:
                async with async_playwright() as p:
                    async with _open_chrome_session(p, profile_dir) as (_context, page):
                        step = "navigate_studio"
                        await page.goto(selectors["studio_url"], wait_until="domcontentloaded", timeout=45000)
                        await asyncio.sleep(3.0)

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
                        await human_move_and_click(page, selectors["create_button"])
                        await human_move_and_click(page, selectors["upload_menu_item"])

                        step = "select_file"
                        file_input = page.locator(selectors["file_input"]).first
                        await file_input.set_input_files(str(video_path))
                        await page.locator(selectors["title_textbox"]).first.wait_for(state="visible", timeout=25000)

                        step = "fill_metadata"
                        await human_type(page, selectors["title_textbox"], title_text)
                        desc_text = str(metadata.get("description") or "")[:4500]
                        if desc_text:
                            await human_type(page, selectors["description_textbox"], desc_text)

                        await human_move_and_click(page, selectors["not_made_for_kids_radio"])

                        if metadata.get("ai_disclosure", True):
                            try:
                                await human_move_and_click(page, selectors["show_more_button"], timeout_ms=4000)
                                await human_move_and_click(page, selectors["altered_content_yes"], timeout_ms=4000)
                            except Exception:
                                pass

                        step = "wizard_next"
                        for _ in range(3):
                            await human_move_and_click(page, selectors["next_button"])
                            await asyncio.sleep(1.0)

                        step = "set_visibility_and_publish"
                        vis_key = f"visibility_{visibility}" if f"visibility_{visibility}" in selectors else "visibility_private"
                        await human_move_and_click(page, selectors[vis_key])
                        await asyncio.sleep(1.0)

                        # Wait for checks / Done button to become enabled, then mark submit step
                        await _wait_until_enabled(page, selectors["done_button"], timeout_ms=45000)
                        step = "submit_done"
                        await human_move_and_click(page, selectors["done_button"])
                        await asyncio.sleep(3.5)

                        url_out = page.url
                        try:
                            link_loc = page.locator(selectors["published_link"]).first
                            href = await link_loc.get_attribute("href", timeout=5000)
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
