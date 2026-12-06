from __future__ import annotations

import shutil
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]

FORMAT_PRESETS: dict[str, dict[str, Any]] = {
    "9:16_shorts": {
        "label": "9:16 Vertical (Shorts & TikTok)",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "max_duration": 58.0,
        "aspect": "9:16",
    },
    "16:9_long": {
        "label": "16:9 Horizontal (YouTube Long)",
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "max_duration": 600.0,
        "aspect": "16:9",
    },
}


def resolve_ffmpeg_exe() -> str:
    """Return system ffmpeg or bundled imageio-ffmpeg binary."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError(
            "FFmpeg executable not found on PATH and imageio-ffmpeg could not provide one."
        ) from exc


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8000)

    # 9Router Gateway
    router9_base_url: str = Field(default="http://localhost:20128")
    router9_key_ideator: str = Field(default="key_ideator")
    router9_key_writer: str = Field(default="key_writer")
    router9_key_reviewer: str = Field(default="key_reviewer")
    router9_model: str = Field(default="gpt-4o-mini")
    allow_local_fallback_llm: bool = Field(default=True)

    # Daily Quota & Budget
    daily_token_limit: int = Field(default=500_000)
    daily_video_limit_per_channel: int = Field(default=6)
    max_script_revisions: int = Field(default=2)

    # Hardware & Disk Safeguards
    max_concurrent_browsers: int = Field(default=1)
    max_concurrent_ffmpeg: int = Field(default=1)
    workspace_max_gb: float = Field(default=3.0)
    retention_hours: int = Field(default=24)
    browser_channel: str = Field(default="chrome")
    chrome_cdp_url: str = Field(default="")
    browser_disk_cache_bytes: int = Field(default=52_428_800)  # 50 MB
    default_voice: str = Field(default="vi-VN-HoaiMyNeural")

    # Paths
    db_path: Path = Field(default=PROJECT_ROOT / "autoflow.db")
    workspace_dir: Path = Field(default=PROJECT_ROOT / "media_workspace")
    profiles_dir: Path = Field(default=PROJECT_ROOT / "browser_profiles")
    music_dir: Path = Field(default=PROJECT_ROOT / "assets" / "music")

    def ensure_directories(self) -> None:
        (self.workspace_dir / "jobs").mkdir(parents=True, exist_ok=True)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.music_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
