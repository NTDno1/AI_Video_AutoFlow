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

from backend.app.config import get_settings
from backend.app.database import SessionLocal, init_db
from backend.app.main import _seed_defaults
from backend.app.models import Channel, VideoJob
from backend.app.orchestrator.engine import run_job_pipeline, startup_recovery_sweep


def _summarize_job(job: VideoJob) -> dict:
    video_path = Path(job.output_video_path) if job.output_video_path else None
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
        "diagnostic_bundle_dir": job.diagnostic_bundle_dir,
        "screenshots": diag_files,
    }


async def main() -> None:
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

        yt_job_id = f"live_yt_{uuid.uuid4().hex[:6]}"
        tt_job_id = f"live_tt_{uuid.uuid4().hex[:6]}"

        db.add_all(
            [
                VideoJob(
                    id=yt_job_id,
                    channel_id="yt_shorts_01",
                    topic_seed="Test AutoFlow YouTube Shorts",
                    status="QUEUED",
                    current_stage="STAGE_1_IDEATION",
                    visual_mode="image_motion",
                    format_preset="9:16_shorts",
                    dry_run_upload=False,
                ),
                VideoJob(
                    id=tt_job_id,
                    channel_id="tiktok_acc_01",
                    topic_seed="Test AutoFlow TikTok Video",
                    status="QUEUED",
                    current_stage="STAGE_1_IDEATION",
                    visual_mode="image_motion",
                    format_preset="9:16_shorts",
                    dry_run_upload=False,
                ),
            ]
        )
        db.commit()

    print(f"[1/2] Running YouTube Live Chrome flow ({yt_job_id})...")
    yt_result = await run_job_pipeline(yt_job_id, force_offline_media=False)

    print(f"[2/2] Running TikTok Live Chrome flow ({tt_job_id})...")
    tt_result = await run_job_pipeline(tt_job_id, force_offline_media=False)

    report = {
        "chrome_cdp_url": settings.chrome_cdp_url or None,
        "profile_dir": shared_profile,
        "youtube": _summarize_job(yt_result),
        "tiktok": _summarize_job(tt_result),
    }
    print("=== LIVE_CHROME_TEST_REPORT ===")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
