"""
Vision clients for ``correct_posture``.
Issue #16 (林祺皓) — 工具调用 / 流程编排

``AnthropicVisionClient`` sends the (allow-listed) image to Claude Vision and
asks for a strict JSON observation.  ``MockVisionClient`` is only used in
development when no API key is configured; its output is explicitly marked as
mock so the report's ``limitations`` never pretend to be a real analysis.
"""
from __future__ import annotations

import base64
import json
import re

import httpx

from app.config import settings
from app.tools.errors import ErrorCode, ToolFailure

_MAX_IMAGE_BYTES = 10 * 1024 * 1024

_VISION_SYSTEM_PROMPT = """你是 FitPulse 的动作姿势分析助手。
只分析健身动作照片，不做医疗诊断，不评价身材。
严格输出 JSON，不要输出任何其他文字：
{
  "detected_exercise": "动作名称",
  "confidence": 0.0-1.0,
  "view_angle": "front|side|other|unknown",
  "visible_joints": ["hip", "knee", "spine", "shoulder", "elbow", "ankle"],
  "observations": [{"body_part": "部位", "finding": "观察到的姿势偏差"}],
  "image_quality": "good|fair|poor"
}
规则：
1. 无法确认是健身动作时，confidence < 0.5，observations 为空。
2. observations 最多 4 条，只描述照片中可见的内容，不要臆测负重或疼痛。
3. 使用中文描述部位与偏差。"""

_MEDIA_TYPES = {
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/png": "image/png",
    "image/webp": "image/webp",
}


class AnthropicVisionClient:
    def __init__(self, api_key: str, model: str, max_tokens: int = 1024) -> None:
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens

    async def analyze(
        self,
        image_url: str,
        description: str | None = None,
        exercise_hint: str | None = None,
        concern: str | None = None,
    ) -> dict:
        image_bytes, media_type = await self._download(image_url)
        encoded = base64.standard_b64encode(image_bytes).decode("ascii")
        prompt_parts = ["请分析这张训练照片的姿势。"]
        if exercise_hint:
            prompt_parts.append(f"用户自述动作：{exercise_hint}。")
        if description:
            prompt_parts.append(f"用户描述：{description}。")
        if concern:
            prompt_parts.append(f"用户关心：{concern}。")

        try:
            from anthropic import AsyncAnthropic

            client = AsyncAnthropic(api_key=self.api_key)
            response = await client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=_VISION_SYSTEM_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": media_type,
                                    "data": encoded,
                                },
                            },
                            {"type": "text", "text": " ".join(prompt_parts)},
                        ],
                    }
                ],
            )
        except Exception as exc:  # provider outage is retryable
            raise ToolFailure(
                ErrorCode.VISION_ANALYSIS_FAILED,
                "分析服务暂时不可用，请稍后再试。",
                retryable=True,
                details={"error": str(exc)[:300]},
            ) from exc

        text = "".join(
            block.text for block in response.content if getattr(block, "type", "") == "text"
        )
        return _parse_json_payload(text)

    async def _download(self, image_url: str) -> tuple[bytes, str]:
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
                response = await client.get(image_url)
                response.raise_for_status()
                content = response.content
        except Exception as exc:
            raise ToolFailure(
                ErrorCode.IMAGE_UNREADABLE,
                "图片读取失败，请重新上传。",
                retryable=True,
                details={"error": str(exc)[:300]},
            ) from exc

        if len(content) > _MAX_IMAGE_BYTES:
            raise ToolFailure(
                ErrorCode.IMAGE_TOO_LARGE,
                "图片过大，请压缩到 10 MB 以内。",
            )
        media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type not in _MEDIA_TYPES:
            media_type = _sniff_media_type(content)
        return content, media_type


class OpenAICompatibleVisionClient:
    """OpenAI 兼容视觉客户端（阿里云百炼 qwen-vl 系列）。

    复用 AnthropicVisionClient 的下载 / JSON 解析 / 媒体类型嗅探辅助函数。
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        api_base: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
        max_tokens: int = 1024,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.api_base = api_base.rstrip("/")
        self.max_tokens = max_tokens

    async def analyze(
        self,
        image_url: str,
        description: str | None = None,
        exercise_hint: str | None = None,
        concern: str | None = None,
    ) -> dict:
        image_bytes, media_type = await self._download(image_url)
        encoded = base64.standard_b64encode(image_bytes).decode("ascii")
        data_url = f"data:{media_type};base64,{encoded}"
        prompt_parts = ["请分析这张训练照片的姿势。"]
        if exercise_hint:
            prompt_parts.append(f"用户自述动作：{exercise_hint}。")
        if description:
            prompt_parts.append(f"用户描述：{description}。")
        if concern:
            prompt_parts.append(f"用户关心：{concern}。")

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.post(
                    f"{self.api_base}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "max_tokens": self.max_tokens,
                        "messages": [
                            {"role": "system", "content": _VISION_SYSTEM_PROMPT},
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": data_url},
                                    },
                                    {"type": "text", "text": " ".join(prompt_parts)},
                                ],
                            }
                        ],
                    },
                )
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:  # provider outage is retryable
            raise ToolFailure(
                ErrorCode.VISION_ANALYSIS_FAILED,
                "分析服务暂时不可用，请稍后再试。",
                retryable=True,
                details={"error": str(exc)[:300]},
            ) from exc

        content = (payload.get("choices") or [{}])[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        return _parse_json_payload(content)

    async def _download(self, image_url: str) -> tuple[bytes, str]:
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
                response = await client.get(image_url)
                response.raise_for_status()
                content = response.content
        except Exception as exc:
            raise ToolFailure(
                ErrorCode.IMAGE_UNREADABLE,
                "图片读取失败，请重新上传。",
                retryable=True,
                details={"error": str(exc)[:300]},
            ) from exc

        if len(content) > _MAX_IMAGE_BYTES:
            raise ToolFailure(
                ErrorCode.IMAGE_TOO_LARGE,
                "图片过大，请压缩到 10 MB 以内。",
            )
        media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type not in _MEDIA_TYPES:
            media_type = _sniff_media_type(content)
        return content, media_type


class MockVisionClient:
    """Deterministic development stub; reports clearly mark it as mock data."""

    async def analyze(
        self,
        image_url: str,
        description: str | None = None,
        exercise_hint: str | None = None,
        concern: str | None = None,
    ) -> dict:
        exercise = exercise_hint or "深蹲"
        return {
            "detected_exercise": exercise,
            "confidence": 0.72,
            "view_angle": "side",
            "visible_joints": ["hip", "knee", "spine"],
            "observations": [
                {
                    "body_part": "腰部",
                    "finding": "下蹲末段躯干控制不足，可能存在轻度屈曲",
                }
            ],
            "image_quality": "fair",
            "mock": True,
        }


def get_vision_client() -> AnthropicVisionClient | OpenAICompatibleVisionClient | MockVisionClient:
    provider = (settings.LLM_PROVIDER or "anthropic").lower()
    if provider in ("openai", "openai_compatible", "dashscope", "deepseek"):
        # 视觉需独立 key：DeepSeek 官方没有视觉模型，不能回退用聊天 key 去调视觉模型
        api_key = settings.VISION_API_KEY
        if api_key:
            return OpenAICompatibleVisionClient(
                api_key=api_key,
                model=settings.VISION_MODEL,
                api_base=settings.VISION_API_BASE,
            )
    if settings.ANTHROPIC_API_KEY:
        return AnthropicVisionClient(
            api_key=settings.ANTHROPIC_API_KEY,
            model=settings.ANTHROPIC_VISION_MODEL,
        )
    if settings.MOCK_EXTERNAL_SERVICES:
        return MockVisionClient()
    raise ToolFailure(
        ErrorCode.VISION_ANALYSIS_FAILED,
        "分析服务暂未配置，请稍后再试。",
        retryable=True,
    )


def _parse_json_payload(text: str) -> dict:
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if fenced:
        cleaned = fenced.group(1)
    else:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ToolFailure(
            ErrorCode.VISION_ANALYSIS_FAILED,
            "分析结果格式异常，请稍后再试。",
            retryable=True,
            details={"error": str(exc)},
        ) from exc
    if not isinstance(payload, dict):
        raise ToolFailure(
            ErrorCode.VISION_ANALYSIS_FAILED,
            "分析结果格式异常，请稍后再试。",
            retryable=True,
        )
    return payload


def _sniff_media_type(content: bytes) -> str:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    raise ToolFailure(
        ErrorCode.IMAGE_UNREADABLE,
        "图片格式不受支持，请上传 JPG、PNG 或 WebP。",
    )
