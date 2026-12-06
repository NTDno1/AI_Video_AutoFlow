from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from sqlalchemy import select

from backend.app.config import get_settings
from backend.app.database import SessionLocal, init_db
from backend.app.main import _seed_defaults
from backend.app.models import Channel, VideoJob
from backend.app.orchestrator.engine import run_job_pipeline, startup_recovery_sweep
from backend.app.uploader.adapters.youtube import close_shared_cdp


def _summarize_job(job: VideoJob, workspace_dir: Path) -> dict:
    video_path = Path(job.output_video_path) if job.output_video_path else None
    job_dir = workspace_dir / "jobs" / job.id
    confirm_shots = sorted(str(p) for p in job_dir.glob("*_confirm.png")) if job_dir.exists() else []
    diag_files: list[str] = []
    if job.diagnostic_bundle_dir and Path(job.diagnostic_bundle_dir).exists():
        diag_files = sorted(str(p) for p in Path(job.diagnostic_bundle_dir).glob("*.png"))
    return {
        "job_id": job.id,
        "channel_id": job.channel_id,
        "status": job.status,
        "current_stage": job.current_stage,
        "output_video_path": job.output_video_path,
        "video_size_kb": round(video_path.stat().st_size / 1024, 1) if video_path and video_path.exists() else 0,
        "published_urls": job.published_urls,
        "error_message": job.error_message,
        "confirm_screenshots": confirm_shots,
        "diagnostic_bundle_dir": job.diagnostic_bundle_dir,
        "screenshots": diag_files,
    }


def _find_reusable_job(db, channel_id: str) -> VideoJob | None:
    jobs = db.scalars(
        select(VideoJob)
        .where(
            VideoJob.channel_id == channel_id,
            VideoJob.current_stage == "STAGE_7_UPLOAD",
            VideoJob.status != "COMPLETED",
        )
        .order_by(VideoJob.created_at.desc())
    ).all()
    for j in jobs:
        if j.output_video_path and Path(j.output_video_path).exists():
            return j
    return None


async def main() -> None:
    get_settings.cache_clear()
    settings = get_settings()
    settings.browser_channel = "chrome"
    init_db()

    shared_profile = str(settings.profiles_dir / "chrome_shared")
    with SessionLocal() as db:
        _seed_defaults(db)
        startup_recovery_sweep(db)
        for ch_id in ("yt_shorts_01", "tiktok_acc_01"):
            ch = db.get(Channel, ch_id)
            if ch:
                ch.require_manual_approval = False
                ch.visibility = "private"
                ch.profile_dir = shared_profile
        db.commit()

        yt_job = _find_reusable_job(db, "yt_shorts_01")
        if yt_job:
            yt_job.status = "QUEUED"
            yt_job.dry_run_upload = False
            yt_job_id = yt_job.id
            yt_reused = True
        else:
            yt_job_id = f"live_yt_{uuid.uuid4().hex[:6]}"
            db.add(
                VideoJob(
                    id=yt_job_id,
                    channel_id="yt_shorts_01",
                    topic_seed="Test AutoFlow YouTube Shorts",
                    status="QUEUED",
                    current_stage="STAGE_1_IDEATION",
                    visual_mode="image_motion",
                    format_preset="9:16_shorts",
                    dry_run_upload=False,
                )
            )
            yt_reused = False

        tt_job = _find_reusable_job(db, "tiktok_acc_01")
        if tt_job:
            tt_job.status = "QUEUED"
            tt_job.dry_run_upload = False
            tt_job_id = tt_job.id
            tt_reused = True
        else:
            tt_job_id = f"live_tt_{uuid.uuid4().hex[:6]}"
            db.add(
                VideoJob(
                    id=tt_job_id,
                    channel_id="tiktok_acc_01",
                    topic_seed="Test AutoFlow TikTok Video",
                    status="QUEUED",
                    current_stage="STAGE_1_IDEATION",
                    visual_mode="image_motion",
                    format_preset="9:16_shorts",
                    dry_run_upload=False,
                )
            )
            tt_reused = False

        db.commit()

    try:
        print(f"[1/2] Running YouTube Live Chrome flow ({yt_job_id}, resumed_stage7={yt_reused})...")
        yt_result = await run_job_pipeline(yt_job_id, force_offline_media=False)

        print(f"[2/2] Running TikTok Live Chrome flow ({tt_job_id}, resumed_stage7={tt_reused})...")
        tt_result = await run_job_pipeline(tt_job_id, force_offline_media=False)

        report = {
            "chrome_cdp_url": settings.chrome_cdp_url or None,
            "profile_dir": shared_profile,
            "youtube": _summarize_job(yt_result, settings.workspace_dir),
            "tiktok": _summarize_job(tt_result, settings.workspace_dir),
        }
        print("=== LIVE_CHROME_TEST_REPORT ===")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        await close_shared_cdp()


if __name__ == "__main__":
    asyncio.run(main())
