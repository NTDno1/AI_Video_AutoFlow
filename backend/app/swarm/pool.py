from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Generator

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Channel, SwarmAccount

_settings = get_settings()

# Hardware safeguards: max 1 headed browser and 1 FFmpeg render at a time
BROWSER_SEMAPHORE = asyncio.Semaphore(_settings.max_concurrent_browsers)
FFMPEG_SEMAPHORE = asyncio.Semaphore(_settings.max_concurrent_ffmpeg)


class ProfileLockError(RuntimeError):
    """Raised when a browser profile directory is already locked by another task or login window."""


class ProfileMutexManager:
    """Coordinates exclusive access per Chrome/Edge persistent profile directory."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def acquire(self, channel_id: str, owner: str) -> Path:
        channel = self.db.get(Channel, channel_id)
        if not channel:
            raise ValueError(f"Channel not found: {channel_id}")

        profile_path = Path(channel.profile_dir)
        profile_path.mkdir(parents=True, exist_ok=True)
        lock_file = profile_path / ".autoflow.lock"

        if channel.is_profile_locked or lock_file.exists():
            holder = channel.locked_by
            if not holder and lock_file.exists():
                holder = lock_file.read_text(encoding="utf-8", errors="ignore").strip()
            raise ProfileLockError(f"Profile '{channel_id}' is currently locked by {holder or 'another process'}")

        channel.is_profile_locked = True
        channel.locked_by = owner
        lock_file.write_text(f"{owner}@{datetime.now(timezone.utc).isoformat()}", encoding="utf-8")
        self.db.commit()
        return profile_path

    def release(self, channel_id: str) -> None:
        channel = self.db.get(Channel, channel_id)
        if channel:
            profile_path = Path(channel.profile_dir)
            lock_file = profile_path / ".autoflow.lock"
            if lock_file.exists():
                lock_file.unlink(missing_ok=True)
            channel.is_profile_locked = False
            channel.locked_by = None
            self.db.commit()

    def release_all_stale(self) -> int:
        channels = self.db.scalars(select(Channel).where(Channel.is_profile_locked.is_(True))).all()
        count = 0
        for ch in channels:
            lock_file = Path(ch.profile_dir) / ".autoflow.lock"
            if lock_file.exists():
                lock_file.unlink(missing_ok=True)
            ch.is_profile_locked = False
            ch.locked_by = None
            count += 1
        if count:
            self.db.commit()
        return count

    @contextmanager
    def lock_scope(self, channel_id: str, owner: str) -> Generator[Path, None, None]:
        path = self.acquire(channel_id, owner)
        try:
            yield path
        finally:
            self.release(channel_id)


class SwarmDispatcher:
    """Weighted round-robin dispatcher for Stage 5 Media accounts & Stage 7 fallback."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def refresh_cooldowns(self) -> int:
        now = datetime.now(timezone.utc)
        accounts = self.db.scalars(
            select(SwarmAccount).where(SwarmAccount.status == "COOLDOWN")
        ).all()
        restored = 0
        for acc in accounts:
            if acc.cooldown_until:
                cu = acc.cooldown_until
                if cu.tzinfo is None:
                    cu = cu.replace(tzinfo=timezone.utc)
                if cu <= now:
                    acc.status = "ACTIVE"
                    acc.cooldown_until = None
                    acc.credits_used_today = 0
                    restored += 1
        if restored:
            self.db.commit()
        return restored

    def select_account(
        self,
        capability: str = "i2v",
        preferred_provider: str | None = None,
        is_scene_cut: bool = True,
        allow_provider_swap: bool = True,
    ) -> SwarmAccount | None:
        self.refresh_cooldowns()

        stmt = select(SwarmAccount).where(
            SwarmAccount.status == "ACTIVE",
            SwarmAccount.capability == capability,
        )
        candidates = [
            acc
            for acc in self.db.scalars(stmt).all()
            if acc.daily_credit_limit <= 0
            or (acc.credits_used_today / acc.daily_credit_limit) < 0.85
        ]
        if not candidates:
            return None

        # Keep visual consistency: within the same continuous scene (not a scene cut),
        # prefer the same provider when available.
        if preferred_provider:
            same_provider = [c for c in candidates if c.provider == preferred_provider]
            if same_provider:
                candidates = same_provider
            elif not is_scene_cut and not allow_provider_swap:
                return None

        # Sort by lowest utilization ratio weighted by configured weight, then oldest last_used_at
        def _score(acc: SwarmAccount) -> tuple[float, float]:
            ratio = (
                acc.credits_used_today / acc.daily_credit_limit
                if acc.daily_credit_limit > 0
                else 0.0
            )
            weighted = ratio / max(1, acc.weight)
            ts = acc.last_used_at.timestamp() if acc.last_used_at else 0.0
            return (weighted, ts)

        selected = min(candidates, key=_score)
        selected.last_used_at = datetime.now(timezone.utc)
        self.db.commit()
        return selected

    def record_usage(self, account_id: str, credits: int = 1) -> SwarmAccount | None:
        acc = self.db.get(SwarmAccount, account_id)
        if not acc:
            return None
        acc.credits_used_today += max(0, credits)
        if acc.daily_credit_limit > 0 and (acc.credits_used_today / acc.daily_credit_limit) >= 0.85:
            acc.status = "COOLDOWN"
            acc.cooldown_until = datetime.now(timezone.utc) + timedelta(hours=12)
        self.db.commit()
        return acc

    def mark_cooldown(self, account_id: str, minutes: int = 60) -> SwarmAccount | None:
        acc = self.db.get(SwarmAccount, account_id)
        if not acc:
            return None
        acc.status = "COOLDOWN"
        acc.cooldown_until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
        self.db.commit()
        return acc
