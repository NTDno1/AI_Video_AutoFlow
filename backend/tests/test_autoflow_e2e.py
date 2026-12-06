from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from backend.app.config import get_settings
from backend.app.database import Base, build_engine
from backend.app.models import Channel, SceneShot, SwarmAccount, VideoJob
from backend.app.orchestrator.engine import (
    regenerate_single_scene,
    run_job_pipeline,
    startup_recovery_sweep,
)
from backend.app.quota.ledger import DailyBudgetLedger
from backend.app.swarm.pool import ProfileLockError, ProfileMutexManager, SwarmDispatcher


@pytest.fixture()
def test_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "workspace_dir", tmp_path / "media_workspace")
    monkeypatch.setattr(settings, "profiles_dir", tmp_path / "browser_profiles")
    monkeypatch.setattr(settings, "music_dir", tmp_path / "music")
    settings.ensure_directories()

    engine = build_engine(tmp_path / "test_autoflow.db")
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with SessionFactory() as db:
        db.add(
            Channel(
                id="ch_test_01",
                name="Test Shorts",
                platform="youtube",
                niche="AI Tips",
                format_preset="9:16_shorts",
                profile_dir=str(tmp_path / "browser_profiles" / "ch_test_01"),
                require_manual_approval=True,
                ai_disclosure_default=True,
                daily_video_limit=2,
            )
        )
        db.add_all(
            [
                SwarmAccount(
                    id="acc_pix_1",
                    name="PixVerse 1",
                    provider="pixverse",
                    capability="i2v",
                    weight=2,
                    daily_credit_limit=10,
                    credits_used_today=0,
                    status="ACTIVE",
                ),
                SwarmAccount(
                    id="acc_flow_1",
                    name="Google Flow 1",
                    provider="google_flow",
                    capability="i2v",
                    weight=1,
                    daily_credit_limit=10,
                    credits_used_today=0,
                    status="ACTIVE",
                ),
            ]
        )
        db.commit()

    yield SessionFactory, engine, tmp_path
    engine.dispose()


def test_sqlite_wal_and_crash_recovery(test_db):
    SessionFactory, engine, _ = test_db
    with engine.connect() as conn:
        mode = conn.execute(text("PRAGMA journal_mode;")).scalar_one()
        assert str(mode).lower() == "wal"

    with SessionFactory() as db:
        stale_time = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.add_all(
            [
                VideoJob(
                    id="job_crash_s4",
                    channel_id="ch_test_01",
                    topic_seed="Crash S4",
                    status="RUNNING",
                    current_stage="STAGE_4_VOICE_SUB",
                    heartbeat_at=stale_time,
                ),
                VideoJob(
                    id="job_crash_s7",
                    channel_id="ch_test_01",
                    topic_seed="Crash S7",
                    status="RUNNING",
                    current_stage="STAGE_7_UPLOAD",
                    heartbeat_at=stale_time,
                ),
            ]
        )
        ch = db.get(Channel, "ch_test_01")
        ch.is_profile_locked = True
        ch.locked_by = "crashed_worker"
        db.commit()

        report = startup_recovery_sweep(db, stale_seconds=60)
        assert report["recovered_retryable"] == 1
        assert report["recovered_unverified"] == 1
        assert report["unlocked_profiles"] == 1

        assert db.get(VideoJob, "job_crash_s4").status == "FAILED_RETRYABLE"
        assert db.get(VideoJob, "job_crash_s7").status == "UPLOAD_SUBMITTED_UNVERIFIED"
        assert db.get(Channel, "ch_test_01").is_profile_locked is False


def test_budget_ledger_reserve_commit_refund(test_db):
    SessionFactory, _, _ = test_db
    with SessionFactory() as db:
        ledger = DailyBudgetLedger(db)
        r1 = ledger.reserve("llm_tokens", amount=600, daily_limit=1000, job_id="j1")
        assert r1 is not None
        # Second reservation of 500 would exceed 1000 -> must block
        assert ledger.reserve("llm_tokens", amount=500, daily_limit=1000, job_id="j2") is None
        # Commit only 250 -> frees 350
        ledger.commit(r1.id, actual_amount=250)
        r3 = ledger.reserve("llm_tokens", amount=500, daily_limit=1000, job_id="j3")
        assert r3 is not None
        ledger.refund(r3.id)
        summary = ledger.get_daily_summary(daily_token_limit=1000)
        assert summary["llm_tokens"]["committed"] == 250
        assert summary["llm_tokens"]["remaining"] == 750


def test_swarm_dispatcher_and_profile_mutex(test_db):
    SessionFactory, _, _ = test_db
    with SessionFactory() as db:
        dispatcher = SwarmDispatcher(db)
        first = dispatcher.select_account(capability="i2v", is_scene_cut=True)
        assert first is not None and first.id == "acc_pix_1"

        # Same continuous scene keeps same provider; when provider hits 85% cooldown on scene cut, swaps cleanly
        dispatcher.record_usage("acc_pix_1", credits=9)
        assert db.get(SwarmAccount, "acc_pix_1").status == "COOLDOWN"

        # Continuation shot (is_scene_cut=False) with allow_provider_swap=False refuses swap
        assert dispatcher.select_account(
            capability="i2v", preferred_provider="pixverse", is_scene_cut=False, allow_provider_swap=False
        ) is None

        # Scene cut swaps to Google Flow
        swapped = dispatcher.select_account(
            capability="i2v", preferred_provider="pixverse", is_scene_cut=True, allow_provider_swap=True
        )
        assert swapped is not None and swapped.id == "acc_flow_1"

        mutex = ProfileMutexManager(db)
        with mutex.lock_scope("ch_test_01", "uploader_1"):
            with pytest.raises(ProfileLockError):
                mutex.acquire("ch_test_01", "manual_login")
        # Released cleanly after scope
        path = mutex.acquire("ch_test_01", "manual_login")
        assert path.exists()
        mutex.release("ch_test_01")


@pytest.mark.asyncio
async def test_full_end_to_end_pipeline_with_approval_and_ffmpeg(test_db):
    SessionFactory, _, tmp_path = test_db
    with SessionFactory() as db:
        job = VideoJob(
            id="job_e2e_01",
            channel_id="ch_test_01",
            topic_seed="Tự động hóa video AI trên Windows",
            status="QUEUED",
            current_stage="STAGE_1_IDEATION",
            visual_mode="image_motion",
            format_preset="9:16_shorts",
            dry_run_upload=True,
        )
        db.add(job)
        db.commit()

    # Run Stage 1-3 -> stops at WAITING_APPROVAL
    res_stage3 = await run_job_pipeline("job_e2e_01", force_offline_media=True, session_factory=SessionFactory)
    assert res_stage3.status == "WAITING_APPROVAL"
    assert res_stage3.current_stage == "STAGE_4_VOICE_SUB"
    assert res_stage3.script_json is not None
    assert "style_bible" in res_stage3.script_json

    # Approve and run Stage 4 -> Stage 7 (real FFmpeg render + dry-run upload)
    with SessionFactory() as db:
        j = db.get(VideoJob, "job_e2e_01")
        j.status = "QUEUED"
        db.commit()

    res_done = await run_job_pipeline("job_e2e_01", force_offline_media=True, session_factory=SessionFactory)
    assert res_done.status == "COMPLETED"
    assert res_done.output_video_path is not None
    assert Path(res_done.output_video_path).exists()
    assert Path(res_done.output_video_path).stat().st_size > 10_000
    assert res_done.thumbnail_path is not None and Path(res_done.thumbnail_path).exists()
    assert res_done.published_urls and "youtube" in res_done.published_urls

    # Verify shot-level checkpoints & targeted single-scene regeneration
    with SessionFactory() as db:
        shots = db.query(SceneShot).filter(SceneShot.job_id == "job_e2e_01").all()
        assert len(shots) >= 4
        assert all(s.status == "DONE" and s.external_task_id for s in shots)

    res_regen = await regenerate_single_scene(
        "job_e2e_01",
        scene_id=1,
        new_narration="Hook mới cực nhanh trong 3 giây đầu!",
        force_offline_media=True,
        session_factory=SessionFactory,
    )
    assert res_regen.status == "COMPLETED"
