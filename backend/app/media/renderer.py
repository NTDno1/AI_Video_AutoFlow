from __future__ import annotations

import subprocess
from pathlib import Path

from ..config import FORMAT_PRESETS, get_settings, resolve_ffmpeg_exe
from ..models import SceneShot
from ..swarm.pool import FFMPEG_SEMAPHORE


def _find_mood_music(music_dir: Path, mood: str) -> Path | None:
    if not music_dir.exists():
        return None
    audio_files = [
        p for p in music_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg")
    ]
    if not audio_files:
        return None
    mood_lower = mood.lower()
    for p in audio_files:
        if mood_lower in p.stem.lower():
            return p
    return audio_files[0]


async def render_final_video(
    job_dir: Path,
    shots: list[SceneShot],
    master_voice_wav: Path,
    subtitles_ass: Path,
    format_preset: str,
    music_mood: str = "upbeat_tech",
) -> tuple[Path, Path]:
    """
    Stage 6: Concatenate normalized 30fps clips, apply global color look (bt709 + eq),
    duck background music, burn ASS subtitles (cwd=job_dir), and export +faststart MP4 + thumbnail.
    """
    settings = get_settings()
    ffmpeg = resolve_ffmpeg_exe()
    preset = FORMAT_PRESETS.get(format_preset, FORMAT_PRESETS["9:16_shorts"])
    width, height, fps = preset["width"], preset["height"], preset["fps"]

    clips_dir = job_dir / "clips"
    concat_file = clips_dir / "video_concat.txt"
    valid_clips = [Path(s.clip_path) for s in shots if s.clip_path and Path(s.clip_path).exists()]
    if not valid_clips:
        raise RuntimeError("No shot video clips available to render.")

    concat_file.write_text(
        "\n".join(f"file '{p.name}'" for p in valid_clips) + "\n",
        encoding="utf-8",
    )

    merged_video = job_dir / "merged_visual.mp4"
    output_mp4 = job_dir / "output_final.mp4"
    thumbnail_jpg = job_dir / "thumbnail.jpg"
    music_file = _find_mood_music(settings.music_dir, music_mood)

    async with FFMPEG_SEMAPHORE:
        # 1. Concat all 30fps clips cleanly
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                concat_file.name,
                "-c",
                "copy",
                str(merged_video),
            ],
            cwd=str(clips_dir),
            capture_output=True,
            check=True,
        )

        # 2. Global color look + ASS subtitle burn + Audio mix (with optional mood music ducking)
        # Execute from cwd=job_dir and reference relative subtitles.ass to avoid Windows drive colon escaping bugs
        vf_chain = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
            f"eq=contrast=1.03:saturation=1.05,"
            f"subtitles={subtitles_ass.name}"
        )

        cmd = [ffmpeg, "-y", "-i", merged_video.name, "-i", str(master_voice_wav)]
        if music_file is not None:
            cmd.extend(["-stream_loop", "-1", "-i", str(music_file)])
            cmd.extend(
                [
                    "-filter_complex",
                    f"[0:v]{vf_chain}[v];[2:a]volume=0.14[bgm];[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[a]",
                    "-map",
                    "[v]",
                    "-map",
                    "[a]",
                ]
            )
        else:
            cmd.extend(["-vf", vf_chain, "-map", "0:v:0", "-map", "1:a:0"])

        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-colorspace",
                "bt709",
                "-r",
                str(fps),
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "-shortest",
                output_mp4.name,
            ]
        )

        proc = subprocess.run(cmd, cwd=str(job_dir), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg render failed: {proc.stderr[-600:]}")

        # 3. Extract thumbnail from rendered output
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-ss",
                "0.5",
                "-i",
                output_mp4.name,
                "-frames:v",
                "1",
                "-q:v",
                "2",
                thumbnail_jpg.name,
            ],
            cwd=str(job_dir),
            capture_output=True,
            check=True,
        )

        if merged_video.exists():
            merged_video.unlink(missing_ok=True)

    return output_mp4, thumbnail_jpg
