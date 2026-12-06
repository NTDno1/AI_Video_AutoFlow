from __future__ import annotations

import asyncio
import json
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents.script_agents import CritiqueSEOAgent, IdeatorAgent, ScriptwriterAgent
from ..config import get_settings
from ..database import SessionLocal
from ..media.cleanup import enforce_workspace_retention
from ..media.renderer import render_final_video
from ..media.tts_subtitles import generate_voice_and_subtitles
from ..media.visual_gen import run_visual_generation_stage5
from ..models import Channel, JobEventLog, SceneShot, VideoJob
from ..quota.ledger import DailyBudgetLedger, TokenBucketLimiter
from ..router9.client import Router9Client
from ..swarm.pool import ProfileMutexManager, SwarmDispatcher
from ..uploader.adapters.tiktok import upload_to_tiktok_studio
from ..uploader.adapters.youtube import upload_to_youtube_studio

RATE_LIMITER = TokenBucketLimiter(rpm=40.0, burst=12.0)

PIPELINE_STAGES = [
    "STAGE_1_IDEATION",
    "STAGE_2_SCRIPT",
    "STAGE_3_CRITIQUE_SEO",
    "STAGE_4_VOICE_SUB",
    "STAGE_5_VISUAL",
    "STAGE_6_RENDER",
    "STAGE_7_UPLOAD",
]


class EventBroadcaster:
    """In-memory pub/sub fan-out for Admin Dashboard SSE streams."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = {"type": event_type, "payload": payload, "ts": datetime.now(timezone.utc).isoformat()}
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)


BROADCASTER = EventBroadcaster()


def log_job_event(
    db: Session,
    job: VideoJob,
    stage: str,
    message: str,
    level: str = "INFO",
    tokens_delta: int = 0,
    duration_ms: int = 0,
) -> None:
    entry = JobEventLog(
        job_id=job.id,
        stage=stage,
        level=level,
        message=message,
        tokens_delta=tokens_delta,
        duration_ms=duration_ms,
    )
    db.add(entry)
    db.commit()
    BROADCASTER.publish(
        "job_event",
        {
            "job_id": job.id,
            "status": job.status,
            "stage": stage,
            "level": level,
            "message": message,
            "tokens_delta": tokens_delta,
            "duration_ms": duration_ms,
        },
    )


def _touch_job(db: Session, job: VideoJob, status: str | None = None, stage: str | None = None) -> None:
    if status is not None:
        job.status = status
    if stage is not None:
        job.current_stage = stage
    job.heartbeat_at = datetime.now(timezone.utc)
    db.commit()
    BROADCASTER.publish(
        "job_state",
        {
            "job_id": job.id,
            "status": job.status,
            "current_stage": job.current_stage,
            "tokens_used": job.tokens_used,
            "credits_used": job.credits_used,
        },
    )


def startup_recovery_sweep(db: Session, stale_seconds: int = 120) -> dict[str, int]:
    """Recover jobs stuck in RUNNING state after a Windows restart or process crash."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=stale_seconds)
    running_jobs = db.scalars(select(VideoJob).where(VideoJob.status == "RUNNING")).all()

    recovered_retryable = 0
    recovered_unverified = 0
    for job in running_jobs:
        hb = job.heartbeat_at
        if hb is not None and hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
        if hb is None or hb <= cutoff:
            if job.current_stage == "STAGE_7_UPLOAD":
                job.status = "UPLOAD_SUBMITTED_UNVERIFIED"
                recovered_unverified += 1
                msg = "Crash recovery: Stage 7 interrupted; marked UPLOAD_SUBMITTED_UNVERIFIED before retry."
            else:
                job.status = "FAILED_RETRYABLE"
                recovered_retryable += 1
                msg = f"Crash recovery: stale heartbeat at {job.current_stage}; marked FAILED_RETRYABLE."
            db.add(JobEventLog(job_id=job.id, stage=job.current_stage, level="WARN", message=msg))

    mutex = ProfileMutexManager(db)
    unlocked_profiles = mutex.release_all_stale()
    if recovered_retryable or recovered_unverified:
        db.commit()

    return {
        "recovered_retryable": recovered_retryable,
        "recovered_unverified": recovered_unverified,
        "unlocked_profiles": unlocked_profiles,
    }


async def run_job_pipeline(
    job_id: str,
    force_offline_media: bool = False,
    session_factory=SessionLocal,
) -> VideoJob:
    """Execute a VideoJob from its current checkpointed stage through Stage 7."""
    settings = get_settings()
    router = Router9Client(settings)

    with session_factory() as db:
        job = db.get(VideoJob, job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        channel = db.get(Channel, job.channel_id)
        if not channel:
            raise ValueError(f"Channel not found: {job.channel_id}")

        if job.status in ("CANCELLED", "COMPLETED", "FAILED_FATAL"):
            return job

        job_dir = settings.workspace_dir / "jobs" / job.id
        job_dir.mkdir(parents=True, exist_ok=True)
        ledger = DailyBudgetLedger(db)

        try:
            _touch_job(db, job, status="RUNNING")

            # --- STAGE 1 -> 3: Ideation, Scriptwriting, Critique & SEO ---
            if job.current_stage in ("STAGE_1_IDEATION", "STAGE_2_SCRIPT", "STAGE_3_CRITIQUE_SEO"):
                if not RATE_LIMITER.allow("llm", 1.0):
                    await asyncio.sleep(1.2)

                tok_res = ledger.reserve(
                    "llm_tokens",
                    amount=4500,
                    daily_limit=settings.daily_token_limit,
                    scope_key="global",
                    job_id=job.id,
                )
                if tok_res is None:
                    job.scheduled_for = datetime.now(timezone.utc) + timedelta(hours=1)
                    _touch_job(db, job, status="SCHEDULED_NEXT_WINDOW")
                    log_job_event(db, job, job.current_stage, "Daily LLM token budget reached; scheduled next window.", level="WARN")
                    return job

                stage_tokens = 0
                try:
                    # STAGE 1: Ideation
                    idea: dict[str, Any] = {"title": job.title or job.topic_seed, "music_mood": job.music_mood}
                    if job.current_stage == "STAGE_1_IDEATION":
                        t0 = time.perf_counter()
                        ideator = IdeatorAgent(router, db)
                        idea, res1 = await ideator.generate_idea(channel.id, channel.niche, job.topic_seed, job.id)
                        job.title = idea["title"]
                        job.music_mood = idea.get("music_mood", job.music_mood)
                        stage_tokens += res1.tokens_used
                        job.tokens_used += res1.tokens_used
                        _touch_job(db, job, stage="STAGE_2_SCRIPT")
                        log_job_event(
                            db, job, "STAGE_1_IDEATION",
                            f"Idea created ({res1.source}): {job.title}",
                            tokens_delta=res1.tokens_used,
                            duration_ms=int((time.perf_counter() - t0) * 1000),
                        )

                    # STAGE 2 & 3 loop capped at max_script_revisions
                    writer = ScriptwriterAgent(router)
                    reviewer = CritiqueSEOAgent(router)
                    feedback: str | None = None

                    while job.current_stage in ("STAGE_2_SCRIPT", "STAGE_3_CRITIQUE_SEO"):
                        if job.current_stage == "STAGE_2_SCRIPT":
                            t0 = time.perf_counter()
                            script, res2 = await writer.write_script(
                                job_id=job.id,
                                channel_id=channel.id,
                                idea=idea,
                                format_preset=job.format_preset,
                                visual_mode=job.visual_mode,
                                feedback=feedback,
                                revision_count=job.revision_count,
                            )
                            job.script_json = script
                            stage_tokens += res2.tokens_used
                            job.tokens_used += res2.tokens_used
                            _touch_job(db, job, stage="STAGE_3_CRITIQUE_SEO")
                            log_job_event(
                                db, job, "STAGE_2_SCRIPT",
                                f"Script generated ({len(script.get('scenes', []))} scenes).",
                                tokens_delta=res2.tokens_used,
                                duration_ms=int((time.perf_counter() - t0) * 1000),
                            )

                        if job.current_stage == "STAGE_3_CRITIQUE_SEO":
                            t0 = time.perf_counter()
                            review, res3 = await reviewer.review_and_seo(
                                title=job.title or job.topic_seed,
                                script=job.script_json or {},
                                ai_disclosure=channel.ai_disclosure_default,
                            )
                            stage_tokens += res3.tokens_used
                            job.tokens_used += res3.tokens_used

                            script_copy = dict(job.script_json or {})
                            script_copy["metadata"] = {
                                "youtube": review["youtube"],
                                "tiktok": review["tiktok"],
                            }
                            job.script_json = script_copy
                            (job_dir / "script.json").write_text(
                                json.dumps(script_copy, ensure_ascii=False, indent=2),
                                encoding="utf-8",
                            )

                            if not review.get("approved", True):
                                if job.revision_count >= settings.max_script_revisions:
                                    _touch_job(db, job, status="FAILED_FATAL")
                                    job.error_message = f"Exceeded max_script_revisions ({settings.max_script_revisions}): {review.get('feedback')}"
                                    db.commit()
                                    log_job_event(db, job, "STAGE_3_CRITIQUE_SEO", job.error_message, level="ERROR")
                                    return job
                                job.revision_count += 1
                                feedback = str(review.get("feedback", "Cần tối ưu lại kịch bản"))
                                _touch_job(db, job, stage="STAGE_2_SCRIPT")
                                log_job_event(
                                    db, job, "STAGE_3_CRITIQUE_SEO",
                                    f"Returned to Stage 2 (revision {job.revision_count}/{settings.max_script_revisions}): {feedback}",
                                    level="WARN",
                                    tokens_delta=res3.tokens_used,
                                )
                                continue

                            log_job_event(
                                db, job, "STAGE_3_CRITIQUE_SEO",
                                "Critique & SEO passed.",
                                tokens_delta=res3.tokens_used,
                                duration_ms=int((time.perf_counter() - t0) * 1000),
                            )
                            _touch_job(db, job, stage="STAGE_4_VOICE_SUB")
                            if channel.require_manual_approval:
                                _touch_job(db, job, status="WAITING_APPROVAL", stage="STAGE_4_VOICE_SUB")
                                log_job_event(db, job, "STAGE_3_CRITIQUE_SEO", "Paused at WAITING_APPROVAL for human script review.")
                                return job
                            break
                finally:
                    ledger.commit(tok_res.id, stage_tokens)

            # --- STAGE 4: Voice & Subtitles (Audio-First Timing) ---
            if job.current_stage == "STAGE_4_VOICE_SUB":
                t0 = time.perf_counter()
                master_wav, subs_ass, updated_script = await generate_voice_and_subtitles(
                    job_dir=job_dir,
                    script=dict(job.script_json or {}),
                    voice=channel.voice,
                    format_preset=job.format_preset,
                    force_offline_audio=force_offline_media,
                )
                job.script_json = updated_script
                (job_dir / "script.json").write_text(
                    json.dumps(updated_script, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                _touch_job(db, job, stage="STAGE_5_VISUAL")
                log_job_event(
                    db, job, "STAGE_4_VOICE_SUB",
                    f"Audio-First voice & ASS subtitles ready ({master_wav.name}, {subs_ass.name}).",
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )

            # --- STAGE 5: Visual Generation (5A Keyframe -> 5B I2V/Motion) ---
            if job.current_stage == "STAGE_5_VISUAL":
                t0 = time.perf_counter()
                # Pre-flight quota check for full_video mode
                if job.visual_mode == "full_video":
                    dispatcher = SwarmDispatcher(db)
                    if dispatcher.select_account(capability="i2v") is None:
                        job.visual_mode = "image_motion"
                        log_job_event(
                            db, job, "STAGE_5_VISUAL",
                            "No active Swarm I2V quota available pre-flight; job switched to 'image_motion' for visual consistency.",
                            level="WARN",
                        )

                shots, credits_spent = await run_visual_generation_stage5(
                    db=db,
                    job_id=job.id,
                    job_dir=job_dir,
                    script=dict(job.script_json or {}),
                    format_preset=job.format_preset,
                    visual_mode=job.visual_mode,
                    force_offline_visual=force_offline_media,
                )
                job.credits_used += credits_spent
                _touch_job(db, job, stage="STAGE_6_RENDER")
                log_job_event(
                    db, job, "STAGE_5_VISUAL",
                    f"Generated {len(shots)} shots (mode={job.visual_mode}, credits={credits_spent}).",
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )

            # --- STAGE 6: Auto Render (FFmpeg + Look Normalization + Thumbnail) ---
            if job.current_stage == "STAGE_6_RENDER":
                t0 = time.perf_counter()
                shots = list(
                    db.scalars(
                        select(SceneShot).where(SceneShot.job_id == job.id).order_by(SceneShot.shot_order)
                    ).all()
                )
                out_mp4, thumb_jpg = await render_final_video(
                    job_dir=job_dir,
                    shots=shots,
                    master_voice_wav=job_dir / "audio" / "master_voice.wav",
                    subtitles_ass=job_dir / "subtitles.ass",
                    format_preset=job.format_preset,
                    music_mood=job.music_mood,
                )
                job.output_video_path = str(out_mp4)
                job.thumbnail_path = str(thumb_jpg)
                _touch_job(db, job, stage="STAGE_7_UPLOAD")
                log_job_event(
                    db, job, "STAGE_6_RENDER",
                    f"Rendered final MP4 ({out_mp4.stat().st_size // 1024} KB) & thumbnail.",
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )

            # --- STAGE 7: Browser Upload (YouTube / TikTok) ---
            if job.current_stage == "STAGE_7_UPLOAD":
                t0 = time.perf_counter()
                vid_res = ledger.reserve(
                    "channel_videos",
                    amount=1,
                    daily_limit=channel.daily_video_limit,
                    scope_key=channel.id,
                    job_id=job.id,
                )
                if vid_res is None:
                    job.scheduled_for = datetime.now(timezone.utc) + timedelta(hours=6)
                    _touch_job(db, job, status="SCHEDULED_NEXT_WINDOW")
                    log_job_event(db, job, "STAGE_7_UPLOAD", "Channel daily upload limit reached; scheduled next window.", level="WARN")
                    return job

                is_unverified = job.status == "UPLOAD_SUBMITTED_UNVERIFIED"
                video_file = Path(job.output_video_path or (job_dir / "output_final.mp4"))
                meta = (job.script_json or {}).get("metadata") or {}
                platforms = ["youtube", "tiktok"] if channel.platform == "both" else [channel.platform]
                urls: dict[str, str] = dict(job.published_urls or {})

                for plat in platforms:
                    if plat in urls:
                        continue
                    # Upload Jitter for real uploads
                    if not job.dry_run_upload and channel.jitter_minutes > 0:
                        jitter_sec = random.uniform(1.0, min(8.0, float(channel.jitter_minutes)))
                        await asyncio.sleep(jitter_sec)

                    if plat == "youtube":
                        res = await upload_to_youtube_studio(
                            db=db,
                            channel_id=channel.id,
                            job_id=job.id,
                            job_dir=job_dir,
                            video_path=video_file,
                            metadata=meta.get("youtube", {"title": job.title}),
                            visibility=channel.visibility,
                            is_unverified_retry=is_unverified,
                            dry_run=job.dry_run_upload,
                        )
                    else:
                        res = await upload_to_tiktok_studio(
                            db=db,
                            channel_id=channel.id,
                            job_id=job.id,
                            job_dir=job_dir,
                            video_path=video_file,
                            metadata=meta.get("tiktok", {"caption": job.title}),
                            visibility=channel.visibility,
                            is_unverified_retry=is_unverified,
                            dry_run=job.dry_run_upload,
                        )

                    if res.status == "COMPLETED" and res.url:
                        urls[plat] = res.url
                    else:
                        ledger.refund(vid_res.id)
                        job.published_urls = urls
                        if res.diagnostic_dir:
                            job.diagnostic_bundle_dir = res.diagnostic_dir
                        job.error_message = res.message
                        _touch_job(db, job, status=res.status)
                        log_job_event(db, job, "STAGE_7_UPLOAD", res.message, level="WARN")
                        return job

                ledger.commit(vid_res.id, 1)
                job.published_urls = urls
                job.error_message = None
                _touch_job(db, job, status="COMPLETED")
                log_job_event(
                    db, job, "STAGE_7_UPLOAD",
                    f"Published successfully: {urls}",
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )
                enforce_workspace_retention(db)

            return job
        except Exception as exc:
            job.error_message = str(exc)
            _touch_job(db, job, status="FAILED_RETRYABLE")
            log_job_event(db, job, job.current_stage, f"Pipeline error: {exc}", level="ERROR")
            return job


async def regenerate_single_scene(
    job_id: str,
    scene_id: int,
    new_narration: str | None = None,
    new_visual_prompt: str | None = None,
    force_offline_media: bool = False,
    session_factory=SessionLocal,
) -> VideoJob:
    """Update a single scene's narration/prompt and re-run from Stage 4/5/6 without redoing Stage 1-3."""
    settings = get_settings()
    with session_factory() as db:
        job = db.get(VideoJob, job_id)
        if not job or not job.script_json:
            raise ValueError(f"Job or script not found: {job_id}")

        script = json.loads(json.dumps(job.script_json))
        target_found = False
        for sc in script.get("scenes", []):
            if int(sc["scene_id"]) == scene_id:
                if new_narration is not None:
                    sc["narration"] = new_narration
                if new_visual_prompt is not None:
                    sc["visual_prompt"] = new_visual_prompt
                target_found = True
                break
        if not target_found:
            raise ValueError(f"Scene {scene_id} not found in job {job_id}")

        job.script_json = script
        shots = db.scalars(
            select(SceneShot).where(SceneShot.job_id == job_id, SceneShot.scene_id == scene_id)
        ).all()
        for sh in shots:
            if new_narration is not None:
                sh.narration = new_narration
            if new_visual_prompt is not None:
                sh.visual_prompt = new_visual_prompt
            sh.status = "PENDING"
            sh.external_task_id = None

        job.current_stage = "STAGE_4_VOICE_SUB" if new_narration is not None else "STAGE_5_VISUAL"
        job.status = "QUEUED"
        db.commit()
        log_job_event(db, job, job.current_stage, f"Scene {scene_id} queued for targeted regeneration.")

    return await run_job_pipeline(job_id, force_offline_media=force_offline_media, session_factory=session_factory)
