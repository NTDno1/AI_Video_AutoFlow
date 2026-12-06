from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import BudgetLedgerEntry


def current_day_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


@dataclass
class TokenBucket:
    capacity: float
    refill_per_sec: float
    tokens: float
    last_refill: float

    def try_consume(self, amount: float = 1.0) -> bool:
        now = time.monotonic()
        elapsed = max(0.0, now - self.last_refill)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_per_sec)
        self.last_refill = now
        if self.tokens >= amount:
            self.tokens -= amount
            return True
        return False


class TokenBucketLimiter:
    """Short-term RPM / concurrency rate limiter per scope."""

    def __init__(self, rpm: float = 30.0, burst: float = 10.0) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, TokenBucket] = {}
        self._rpm = rpm
        self._burst = burst

    def allow(self, scope: str = "global", cost: float = 1.0) -> bool:
        with self._lock:
            bucket = self._buckets.get(scope)
            if bucket is None:
                bucket = TokenBucket(
                    capacity=self._burst,
                    refill_per_sec=self._rpm / 60.0,
                    tokens=self._burst,
                    last_refill=time.monotonic(),
                )
                self._buckets[scope] = bucket
            return bucket.try_consume(cost)


class DailyBudgetLedger:
    """Two-phase daily quota ledger (Reserve -> Commit / Refund) in SQLite."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_used_and_reserved(
        self,
        resource_type: str,
        scope_key: str = "global",
        day_key: str | None = None,
    ) -> tuple[int, int]:
        dk = day_key or current_day_key()
        stmt = select(
            func.coalesce(func.sum(BudgetLedgerEntry.committed_amount), 0),
            func.coalesce(
                func.sum(BudgetLedgerEntry.reserved_amount),
                0,
            ),
        ).where(
            BudgetLedgerEntry.day_key == dk,
            BudgetLedgerEntry.resource_type == resource_type,
            BudgetLedgerEntry.scope_key == scope_key,
            BudgetLedgerEntry.status.in_(["RESERVED", "COMMITTED"]),
        )
        committed, reserved_total = self.db.execute(stmt).one()

        active_reserved_stmt = select(
            func.coalesce(func.sum(BudgetLedgerEntry.reserved_amount), 0)
        ).where(
            BudgetLedgerEntry.day_key == dk,
            BudgetLedgerEntry.resource_type == resource_type,
            BudgetLedgerEntry.scope_key == scope_key,
            BudgetLedgerEntry.status == "RESERVED",
        )
        active_reserved = self.db.execute(active_reserved_stmt).scalar_one()
        return int(committed or 0), int(active_reserved or 0)

    def reserve(
        self,
        resource_type: str,
        amount: int,
        daily_limit: int,
        scope_key: str = "global",
        job_id: str | None = None,
    ) -> BudgetLedgerEntry | None:
        if amount <= 0:
            amount = 1
        committed, active_reserved = self.get_used_and_reserved(resource_type, scope_key)
        if committed + active_reserved + amount > daily_limit:
            return None

        entry = BudgetLedgerEntry(
            day_key=current_day_key(),
            resource_type=resource_type,
            scope_key=scope_key,
            job_id=job_id,
            reserved_amount=amount,
            committed_amount=0,
            status="RESERVED",
        )
        self.db.add(entry)
        self.db.flush()
        return entry

    def commit(self, entry_id: int, actual_amount: int) -> BudgetLedgerEntry | None:
        entry = self.db.get(BudgetLedgerEntry, entry_id)
        if not entry:
            return None
        entry.committed_amount = max(0, actual_amount)
        entry.status = "COMMITTED"
        self.db.flush()
        return entry

    def refund(self, entry_id: int) -> BudgetLedgerEntry | None:
        entry = self.db.get(BudgetLedgerEntry, entry_id)
        if not entry:
            return None
        entry.committed_amount = 0
        entry.reserved_amount = 0
        entry.status = "REFUNDED"
        self.db.flush()
        return entry

    def get_daily_summary(
        self,
        daily_token_limit: int,
        daily_video_limit: int = 24,
    ) -> dict[str, dict[str, int]]:
        tok_committed, tok_reserved = self.get_used_and_reserved("llm_tokens", "global")
        vid_committed, vid_reserved = self.get_used_and_reserved("channel_videos", "global")
        cred_committed, cred_reserved = self.get_used_and_reserved("video_credits", "global")
        return {
            "llm_tokens": {
                "limit": daily_token_limit,
                "committed": tok_committed,
                "reserved": tok_reserved,
                "remaining": max(0, daily_token_limit - tok_committed - tok_reserved),
            },
            "channel_videos": {
                "limit": daily_video_limit,
                "committed": vid_committed,
                "reserved": vid_reserved,
                "remaining": max(0, daily_video_limit - vid_committed - vid_reserved),
            },
            "video_credits": {
                "committed": cred_committed,
                "reserved": cred_reserved,
            },
        }
