from __future__ import annotations

import asyncio
import json
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import FORMAT_PRESETS, get_settings, resolve_ffmpeg_exe
from .database import SessionLocal, get_db, init_db
from .media.cleanup import dir_size_bytes, enforce_workspace_retention
from .models import Channel, JobEventLog, SceneShot, SwarmAccount, VideoJob
from .orchestrator.engine import (
    BROADCASTER,
    PIPELINE_STAGES,
    log_job_event,
    regenerate_single_scene,
    run_job_pipeline,
    startup_recovery_sweep,
)
from .quota.ledger import DailyBudgetLedger
from .router9.client import Router9Client
from .swarm.pool import ProfileLockError, ProfileMutexManager, SwarmDispatcher
from .uploader.adapters.youtube import _launch_persistent_context

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())


_ACTIVE_TASKS: dict[str, asyncio.Task[Any]] = {}
_SCHEDULER = AsyncIOScheduler()


def _seed_defaults(db: Session) -> None:
    settings = get_settings()
    if db.scalar(select(func.count(Channel.id))) == 0:
        shared_profile = str(settings.profiles_dir / "chrome_shared")
        db.add_all(
            [
                Channel(
                    id="yt_shorts_01",
                    name="AI Tech Shorts VN",
                    platform="youtube",
                    niche="Công nghệ & Mẹo AI thực chiến",
                    format_preset="9:16_shorts",
                    voice=settings.default_voice,
                    profile_dir=shared_profile,
                    require_manual_approval=True,
                    ai_disclosure_default=True,
                    visibility="private",
                ),
                Channel(
                    id="tiktok_acc_01",
                    name="AutoFlow TikTok Daily",
                    platform="tiktok",
                    niche="Thủ thuật AI & Tự động hóa",
                    format_preset="9:16_shorts",
                    voice=settings.default_voice,
                    profile_dir=shared_profile,
                    require_manual_approval=True,
                    ai_disclosure_default=True,
                    visibility="private",
                ),
            ]
        )

    if db.scalar(select(func.count(SwarmAccount.id))) == 0:
        db.add_all(
            [
                SwarmAccount(
                    id="swarm_pixverse_01",
                    name="PixVerse Account #1",
                    provider="pixverse",
                    capability="i2v",
                    weight=2,
                    daily_credit_limit=60,
                    status="ACTIVE",
                    profile_dir=str(settings.profiles_dir / "ai_pixverse_01"),
                ),
                SwarmAccount(
                    id="swarm_flow_01",
                    name="Google Flow Account #1",
                    provider="google_flow",
                    capability="i2v",
                    weight=2,
                    daily_credit_limit=50,
                    status="ACTIVE",
                    profile_dir=str(settings.profiles_dir / "ai_flow_01"),
                ),
                SwarmAccount(
                    id="swarm_local_kb",
                    name="Local KenBurns Fallback",
                    provider="local_kenburns",
                    capability="i2v",
                    weight=1,
                    daily_credit_limit=9999,
                    status="ACTIVE",
                ),
            ]
        )
    db.commit()


def _scheduled_maintenance() -> None:
    with SessionLocal() as db:
        SwarmDispatcher(db).refresh_cooldowns()
        enforce_workspace_retention(db)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    init_db()
    with SessionLocal() as db:
        _seed_defaults(db)
        startup_recovery_sweep(db)

    if not _SCHEDULER.running:
        _SCHEDULER.add_job(_scheduled_maintenance, "interval", minutes=15, id="maintenance", replace_existing=True)
        _SCHEDULER.start()
    yield
    if _SCHEDULER.running:
        _SCHEDULER.shutdown(wait=False)
    for task in list(_ACTIVE_TASKS.values()):
        task.cancel()


app = FastAPI(title="AI Video AutoFlow Control Plane", version="2.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_settings = get_settings()
app.mount("/media", StaticFiles(directory=str(_settings.workspace_dir)), name="media")


# --- Schemas ---
class ChannelCreate(BaseModel):
    id: str
    name: str
    platform: str = "youtube"
    niche: str = "AI & Automation"
    format_preset: str = "9:16_shorts"
    voice: str = "vi-VN-HoaiMyNeural"
    require_manual_approval: bool = True
    ai_disclosure_default: bool = True
    visibility: str = "private"
    daily_video_limit: int = 6
    jitter_minutes: int = 15


class JobCreate(BaseModel):
    channel_id: str
    topic_seed: str
    visual_mode: str = "image_motion"
    dry_run_upload: bool = True
    start_immediately: bool = True


class SceneRegenerateRequest(BaseModel):
    narration: str | None = None
    visual_prompt: str | None = None


class RevisionRequest(BaseModel):
    feedback: str = "Cần cải thiện Hook 3 giây đầu hấp dẫn hơn."


class SwarmAccountCreate(BaseModel):
    id: str
    name: str
    provider: str
    capability: str = "i2v"
    weight: int = 1
    daily_credit_limit: int = 50


class QuotaUpdateRequest(BaseModel):
    daily_token_limit: int | None = None
    daily_video_limit_per_channel: int | None = None


# --- Helpers ---
def _schedule_job_task(job_id: str) -> None:
    existing = _ACTIVE_TASKS.get(job_id)
    if existing and not existing.done():
        return

    async def _runner() -> None:
        try:
            await run_job_pipeline(job_id)
        finally:
            _ACTIVE_TASKS.pop(job_id, None)

    _ACTIVE_TASKS[job_id] = asyncio.create_task(_runner())


def _serialize_job(job: VideoJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "channel_id": job.channel_id,
        "topic_seed": job.topic_seed,
        "title": job.title,
        "status": job.status,
        "current_stage": job.current_stage,
        "visual_mode": job.visual_mode,
        "format_preset": job.format_preset,
        "music_mood": job.music_mood,
        "revision_count": job.revision_count,
        "dry_run_upload": job.dry_run_upload,
        "script_json": job.script_json,
        "tokens_used": job.tokens_used,
        "credits_used": job.credits_used,
        "output_video_url": f"/media/jobs/{job.id}/output_final.mp4" if job.output_video_path else None,
        "thumbnail_url": f"/media/jobs/{job.id}/thumbnail.jpg" if job.thumbnail_path else None,
        "published_urls": job.published_urls,
        "diagnostic_bundle_dir": job.diagnostic_bundle_dir,
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


# --- Health & Dashboard Telemetry ---
@app.get("/api/health")
def health_check() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "ffmpeg": resolve_ffmpeg_exe(),
        "workspace_used_mb": round(dir_size_bytes(settings.workspace_dir) / (1024 * 1024), 2),
        "workspace_limit_mb": round(settings.workspace_max_gb * 1024, 1),
        "max_concurrent_browsers": settings.max_concurrent_browsers,
        "max_concurrent_ffmpeg": settings.max_concurrent_ffmpeg,
    }


@app.get("/api/router9/telemetry")
async def get_router9_telemetry() -> dict[str, Any]:
    return await Router9Client().probe_telemetry()


@app.get("/api/dashboard/summary")
async def dashboard_summary(db: Session = Depends(get_db)) -> dict[str, Any]:
    settings = get_settings()
    jobs = db.scalars(select(VideoJob).order_by(VideoJob.created_at.desc())).all()
    accounts = db.scalars(select(SwarmAccount)).all()
    channels = db.scalars(select(Channel)).all()
    ledger = DailyBudgetLedger(db).get_daily_summary(
        settings.daily_token_limit,
        settings.daily_video_limit_per_channel * max(1, len(channels)),
    )

    stage_counts = {s: 0 for s in PIPELINE_STAGES}
    status_counts: dict[str, int] = {}
    for j in jobs:
        stage_counts[j.current_stage] = stage_counts.get(j.current_stage, 0) + 1
        status_counts[j.status] = status_counts.get(j.status, 0) + 1

    # Stage funnel metrics based on JobEventLog duration & stage completion
    events = db.scalars(select(JobEventLog).order_by(JobEventLog.id.desc()).limit(80)).all()
    avg_ms: dict[str, list[int]] = {s: [] for s in PIPELINE_STAGES}
    tokens_by_stage: dict[str, int] = {s: 0 for s in PIPELINE_STAGES}
    for ev in events:
        if ev.stage in avg_ms and ev.duration_ms > 0:
            avg_ms[ev.stage].append(ev.duration_ms)
        if ev.stage in tokens_by_stage:
            tokens_by_stage[ev.stage] += ev.tokens_delta

    stage_metrics = [
        {
            "stage": s,
            "active_jobs": stage_counts.get(s, 0),
            "avg_duration_ms": int(sum(avg_ms[s]) / len(avg_ms[s])) if avg_ms[s] else 0,
            "tokens_used": tokens_by_stage.get(s, 0),
        }
        for s in PIPELINE_STAGES
    ]

    router9 = await Router9Client(settings).probe_telemetry()

    return {
        "total_jobs": len(jobs),
        "status_counts": status_counts,
        "stage_metrics": stage_metrics,
        "budget": ledger,
        "router9": router9,
        "active_tasks": len(_ACTIVE_TASKS),
        "workspace_used_mb": round(dir_size_bytes(settings.workspace_dir) / (1024 * 1024), 2),
        "workspace_limit_mb": round(settings.workspace_max_gb * 1024, 1),
        "swarm_active": sum(1 for a in accounts if a.status == "ACTIVE"),
        "swarm_cooldown": sum(1 for a in accounts if a.status == "COOLDOWN"),
        "recent_events": [
            {
                "id": e.id,
                "job_id": e.job_id,
                "stage": e.stage,
                "level": e.level,
                "message": e.message,
                "tokens_delta": e.tokens_delta,
                "duration_ms": e.duration_ms,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in events[:30]
        ],
    }


@app.get("/api/events/stream")
async def sse_events():
    queue = BROADCASTER.subscribe()

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            BROADCASTER.unsubscribe(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# --- Channels & Profiles ---
@app.get("/api/channels")
def list_channels(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(Channel).order_by(Channel.created_at.asc())).all()
    return [
        {
            "id": c.id,
            "name": c.name,
            "platform": c.platform,
            "niche": c.niche,
            "format_preset": c.format_preset,
            "voice": c.voice,
            "profile_dir": c.profile_dir,
            "require_manual_approval": c.require_manual_approval,
            "ai_disclosure_default": c.ai_disclosure_default,
            "visibility": c.visibility,
            "daily_video_limit": c.daily_video_limit,
            "jitter_minutes": c.jitter_minutes,
            "is_profile_locked": c.is_profile_locked,
            "locked_by": c.locked_by,
        }
        for c in rows
    ]


@app.post("/api/channels")
def create_channel(body: ChannelCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    if db.get(Channel, body.id):
        raise HTTPException(status_code=409, detail="Channel ID already exists.")
    if body.format_preset not in FORMAT_PRESETS:
        raise HTTPException(status_code=400, detail="Unsupported format_preset.")
    settings = get_settings()
    ch = Channel(
        id=body.id,
        name=body.name,
        platform=body.platform,
        niche=body.niche,
        format_preset=body.format_preset,
        voice=body.voice,
        profile_dir=str(settings.profiles_dir / body.id),
        require_manual_approval=body.require_manual_approval,
        ai_disclosure_default=body.ai_disclosure_default,
        visibility=body.visibility,
        daily_video_limit=body.daily_video_limit,
        jitter_minutes=body.jitter_minutes,
    )
    db.add(ch)
    db.commit()
    return {"id": ch.id, "status": "created"}


@app.post("/api/channels/{channel_id}/open-login")
async def open_login_browser(channel_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    channel = db.get(Channel, channel_id)
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found.")
    mutex = ProfileMutexManager(db)
    try:
        profile_dir = mutex.acquire(channel_id, "manual_login_ui")
    except ProfileLockError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    async def _open_browser_task() -> None:
        from playwright.async_api import async_playwright

        target_url = "https://studio.youtube.com" if channel.platform != "tiktok" else "https://www.tiktok.com/tiktokstudio"
        try:
            async with async_playwright() as p:
                ctx = await _launch_persistent_context(p, profile_dir)
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
                # Keep browser open until the user closes the window
                while len(ctx.pages) > 0:
                    await asyncio.sleep(1.0)
                await ctx.close()
        finally:
            with SessionLocal() as inner_db:
                ProfileMutexManager(inner_db).release(channel_id)

    asyncio.create_task(_open_browser_task())
    return {"status": "opened", "channel_id": channel_id, "profile_dir": str(profile_dir)}


# --- Jobs ---
@app.get("/api/jobs")
def list_jobs(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    jobs = db.scalars(select(VideoJob).order_by(VideoJob.created_at.desc())).all()
    return [_serialize_job(j) for j in jobs]


@app.get("/api/jobs/{job_id}")
def get_job_detail(job_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(VideoJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    data = _serialize_job(job)
    data["shots"] = [
        {
            "id": s.id,
            "scene_id": s.scene_id,
            "shot_id": s.shot_id,
            "shot_order": s.shot_order,
            "is_scene_cut": s.is_scene_cut,
            "duration": s.duration,
            "status": s.status,
            "provider_used": s.provider_used,
            "account_id": s.account_id,
            "external_task_id": s.external_task_id,
        }
        for s in job.shots
    ]
    data["events"] = [
        {
            "id": e.id,
            "stage": e.stage,
            "level": e.level,
            "message": e.message,
            "tokens_delta": e.tokens_delta,
            "duration_ms": e.duration_ms,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in job.events
    ]
    return data


@app.post("/api/jobs")
async def create_job(body: JobCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    channel = db.get(Channel, body.channel_id)
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found.")
    job_id = f"job_{uuid.uuid4().hex[:10]}"
    job = VideoJob(
        id=job_id,
        channel_id=channel.id,
        topic_seed=body.topic_seed,
        status="QUEUED",
        current_stage="STAGE_1_IDEATION",
        visual_mode=body.visual_mode,
        format_preset=channel.format_preset,
        dry_run_upload=body.dry_run_upload,
    )
    db.add(job)
    db.commit()
    log_job_event(db, job, "STAGE_1_IDEATION", f"Job created for '{body.topic_seed}'.")
    if body.start_immediately:
        _schedule_job_task(job_id)
    return _serialize_job(job)


@app.post("/api/jobs/{job_id}/approve")
def approve_job(job_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(VideoJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job.status != "WAITING_APPROVAL":
        raise HTTPException(status_code=400, detail=f"Job is {job.status}, not WAITING_APPROVAL.")
    job.status = "QUEUED"
    job.current_stage = "STAGE_4_VOICE_SUB"
    db.commit()
    log_job_event(db, job, "STAGE_3_CRITIQUE_SEO", "Script approved by operator; continuing to Stage 4.")
    _schedule_job_task(job_id)
    return _serialize_job(job)


@app.post("/api/jobs/{job_id}/request-revision")
def request_job_revision(job_id: str, body: RevisionRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(VideoJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    settings = get_settings()
    if job.revision_count >= settings.max_script_revisions:
        raise HTTPException(status_code=400, detail="Max script revisions reached.")
    job.revision_count += 1
    job.current_stage = "STAGE_2_SCRIPT"
    job.status = "QUEUED"
    db.commit()
    log_job_event(db, job, "STAGE_3_CRITIQUE_SEO", f"Manual revision requested: {body.feedback}")
    _schedule_job_task(job_id)
    return _serialize_job(job)


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(VideoJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job.status in ("COMPLETED", "CANCELLED"):
        raise HTTPException(status_code=400, detail=f"Cannot resume job in status {job.status}.")
    if job.status != "UPLOAD_SUBMITTED_UNVERIFIED":
        job.status = "QUEUED"
    db.commit()
    log_job_event(db, job, job.current_stage, "Job manually resumed from dashboard.")
    _schedule_job_task(job_id)
    return _serialize_job(job)


@app.post("/api/jobs/{job_id}/scenes/{scene_id}/regenerate")
async def regenerate_scene_endpoint(
    job_id: str,
    scene_id: int,
    body: SceneRegenerateRequest,
) -> dict[str, Any]:
    async def _task() -> None:
        await regenerate_single_scene(
            job_id=job_id,
            scene_id=scene_id,
            new_narration=body.narration,
            new_visual_prompt=body.visual_prompt,
        )

    _ACTIVE_TASKS[job_id] = asyncio.create_task(_task())
    return {"status": "queued", "job_id": job_id, "scene_id": scene_id}


# --- Swarm & Quota ---
@app.get("/api/swarm/accounts")
def list_swarm_accounts(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    SwarmDispatcher(db).refresh_cooldowns()
    rows = db.scalars(select(SwarmAccount).order_by(SwarmAccount.id)).all()
    return [
        {
            "id": a.id,
            "name": a.name,
            "provider": a.provider,
            "capability": a.capability,
            "weight": a.weight,
            "daily_credit_limit": a.daily_credit_limit,
            "credits_used_today": a.credits_used_today,
            "status": a.status,
            "cooldown_until": a.cooldown_until.isoformat() if a.cooldown_until else None,
        }
        for a in rows
    ]


@app.post("/api/swarm/accounts")
def create_swarm_account(body: SwarmAccountCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    if db.get(SwarmAccount, body.id):
        raise HTTPException(status_code=409, detail="Swarm account already exists.")
    acc = SwarmAccount(
        id=body.id,
        name=body.name,
        provider=body.provider,
        capability=body.capability,
        weight=body.weight,
        daily_credit_limit=body.daily_credit_limit,
        status="ACTIVE",
    )
    db.add(acc)
    db.commit()
    return {"id": acc.id, "status": "created"}


@app.post("/api/swarm/accounts/{account_id}/reset")
def reset_swarm_account(account_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    acc = db.get(SwarmAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Swarm account not found.")
    acc.status = "ACTIVE"
    acc.cooldown_until = None
    acc.credits_used_today = 0
    db.commit()
    return {"id": acc.id, "status": acc.status}


@app.post("/api/quota/settings")
def update_quota_settings(body: QuotaUpdateRequest) -> dict[str, Any]:
    settings = get_settings()
    if body.daily_token_limit is not None and body.daily_token_limit > 0:
        settings.daily_token_limit = body.daily_token_limit
    if body.daily_video_limit_per_channel is not None and body.daily_video_limit_per_channel > 0:
        settings.daily_video_limit_per_channel = body.daily_video_limit_per_channel
    return {
        "daily_token_limit": settings.daily_token_limit,
        "daily_video_limit_per_channel": settings.daily_video_limit_per_channel,
    }


@app.post("/api/maintenance/cleanup")
def run_cleanup(db: Session = Depends(get_db)) -> dict[str, Any]:
    return enforce_workspace_retention(db)


@app.get("/api/diagnostics/{job_id}")
def get_job_diagnostics(job_id: str) -> dict[str, Any]:
    diag_dir = get_settings().workspace_dir / "jobs" / job_id / "diagnostics"
    if not diag_dir.exists():
        return {"files": []}
    files = []
    for p in sorted(diag_dir.iterdir()):
        if p.is_file():
            item: dict[str, Any] = {
                "name": p.name,
                "url": f"/media/jobs/{job_id}/diagnostics/{p.name}",
                "size_kb": round(p.stat().st_size / 1024, 1),
            }
            if p.suffix == ".json":
                try:
                    item["content"] = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    pass
            files.append(item)
    return {"files": files}
