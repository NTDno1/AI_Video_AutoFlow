from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    platform: Mapped[str] = mapped_column(String(32))  # youtube | tiktok | both
    niche: Mapped[str] = mapped_column(String(256), default="AI & Tech Tips")
    format_preset: Mapped[str] = mapped_column(String(32), default="9:16_shorts")
    voice: Mapped[str] = mapped_column(String(64), default="vi-VN-HoaiMyNeural")
    profile_dir: Mapped[str] = mapped_column(String(256))
    require_manual_approval: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_disclosure_default: Mapped[bool] = mapped_column(Boolean, default=True)
    visibility: Mapped[str] = mapped_column(String(32), default="private")  # private | unlisted | public | schedule
    daily_video_limit: Mapped[int] = mapped_column(Integer, default=6)
    upload_window_cron: Mapped[str] = mapped_column(String(64), default="0 19 * * *")
    jitter_minutes: Mapped[int] = mapped_column(Integer, default=15)
    is_profile_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    jobs: Mapped[list[VideoJob]] = relationship(back_populates="channel")


class SwarmAccount(Base):
    __tablename__ = "swarm_accounts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    provider: Mapped[str] = mapped_column(String(64))  # pixverse | google_flow | pollinations_flux | local_kenburns
    capability: Mapped[str] = mapped_column(String(32), default="i2v")  # t2i | i2v | video
    weight: Mapped[int] = mapped_column(Integer, default=1)
    daily_credit_limit: Mapped[int] = mapped_column(Integer, default=60)
    credits_used_today: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")  # ACTIVE | COOLDOWN | DISABLED
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    profile_dir: Mapped[str | None] = mapped_column(String(256), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class VideoJob(Base):
    __tablename__ = "video_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id"), index=True)
    topic_seed: Mapped[str] = mapped_column(String(256))
    title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="QUEUED", index=True)
    current_stage: Mapped[str] = mapped_column(String(32), default="STAGE_1_IDEATION")
    visual_mode: Mapped[str] = mapped_column(String(32), default="image_motion")  # image_motion | full_video
    format_preset: Mapped[str] = mapped_column(String(32), default="9:16_shorts")
    music_mood: Mapped[str] = mapped_column(String(64), default="upbeat_tech")
    revision_count: Mapped[int] = mapped_column(Integer, default=0)
    dry_run_upload: Mapped[bool] = mapped_column(Boolean, default=False)

    script_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    credits_used: Mapped[int] = mapped_column(Integer, default=0)
    output_video_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    thumbnail_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    published_urls: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    diagnostic_bundle_dir: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    channel: Mapped[Channel] = relationship(back_populates="jobs")
    shots: Mapped[list[SceneShot]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="SceneShot.shot_order"
    )
    events: Mapped[list[JobEventLog]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="JobEventLog.id"
    )


class SceneShot(Base):
    __tablename__ = "scene_shots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("video_jobs.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[int] = mapped_column(Integer)
    shot_id: Mapped[str] = mapped_column(String(32))
    shot_order: Mapped[int] = mapped_column(Integer)
    is_scene_cut: Mapped[bool] = mapped_column(Boolean, default=True)

    narration: Mapped[str] = mapped_column(Text, default="")
    visual_prompt: Mapped[str] = mapped_column(Text, default="")
    motion_prompt: Mapped[str] = mapped_column(Text, default="")
    duration: Mapped[float] = mapped_column(Float, default=4.0)

    status: Mapped[str] = mapped_column(String(32), default="PENDING")  # PENDING | KEYFRAME_READY | SUBMITTED | DONE | FAILED
    provider_used: Mapped[str | None] = mapped_column(String(64), nullable=True)
    account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    keyframe_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_frame_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    clip_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    job: Mapped[VideoJob] = relationship(back_populates="shots")


class BudgetLedgerEntry(Base):
    __tablename__ = "budget_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day_key: Mapped[str] = mapped_column(String(16), index=True)  # YYYY-MM-DD (UTC)
    resource_type: Mapped[str] = mapped_column(String(32), index=True)  # llm_tokens | video_credits | channel_videos
    scope_key: Mapped[str] = mapped_column(String(64), default="global", index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    reserved_amount: Mapped[int] = mapped_column(Integer, default=0)
    committed_amount: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default="RESERVED")  # RESERVED | COMMITTED | REFUNDED
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TopicHistory(Base):
    __tablename__ = "topic_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[str] = mapped_column(String(64), index=True)
    normalized_title: Mapped[str] = mapped_column(String(256), index=True)
    raw_title: Mapped[str] = mapped_column(String(256))
    job_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class JobEventLog(Base):
    __tablename__ = "job_event_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("video_jobs.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    level: Mapped[str] = mapped_column(String(16), default="INFO")
    message: Mapped[str] = mapped_column(Text)
    tokens_delta: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[VideoJob] = relationship(back_populates="events")
