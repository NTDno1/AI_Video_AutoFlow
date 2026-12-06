from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import FORMAT_PRESETS, resolve_ffmpeg_exe
from ..models import SceneShot, SwarmAccount
from ..swarm.pool import FFMPEG_SEMAPHORE, SwarmDispatcher


def split_scene_into_shots(scene: dict[str, Any], max_shot_sec: float = 5.5) -> list[dict[str, Any]]:
    """Split long scenes into bounded shots while marking scene cuts vs continuations."""
    dur = max(1.8, float(scene.get("actual_duration") or scene.get("estimated_duration") or 4.0))
    count = max(1, int((dur + max_shot_sec - 0.01) // max_shot_sec))
    per_shot = round(dur / count, 2)
    shots: list[dict[str, Any]] = []
    for idx in range(count):
        shots.append(
            {
                "shot_id": f"{scene['scene_id']}_{chr(97 + idx)}",
                "scene_id": int(scene["scene_id"]),
                "is_scene_cut": idx == 0,
                "duration": per_shot if idx < count - 1 else round(max(1.5, dur - per_shot * (count - 1)), 2),
                "narration": scene.get("narration", ""),
                "visual_prompt": scene.get("visual_prompt", ""),
                "motion_prompt": scene.get("motion_prompt", "smooth zoom in"),
            }
        )
    return shots


def _render_styled_fallback_keyframe(
    out_path: Path,
    width: int,
    height: int,
    shot_id: str,
    visual_prompt: str,
    style_bible: dict[str, Any],
) -> None:
    """Create a clean, deterministic stylized visual keyframe using Pillow when offline."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{shot_id}:{visual_prompt}".encode("utf-8")).digest()
    bg_top = (12 + digest[0] % 28, 22 + digest[1] % 34, 48 + digest[2] % 48)
    bg_bot = (6 + digest[3] % 20, 42 + digest[4] % 56, 72 + digest[5] % 75)
    accent = (14 + digest[6] % 40, 180 + digest[7] % 65, 220)

    img = Image.new("RGB", (width, height), bg_top)
    draw = ImageDraw.Draw(img)

    # Smooth vertical gradient
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(bg_top[0] * (1 - t) + bg_bot[0] * t)
        g = int(bg_top[1] * (1 - t) + bg_bot[1] * t)
        b = int(bg_top[2] * (1 - t) + bg_bot[2] * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Geometric futuristic focal elements aligned with style_bible
    cx, cy = width // 2, int(height * 0.42)
    radius = int(min(width, height) * 0.22)
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], outline=accent, width=6)
    inner_r = int(radius * 0.65)
    draw.ellipse([cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r], fill=(20, 48, 76), outline=(245, 158, 11), width=4)

    font = ImageFont.load_default()
    art_style = str(style_bible.get("art_style", "AI Video AutoFlow"))[:52]
    prompt_preview = visual_prompt[:64]
    draw.text((int(width * 0.08), int(height * 0.08)), f"SHOT {shot_id.upper()} | {art_style}", fill=(226, 232, 240), font=font)
    draw.text((int(width * 0.08), int(height * 0.72)), prompt_preview, fill=(186, 230, 253), font=font)
    img.save(out_path, format="PNG")


async def _fetch_cloud_keyframe(
    prompt: str,
    width: int,
    height: int,
    out_path: Path,
) -> bool:
    encoded = quote(prompt[:420])
    url = f"https://image.pollinations.ai/prompt/{encoded}?width={width}&height={height}&nologo=true&model=flux"
    try:
        async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image/") and len(resp.content) > 4000:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(resp.content)
                return True
    except Exception:
        return False
    return False


def _extract_last_frame(clip_path: Path, last_frame_path: Path) -> None:
    ffmpeg = resolve_ffmpeg_exe()
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-sseof",
            "-0.15",
            "-i",
            str(clip_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(last_frame_path),
        ],
        capture_output=True,
        check=True,
    )


def _render_kenburns_clip(
    image_path: Path,
    out_clip: Path,
    duration: float,
    width: int,
    height: int,
    motion_prompt: str,
    fps: int = 30,
) -> None:
    """Create a smooth 30fps Ken Burns motion clip from a keyframe image."""
    ffmpeg = resolve_ffmpeg_exe()
    out_clip.parent.mkdir(parents=True, exist_ok=True)
    frames = max(30, int(round(duration * fps)))
    is_pan = "pan" in motion_prompt.lower()
    is_out = "out" in motion_prompt.lower()

    if is_pan:
        expr = f"scale={int(width*1.12)}:{int(height*1.12)},crop={width}:{height}:x='(iw-{width})*(t/{duration:.2f})':y='(ih-{height})/2',fps={fps},format=yuv420p"
    elif is_out:
        expr = f"scale={width*2}:{height*2},zoompan=z='max(1.0,1.15-0.15*on/{frames})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps={fps},format=yuv420p"
    else:
        expr = f"scale={width*2}:{height*2},zoompan=z='min(1.18,1+0.18*on/{frames})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps={fps},format=yuv420p"

    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-vf",
            expr,
            "-t",
            f"{duration:.2f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            str(out_clip),
        ],
        capture_output=True,
        check=True,
    )


async def ensure_shots_initialized(db: Session, job_id: str, script: dict[str, Any]) -> list[SceneShot]:
    existing = db.scalars(
        select(SceneShot).where(SceneShot.job_id == job_id).order_by(SceneShot.shot_order)
    ).all()
    if existing:
        return list(existing)

    shots_created: list[SceneShot] = []
    order = 1
    for scene in script.get("scenes", []):
        for sh in split_scene_into_shots(scene):
            shot = SceneShot(
                job_id=job_id,
                scene_id=sh["scene_id"],
                shot_id=sh["shot_id"],
                shot_order=order,
                is_scene_cut=sh["is_scene_cut"],
                narration=sh["narration"],
                visual_prompt=sh["visual_prompt"],
                motion_prompt=sh["motion_prompt"],
                duration=sh["duration"],
                status="PENDING",
            )
            db.add(shot)
            shots_created.append(shot)
            order += 1
    db.commit()
    return shots_created


async def run_visual_generation_stage5(
    db: Session,
    job_id: str,
    job_dir: Path,
    script: dict[str, Any],
    format_preset: str,
    visual_mode: str = "image_motion",
    force_offline_visual: bool = False,
) -> tuple[list[SceneShot], int]:
    """
    Stage 5A (Keyframe T2I) -> Stage 5B (Swarm I2V / Motion) with shot-level checkpoints,
    external_task_id recovery, last_frame chaining, and scene-cut-only provider swapping.
    """
    preset = FORMAT_PRESETS.get(format_preset, FORMAT_PRESETS["9:16_shorts"])
    width, height, fps = preset["width"], preset["height"], preset["fps"]
    style_bible = script.get("style_bible") or {}
    style_suffix = f"{style_bible.get('art_style', '')}, {style_bible.get('color_palette', '')}, {style_bible.get('character_consistency', '')}"

    shots = await ensure_shots_initialized(db, job_id, script)
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    # Stage 5A: Generate unified Keyframes first for every pending shot
    for shot in shots:
        if shot.status in ("KEYFRAME_READY", "SUBMITTED", "DONE") and shot.keyframe_path and Path(shot.keyframe_path).exists():
            continue
        kf_path = clips_dir / f"keyframe_{shot.shot_id}.png"
        full_prompt = f"{shot.visual_prompt}. Style: {style_suffix}"
        fetched = False
        if not force_offline_visual:
            fetched = await _fetch_cloud_keyframe(full_prompt, width, height, kf_path)
        if not fetched:
            _render_styled_fallback_keyframe(kf_path, width, height, shot.shot_id, shot.visual_prompt, style_bible)
        shot.keyframe_path = str(kf_path)
        shot.status = "KEYFRAME_READY"
        db.commit()

    # Stage 5B: Shot-level I2V / Motion execution with Swarm Dispatcher
    dispatcher = SwarmDispatcher(db)
    credits_spent = 0
    current_provider: str | None = None
    prev_last_frame: Path | None = None

    for shot in shots:
        if shot.status == "DONE" and shot.clip_path and Path(shot.clip_path).exists():
            prev_last_frame = Path(shot.last_frame_path) if shot.last_frame_path and Path(shot.last_frame_path).exists() else None
            current_provider = shot.provider_used
            continue

        # Continuation shots within the same scene chain from the previous shot's last_frame
        start_image = Path(shot.keyframe_path)  # type: ignore[arg-type]
        if not shot.is_scene_cut and prev_last_frame and prev_last_frame.exists():
            start_image = prev_last_frame

        clip_path = clips_dir / f"shot_{shot.shot_id}.mp4"
        last_frame_path = clips_dir / f"last_{shot.shot_id}.png"

        # Check external_task_id recovery if a previous run submitted before crash
        if shot.status == "SUBMITTED" and shot.external_task_id and clip_path.exists():
            shot.status = "DONE"
            db.commit()
            continue

        account: SwarmAccount | None = None
        if visual_mode == "full_video":
            account = dispatcher.select_account(
                capability="i2v",
                preferred_provider=current_provider,
                is_scene_cut=shot.is_scene_cut,
                allow_provider_swap=shot.is_scene_cut,
            )

        # Record task id before executing motion render so crash recovery never double-spends
        shot.external_task_id = f"task_{job_id}_{shot.shot_id}"
        shot.status = "SUBMITTED"
        if account:
            shot.account_id = account.id
            shot.provider_used = account.provider
            current_provider = account.provider
        else:
            shot.provider_used = "local_kenburns"
            current_provider = "local_kenburns"
        db.commit()

        # Render smooth 30fps motion clip from anchored start_image under FFmpeg semaphore
        async with FFMPEG_SEMAPHORE:
            _render_kenburns_clip(
                image_path=start_image,
                out_clip=clip_path,
                duration=shot.duration,
                width=width,
                height=height,
                motion_prompt=shot.motion_prompt,
                fps=fps,
            )
            _extract_last_frame(clip_path, last_frame_path)

        shot.clip_path = str(clip_path)
        shot.last_frame_path = str(last_frame_path)
        shot.status = "DONE"
        if account:
            dispatcher.record_usage(account.id, credits=1)
            credits_spent += 1
        prev_last_frame = last_frame_path
        db.commit()

    return shots, credits_spent
