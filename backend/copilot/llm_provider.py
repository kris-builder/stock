import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

import httpx
from pydantic import BaseModel, Field, StrictStr


@dataclass(frozen=True)
class Completion:
    content: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: Decimal


class LLMProvider(Protocol):
    def complete(self, model_profile: str | None, *, system: str, user: str) -> Completion: ...


@dataclass(frozen=True)
class ModelProfile:
    base_url: str
    model: str
    key_env: str
    input_usd_per_million: str
    output_usd_per_million: str
    completion_limit_parameter: str = "max_tokens"


# Flat estimates. Deployments can override rates for their region, model or gateway.
PROFILES = {
    "deepseek": ModelProfile("https://api.deepseek.com", "deepseek-flash", "DEEPSEEK_API_KEY", "0.30", "1.20"),
    "qwen": ModelProfile("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "DASHSCOPE_API_KEY", "0.40", "1.20"),
    "claude": ModelProfile("https://api.anthropic.com/v1", "claude-sonnet-4-6", "ANTHROPIC_API_KEY", "3", "15"),
    "gpt": ModelProfile("https://api.openai.com/v1", "gpt-5-mini", "OPENAI_API_KEY", "0.25", "2", "max_completion_tokens"),
    "gemini": ModelProfile("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.6-flash", "GEMINI_API_KEY", "1.50", "7.50"),
}


class _Usage(BaseModel):
    prompt_tokens: int = Field(strict=True, ge=0)
    completion_tokens: int = Field(strict=True, ge=0)
    total_tokens: int = Field(strict=True, ge=0)


class _Message(BaseModel):
    content: StrictStr | None


class _Choice(BaseModel):
    message: _Message


class _Response(BaseModel):
    choices: list[_Choice] = Field(min_length=1)
    usage: _Usage


class OpenAICompatibleProvider:
    def __init__(self, client: httpx.Client, *, max_tokens: int | None = None):
        self.client = client
        self.max_tokens = max_tokens

    @staticmethod
    def _configuration(model_profile):
        name = model_profile or os.environ.get("RESEARCH_DEFAULT_MODEL_PROFILE", "deepseek")
        profile = PROFILES.get(name.lower())
        prefix = f"RESEARCH_{name.upper()}_"
        key = (os.environ.get(prefix + "API_KEY") or os.environ.get(profile.key_env)) if profile else None
        return profile, prefix, key

    @classmethod
    def is_configured(cls) -> bool:
        profile, _, key = cls._configuration(None)
        if profile is None:
            raise ValueError("Unknown research model profile")
        return bool(key)

    @classmethod
    def rates(cls, model_profile):
        profile, prefix, _ = cls._configuration(model_profile)
        if profile is None:
            raise ValueError("Unknown research model profile")
        rates = (
            Decimal(os.environ.get(prefix + "INPUT_USD_PER_MILLION", profile.input_usd_per_million)),
            Decimal(os.environ.get(prefix + "OUTPUT_USD_PER_MILLION", profile.output_usd_per_million)),
        )
        if any(not rate.is_finite() or rate < 0 for rate in rates):
            raise ValueError("Research model profile has invalid token rates")
        return rates

    def complete(self, model_profile: str | None, *, system: str, user: str) -> Completion:
        profile, prefix, key = self._configuration(model_profile)
        if profile is None:
            raise ValueError("Unknown research model profile")
        if not key:
            raise ValueError("Research model profile has no API key configured")
        base_url = os.environ.get(prefix + "BASE_URL", profile.base_url)
        model = os.environ.get(prefix + "MODEL", profile.model)
        input_rate, output_rate = self.rates(model_profile)
        limits = {profile.completion_limit_parameter: self.max_tokens} if self.max_tokens is not None else {}
        response = self.client.post(
            base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                **limits,
            },
        )
        response.raise_for_status()
        result = _Response.model_validate(response.json())
        usage = result.usage
        cost = (input_rate * usage.prompt_tokens + output_rate * usage.completion_tokens) / 1_000_000
        return Completion(
            result.choices[0].message.content or "", usage.prompt_tokens,
            usage.completion_tokens, usage.total_tokens, cost,
        )
