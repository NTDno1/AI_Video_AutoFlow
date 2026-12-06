from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import TopicHistory
from ..router9.client import LLMResult, Router9Client


def normalize_title(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9À-ỹ\s]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


class IdeatorAgent:
    """Stage 1: Generates non-duplicate video ideas checked against TopicHistory."""

    def __init__(self, router: Router9Client, db: Session) -> None:
        self.router = router
        self.db = db

    async def generate_idea(
        self,
        channel_id: str,
        niche: str,
        topic_seed: str,
        job_id: str,
    ) -> tuple[dict[str, Any], LLMResult]:
        recent_rows = self.db.scalars(
            select(TopicHistory)
            .where(TopicHistory.channel_id == channel_id)
            .order_by(TopicHistory.id.desc())
            .limit(20)
        ).all()
        used_titles = [r.raw_title for r in recent_rows]
        used_norm = {r.normalized_title for r in recent_rows}

        fallback_title = f"{topic_seed.strip()} - Mẹo AI thực chiến"
        if normalize_title(fallback_title) in used_norm:
            fallback_title = f"{topic_seed.strip()} - Góc nhìn mới ({job_id[-4:]})"

        fallback = {
            "title": fallback_title,
            "hook_angle": f"Mở đầu gây tò mò trong 3 giây về {topic_seed}",
            "target_audience": f"Người quan tâm {niche}",
            "music_mood": "upbeat_tech",
        }

        system_prompt = (
            "You are a viral short-video ideation strategist. Return ONLY valid JSON with keys: "
            "title, hook_angle, target_audience, music_mood (one of: upbeat_tech, calm_ambient, dramatic)."
        )
        user_prompt = (
            f"Channel niche: {niche}\nTopic seed: {topic_seed}\n"
            f"Avoid repeating any of these past titles: {used_titles[:10]}"
        )
        data, res = await self.router.chat_json("ideator", system_prompt, user_prompt, fallback)

        title = str(data.get("title") or fallback_title).strip()
        norm = normalize_title(title)
        if norm in used_norm:
            title = f"{title} ({job_id[-4:]})"
            norm = normalize_title(title)
        data["title"] = title

        self.db.add(
            TopicHistory(
                channel_id=channel_id,
                normalized_title=norm,
                raw_title=title,
                job_id=job_id,
            )
        )
        self.db.flush()
        return data, res


class ScriptwriterAgent:
    """Stage 2: Produces structured script.json with Style Bible and scene breakdowns."""

    def __init__(self, router: Router9Client) -> None:
        self.router = router

    async def write_script(
        self,
        job_id: str,
        channel_id: str,
        idea: dict[str, Any],
        format_preset: str,
        visual_mode: str,
        feedback: str | None = None,
        revision_count: int = 0,
    ) -> tuple[dict[str, Any], LLMResult]:
        title = idea.get("title", "Bí quyết ứng dụng AI")
        mood = idea.get("music_mood", "upbeat_tech")

        fallback = {
            "job_id": job_id,
            "channel_id": channel_id,
            "format_preset": format_preset,
            "visual_mode": visual_mode,
            "music_mood": mood,
            "revision_count": revision_count,
            "style_bible": {
                "art_style": "3D clean tech illustration, soft rim lighting, cinematic contrast",
                "color_palette": "deep navy #0F172A, electric cyan #06B6D4, warm amber #F59E0B",
                "character_consistency": "Minimalist friendly cyan holographic guide orb",
            },
            "scenes": [
                {
                    "scene_id": 1,
                    "narration": f"Bạn có biết {title} có thể giúp tiết kiệm hàng giờ mỗi ngày không?",
                    "estimated_duration": 4.0,
                    "visual_prompt": "Glowing cyan holographic orb floating above sleek futuristic desk, dramatic hook framing",
                    "motion_prompt": "smooth zoom in with subtle parallax",
                },
                {
                    "scene_id": 2,
                    "narration": "Thay vì làm thủ công từng bước rời rạc, hãy chia nhỏ quy trình và tự động hóa phần lặp lại.",
                    "estimated_duration": 4.5,
                    "visual_prompt": "Modular glowing pipeline blocks snapping together seamlessly in dark studio space",
                    "motion_prompt": "gentle pan right across modular workflow nodes",
                },
                {
                    "scene_id": 3,
                    "narration": "Chỉ cần thiết lập đúng một lần, hệ thống sẽ tự chạy ổn định và lưu lại toàn bộ kết quả cho bạn.",
                    "estimated_duration": 4.5,
                    "visual_prompt": "Clean dashboard showing green completion badges and rising efficiency chart",
                    "motion_prompt": "slow zoom out revealing full clean workspace",
                },
                {
                    "scene_id": 4,
                    "narration": "Lưu lại video này và theo dõi kênh để xem hướng dẫn chi tiết từng bước tiếp theo nhé.",
                    "estimated_duration": 4.0,
                    "visual_prompt": "Minimalist glowing orb waving next to subscribe and bookmark icon",
                    "motion_prompt": "gentle float upward, warm ambient glow",
                },
            ],
        }

        system_prompt = (
            "You are a concise Vietnamese short-form scriptwriter. Return ONLY valid JSON with keys: "
            "music_mood, style_bible {art_style, color_palette, character_consistency}, and scenes "
            "(list of 4-6 items with scene_id, narration in Vietnamese, estimated_duration float seconds, "
            "visual_prompt in English, motion_prompt in English)."
        )
        user_prompt = (
            f"Title: {title}\nHook angle: {idea.get('hook_angle', '')}\n"
            f"Format: {format_preset}\nRevision feedback: {feedback or 'None'}"
        )
        data, res = await self.router.chat_json("writer", system_prompt, user_prompt, fallback)

        # Normalize contract fields
        scenes = data.get("scenes") or fallback["scenes"]
        normalized_scenes = []
        for idx, sc in enumerate(scenes, start=1):
            normalized_scenes.append(
                {
                    "scene_id": int(sc.get("scene_id", idx)),
                    "narration": str(sc.get("narration", "")).strip(),
                    "estimated_duration": float(sc.get("estimated_duration", 4.0)),
                    "actual_duration": float(sc.get("estimated_duration", 4.0)),
                    "visual_prompt": str(sc.get("visual_prompt", "clean cinematic scene")),
                    "motion_prompt": str(sc.get("motion_prompt", "smooth zoom in")),
                    "shots": [],
                }
            )

        script = {
            "job_id": job_id,
            "channel_id": channel_id,
            "format_preset": format_preset,
            "visual_mode": visual_mode,
            "music_mood": data.get("music_mood", mood),
            "revision_count": revision_count,
            "style_bible": data.get("style_bible") or fallback["style_bible"],
            "scenes": normalized_scenes,
        }
        return script, res


class CritiqueSEOAgent:
    """Stage 3: Reviews pacing/policy and generates platform-specific SEO metadata."""

    BANNED_TERMS = ("cam kết 100%", "làm giàu cấp tốc", "hack tài khoản", "bypass")

    def __init__(self, router: Router9Client) -> None:
        self.router = router

    async def review_and_seo(
        self,
        title: str,
        script: dict[str, Any],
        ai_disclosure: bool = True,
    ) -> tuple[dict[str, Any], LLMResult]:
        scenes = script.get("scenes", [])
        full_narration = " ".join(s.get("narration", "") for s in scenes).lower()

        issues: list[str] = []
        if len(scenes) < 3:
            issues.append("Kịch bản cần tối thiểu 3 phân cảnh để đảm bảo nhịp độ.")
        for term in self.BANNED_TERMS:
            if term in full_narration:
                issues.append(f"Chứa từ khóa rủi ro chính sách nền tảng: '{term}'.")

        fallback = {
            "approved": len(issues) == 0,
            "feedback": "; ".join(issues) if issues else "Nhịp độ tốt, an toàn chính sách.",
            "youtube": {
                "title": title[:95],
                "description": f"{title}\n\nVideo được tạo tự động bằng quy trình AI Video AutoFlow.\n#shorts #ai #automation",
                "tags": ["ai", "automation", "shorts", "congnghe"],
                "ai_disclosure": ai_disclosure,
            },
            "tiktok": {
                "caption": f"{title} #ai #xuhuong #congnghe",
                "hashtags": ["#ai", "#xuhuong", "#congnghe"],
                "ai_disclosure": ai_disclosure,
            },
        }

        system_prompt = (
            "You are a YouTube & TikTok compliance reviewer and SEO optimizer. Return ONLY valid JSON with keys: "
            "approved (bool), feedback (string), youtube {title, description, tags, ai_disclosure}, "
            "tiktok {caption, hashtags, ai_disclosure}."
        )
        user_prompt = f"Title: {title}\nScenes: {scenes}"
        data, res = await self.router.chat_json("reviewer", system_prompt, user_prompt, fallback)

        # Enforce hard local safety rules regardless of LLM output
        if issues:
            data["approved"] = False
            data["feedback"] = "; ".join(issues)
        data.setdefault("youtube", fallback["youtube"])
        data.setdefault("tiktok", fallback["tiktok"])
        data["youtube"]["ai_disclosure"] = ai_disclosure
        data["tiktok"]["ai_disclosure"] = ai_disclosure
        return data, res
