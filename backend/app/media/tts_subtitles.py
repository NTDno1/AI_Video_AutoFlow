from __future__ import annotations

import math
import re
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

import edge_tts

from ..config import FORMAT_PRESETS, resolve_ffmpeg_exe

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def probe_media_duration(media_path: Path) -> float:
    """Measure media duration by parsing `ffmpeg -i` stderr (no ffprobe required)."""
    ffmpeg = resolve_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(media_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    match = _DURATION_RE.search(proc.stderr or "")
    if not match:
        if media_path.suffix.lower() == ".wav" and media_path.exists():
            with wave.open(str(media_path), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate() or 24000
                return round(frames / float(rate), 3)
        return 3.5
    hours, minutes, seconds = match.groups()
    return round(int(hours) * 3600 + int(minutes) * 60 + float(seconds), 3)


def _format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    cs = int(round((seconds - math.floor(seconds)) * 100))
    if cs >= 100:
        secs += 1
        cs = 0
    return f"{hrs}:{mins:02d}:{secs:02d}.{cs:02d}"


def _write_silent_tone_wav(wav_path: Path, duration: float, sample_rate: int = 24000) -> None:
    """Offline fallback WAV generator so tests & offline mode always produce valid audio."""
    n_frames = max(1, int(duration * sample_rate))
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        # Subtle low-amplitude soft tone so audio stream is valid and non-empty
        frames = bytearray()
        for i in range(n_frames):
            sample = int(280 * math.sin(2.0 * math.pi * 220.0 * (i / sample_rate)))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))


async def _synthesize_edge_tts_scene(
    text: str,
    voice: str,
    out_audio: Path,
) -> list[dict[str, Any]]:
    """Synthesize speech with Edge-TTS and collect WordBoundary/SentenceBoundary events."""
    communicate = edge_tts.Communicate(text, voice)
    word_events: list[dict[str, Any]] = []
    audio_chunks = bytearray()

    async for chunk in communicate.stream():
        ctype = chunk.get("type")
        if ctype == "audio":
            audio_chunks.extend(chunk["data"])
        elif ctype in ("WordBoundary", "SentenceBoundary"):
            offset_sec = float(chunk.get("offset", 0)) / 10_000_000.0
            dur_sec = float(chunk.get("duration", 300_000)) / 10_000_000.0
            word_events.append(
                {
                    "text": str(chunk.get("text", "")).strip(),
                    "start": offset_sec,
                    "end": offset_sec + max(0.15, dur_sec),
                }
            )

    if not audio_chunks:
        raise RuntimeError("Edge-TTS returned empty audio stream.")
    out_audio.write_bytes(bytes(audio_chunks))
    return word_events


def _distribute_words_evenly(text: str, duration: float) -> list[dict[str, Any]]:
    words = [w for w in text.strip().split() if w]
    if not words:
        return []
    step = duration / len(words)
    return [
        {"text": w, "start": i * step, "end": (i + 1) * step}
        for i, w in enumerate(words)
    ]


def _build_ass_subtitles(
    events: list[dict[str, Any]],
    width: int,
    height: int,
    out_ass: Path,
) -> None:
    """Group word events into crisp 4-6 word subtitle lines in ASS format."""
    margin_v = int(height * 0.16)
    font_size = 58 if height > width else 48
    header = "\n".join(
        [
            "[Script Info]",
            "Title: AI Video AutoFlow Subtitles",
            "ScriptType: v4.00+",
            f"PlayResX: {width}",
            f"PlayResY: {height}",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: Default,Arial,{font_size},&H00FFFFFF,&H0000FFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,4,1,2,40,40,{margin_v},1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )

    dialogues: list[str] = []
    chunk_size = 5
    for idx in range(0, len(events), chunk_size):
        group = events[idx : idx + chunk_size]
        start_t = _format_ass_time(group[0]["start"])
        end_t = _format_ass_time(max(group[-1]["end"], group[0]["start"] + 0.35))
        line_text = " ".join(ev["text"] for ev in group).replace("\n", " ").strip()
        if line_text:
            dialogues.append(f"Dialogue: 0,{start_t},{end_t},Default,,0,0,0,,{line_text}")

    out_ass.write_text(header + "\n" + "\n".join(dialogues) + "\n", encoding="utf-8")


async def generate_voice_and_subtitles(
    job_dir: Path,
    script: dict[str, Any],
    voice: str,
    format_preset: str,
    force_offline_audio: bool = False,
) -> tuple[Path, Path, dict[str, Any]]:
    """Stage 4: Audio-First synthesis + WordBoundary ASS subtitle generation."""
    audio_dir = job_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    preset = FORMAT_PRESETS.get(format_preset, FORMAT_PRESETS["9:16_shorts"])
    ffmpeg = resolve_ffmpeg_exe()

    scene_audio_paths: list[Path] = []
    all_word_events: list[dict[str, Any]] = []
    cumulative_offset = 0.0

    for scene in script.get("scenes", []):
        sid = int(scene["scene_id"])
        narration = str(scene.get("narration", "")).strip() or f"Cảnh {sid}"
        est_dur = max(2.2, float(scene.get("estimated_duration", 3.5)))

        mp3_path = audio_dir / f"scene_{sid:02d}.mp3"
        wav_path = audio_dir / f"scene_{sid:02d}.wav"
        events: list[dict[str, Any]] = []

        if not force_offline_audio:
            try:
                events = await _synthesize_edge_tts_scene(narration, voice, mp3_path)
                chosen_audio = mp3_path
            except Exception:
                _write_silent_tone_wav(wav_path, est_dur)
                chosen_audio = wav_path
        else:
            _write_silent_tone_wav(wav_path, est_dur)
            chosen_audio = wav_path

        actual_dur = probe_media_duration(chosen_audio)
        scene["actual_duration"] = max(1.8, actual_dur)

        if not events:
            events = _distribute_words_evenly(narration, scene["actual_duration"])
        for ev in events:
            all_word_events.append(
                {
                    "text": ev["text"],
                    "start": cumulative_offset + float(ev["start"]),
                    "end": cumulative_offset + min(scene["actual_duration"], float(ev["end"])),
                }
            )
        cumulative_offset += scene["actual_duration"]
        scene_audio_paths.append(chosen_audio)

    # Concatenate all scene audio files into a normalized master WAV
    master_wav = audio_dir / "master_voice.wav"
    concat_list = audio_dir / "audio_concat.txt"
    # Normalize each audio chunk to uniform PCM WAV before concat
    norm_wavs: list[Path] = []
    for idx, src in enumerate(scene_audio_paths, start=1):
        norm_out = audio_dir / f"norm_{idx:02d}.wav"
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(src),
                "-ar",
                "44100",
                "-ac",
                "2",
                str(norm_out),
            ],
            capture_output=True,
            check=True,
        )
        norm_wavs.append(norm_out)

    concat_list.write_text(
        "\n".join(f"file '{p.name}'" for p in norm_wavs) + "\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            concat_list.name,
            "-c",
            "copy",
            master_wav.name,
        ],
        cwd=str(audio_dir),
        capture_output=True,
        check=True,
    )

    subtitles_ass = job_dir / "subtitles.ass"
    _build_ass_subtitles(
        all_word_events,
        width=preset["width"],
        height=preset["height"],
        out_ass=subtitles_ass,
    )
    return master_wav, subtitles_ass, script
