from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ...swarm.pool import BROWSER_SEMAPHORE, ProfileMutexManager
from ...uploader.adapters.youtube import UploadResult, _open_chrome_session, _wait_until_enabled
from ...uploader.human import (
    detect_auth_required,
    human_move_and_click,
    human_type,
    load_selectors,
    save_diagnostic_bundle,
)


async def upload_to_tiktok_studio(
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
            url=f"https://www.tiktok.com/@dryrun/video/{job_id}",
            message="Dry-run TikTok Studio upload verified.",
        )

    selectors = load_selectors("tiktok_studio")
    mutex = ProfileMutexManager(db)
    step = "init"

    async with BROWSER_SEMAPHORE:
        with mutex.lock_scope(channel_id, f"upload_tt_{job_id}") as profile_dir:
            try:
                async with _open_chrome_session(profile_dir) as (_context, page):
                    try:
                        caption = str(metadata.get("caption") or job_id)[:220]
                        if is_unverified_retry:
                            step = "idempotency_check"
                            await page.goto(selectors["content_list_url"], wait_until="domcontentloaded", timeout=45000)
                            await asyncio.sleep(3.0)
                            body = (await page.inner_text("body"))[:8000]
                            if caption[:24].lower() in body.lower():
                                return UploadResult(
                                    status="COMPLETED",
                                    url=page.url,
                                    message="Idempotency check found previously submitted video on TikTok Studio.",
                                )

                        step = "navigate_studio"
                        await page.goto(selectors["studio_url"], wait_until="domcontentloaded", timeout=45000)
                        await asyncio.sleep(4.5)

                        file_input = page.locator(selectors["file_input"]).first
                        try:
                            await file_input.wait_for(state="attached", timeout=10000)
                        except Exception:
                            pass

                        auth_reason = await detect_auth_required(page, selectors["auth_indicators"])
                        if auth_reason:
                            diag = await save_diagnostic_bundle(page, job_dir, "tiktok", "auth_required", auth_reason)
                            return UploadResult(
                                status="PAUSED_AUTH_REQUIRED",
                                message=auth_reason,
                                diagnostic_dir=str(diag),
                            )

                        step = "select_file"
                        await file_input.wait_for(state="attached", timeout=20000)
                        await file_input.set_input_files(str(video_path))
                        await page.locator(selectors["caption_editor"]).first.wait_for(state="visible", timeout=30000)

                        step = "fill_caption"
                        await human_type(page, selectors["caption_editor"], caption)

                        if visibility == "private" and "visibility_private_option" in selectors:
                            try:
                                await human_move_and_click(page, selectors["visibility_select"], timeout_ms=5000)
                                await human_move_and_click(page, selectors["visibility_private_option"], timeout_ms=5000)
                            except Exception:
                                pass

                        if metadata.get("ai_disclosure", True):
                            try:
                                await human_move_and_click(page, selectors["show_more_toggle"], timeout_ms=5000)
                                await human_move_and_click(page, selectors["ai_generated_switch"], timeout_ms=5000)
                            except Exception:
                                pass

                        await _wait_until_enabled(page, selectors["post_button"], timeout_ms=60000)
                        step = "submit_post"
                        await human_move_and_click(page, selectors["post_button"], timeout_ms=15000)
                        try:
                            await human_move_and_click(page, selectors["confirm_modal_post"], timeout_ms=4000)
                        except Exception:
                            pass

                        await asyncio.sleep(6.0)
                        await page.screenshot(path=str(job_dir / "tt_upload_confirm.png"))
                        return UploadResult(
                            status="COMPLETED",
                            url=page.url,
                            message="Uploaded to TikTok Studio.",
                        )
                    except Exception as exc:
                        diag = await save_diagnostic_bundle(page, job_dir, "tiktok", step, str(exc))
                        status = "UPLOAD_SUBMITTED_UNVERIFIED" if step == "submit_post" else "FAILED_RETRYABLE"
                        return UploadResult(
                            status=status,
                            message=f"TikTok upload interrupted at '{step}': {exc}",
                            diagnostic_dir=str(diag),
                        )
            except Exception as exc:
                diag = await save_diagnostic_bundle(None, job_dir, "tiktok", step, str(exc))
                return UploadResult(
                    status="FAILED_RETRYABLE",
                    message=f"TikTok upload session failed at '{step}': {exc}",
                    diagnostic_dir=str(diag),
                )
