from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import VideoJob


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def cleanup_job_intermediates(job_dir: Path) -> int:
    """Delete intermediate clips and scene audio chunks while keeping output_final.mp4 & thumbnail.jpg."""
    freed = 0
    for sub in ("clips", "audio"):
        target = job_dir / sub
        if target.exists():
            freed += dir_size_bytes(target)
            shutil.rmtree(target, ignore_errors=True)
    return freed


def enforce_workspace_retention(db: Session) -> dict[str, Any]:
    """Purge intermediate files on completed jobs past retention or when workspace exceeds WORKSPACE_MAX_GB."""
    settings = get_settings()
    jobs_root = settings.workspace_dir / "jobs"
    jobs_root.mkdir(parents=True, exist_ok=True)

    cutoff = datetime.now(timezone.utc) - timedelta(hours=settings.retention_hours)
    freed_bytes = 0
    cleaned_jobs = 0

    completed_jobs = db.scalars(
        select(VideoJob)
        .where(VideoJob.status == "COMPLETED")
        .order_by(VideoJob.updated_at.asc())
    ).all()

    for job in completed_jobs:
        updated = job.updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if updated <= cutoff:
            freed = cleanup_job_intermediates(jobs_root / job.id)
            if freed > 0:
                freed_bytes += freed
                cleaned_jobs += 1

    max_bytes = int(settings.workspace_max_gb * (1024**3))
    current_bytes = dir_size_bytes(settings.workspace_dir)

    if current_bytes > max_bytes:
        for job in completed_jobs:
            if current_bytes <= max_bytes:
                break
            jdir = jobs_root / job.id
            freed = cleanup_job_intermediates(jdir)
            if freed > 0:
                freed_bytes += freed
                current_bytes -= freed
                cleaned_jobs += 1

    return {
        "cleaned_jobs": cleaned_jobs,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
        "workspace_used_mb": round(dir_size_bytes(settings.workspace_dir) / (1024 * 1024), 2),
        "workspace_limit_mb": round(max_bytes / (1024 * 1024), 2),
    }
