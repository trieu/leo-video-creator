"""Anthropic Messages API adapter."""
from __future__ import annotations

import base64

from .base import LLMProvider, LLMResponse, image_content

_THINKING_BUDGET = {"LOW": 1024, "MEDIUM": 4096, "HIGH": 8192}
_SUPPORTED_IMAGES = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})


def _client(settings):
    if not settings.anthropic_api_key:
        raise RuntimeError("Set ANTHROPIC_API_KEY in .env")
    from anthropic import Anthropic

    options = {
        "api_key": settings.anthropic_api_key,
        "timeout": settings.http_timeout,
        "max_retries": 0,
    }
    if settings.anthropic_base_url:
        options["base_url"] = settings.anthropic_base_url
    return Anthropic(**options)


class AnthropicLLM(LLMProvider):
    """Anthropic structured-output implementation for text and vision."""

    name = "anthropic"

    def __init__(
        self,
        client,
        model: str,
        max_tokens: int,
        max_retries: int = 3,
        thinking: bool = True,
    ):
        super().__init__(model, max_retries)
        self.client, self.max_tokens, self.thinking = client, max_tokens, thinking

    @classmethod
    def from_settings(cls, settings):
        return cls(
            _client(settings),
            settings.anthropic_model,
            settings.anthropic_max_tokens,
            settings.max_retries,
            settings.anthropic_thinking,
        )

    def payload(self, request) -> dict:
        content: list[dict] = [{"type": "text", "text": request.prompt}]
        for path in request.images:
            mime, data = image_content(path, _SUPPORTED_IMAGES)
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": mime,
                    "data": base64.b64encode(data).decode(),
                },
            })
        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": content}],
            "output_format": request.schema,
        }
        if self.thinking:
            budget = _THINKING_BUDGET[request.thinking]
            if self.max_tokens <= budget:
                raise ValueError(
                    f"ANTHROPIC_MAX_TOKENS must exceed the {request.thinking} thinking "
                    f"budget of {budget}"
                )
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
        return payload

    def _complete(self, request):
        payload = self.payload(request)
        response = self.client.messages.parse(**payload)
        content = getattr(response, "parsed_output", None)
        if content is None:
            content = "".join(
                getattr(block, "text", "")
                for block in getattr(response, "content", ())
            )
        usage = response.usage
        details = getattr(usage, "output_tokens_details", None)
        return LLMResponse(
            content,
            prompt_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            thought_tokens=getattr(details, "thinking_tokens", None),
            total_tokens=usage.input_tokens + usage.output_tokens,
        )
