from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import Settings, get_settings


@dataclass
class LLMResult:
    content: str
    tokens_used: int
    source: str  # "9router" | "local_fallback"
    model: str
    role_key: str


class Router9Client:
    """Thin client for 9Router (:20128) OpenAI proxy & usage telemetry."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def role_key(self, role: str) -> str:
        mapping = {
            "ideator": self.settings.router9_key_ideator,
            "writer": self.settings.router9_key_writer,
            "reviewer": self.settings.router9_key_reviewer,
        }
        return mapping.get(role, self.settings.router9_key_writer)

    async def probe_telemetry(self) -> dict[str, Any]:
        base = self.settings.router9_base_url.rstrip("/")
        result: dict[str, Any] = {
            "online": False,
            "base_url": base,
            "models": [],
            "usage_stats": None,
            "providers": None,
            "error": None,
        }
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                models_resp = await client.get(f"{base}/v1/models")
                if models_resp.status_code < 500:
                    result["online"] = True
                    try:
                        data = models_resp.json()
                        result["models"] = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
                    except Exception:
                        pass
                for path, key in [
                    ("/api/usage/stats?period=today", "usage_stats"),
                    ("/api/providers/client", "providers"),
                ]:
                    try:
                        r = await client.get(f"{base}{path}")
                        if r.status_code == 200:
                            result[key] = r.json()
                            result["online"] = True
                    except Exception:
                        pass
        except Exception as exc:
            result["error"] = str(exc)
        return result

    async def chat_json(
        self,
        role: str,
        system_prompt: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
    ) -> tuple[dict[str, Any], LLMResult]:
        base = self.settings.router9_base_url.rstrip("/")
        key = self.role_key(role)
        model = self.settings.router9_model

        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(
                    f"{base}/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0.7,
                        "response_format": {"type": "json_object"},
                    },
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    raw_text = payload["choices"][0]["message"]["content"]
                    usage = payload.get("usage") or {}
                    tokens = int(usage.get("total_tokens") or max(120, len(raw_text) // 3))
                    parsed = self._extract_json(raw_text)
                    return parsed, LLMResult(
                        content=raw_text,
                        tokens_used=tokens,
                        source="9router",
                        model=payload.get("model", model),
                        role_key=key,
                    )
        except Exception:
            if not self.settings.allow_local_fallback_llm:
                raise

        if not self.settings.allow_local_fallback_llm:
            raise RuntimeError("9Router is unreachable and local fallback LLM is disabled.")

        serialized = json.dumps(fallback_payload, ensure_ascii=False)
        estimated_tokens = max(180, len(system_prompt + user_prompt + serialized) // 4)
        return fallback_payload, LLMResult(
            content=serialized,
            tokens_used=estimated_tokens,
            source="local_fallback",
            model="deterministic-template",
            role_key=key,
        )

    @staticmethod
    def _extract_json(raw: str) -> dict[str, Any]:
        cleaned = raw.strip()
        fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
        if fence:
            cleaned = fence.group(1)
        return json.loads(cleaned)
