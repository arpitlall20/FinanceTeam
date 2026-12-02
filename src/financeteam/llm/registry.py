"""Builds providers from config/models.yaml. Register new provider types here."""

from __future__ import annotations

from typing import Any, Callable

from .base import LLMProvider

_FACTORIES: dict[str, Callable[..., LLMProvider]] = {}


def register_provider_type(type_name: str, factory: Callable[..., LLMProvider]) -> None:
    """Plug in a new vendor: register_provider_type("bedrock", BedrockProvider)."""
    _FACTORIES[type_name] = factory


def _builtin() -> None:
    from .anthropic_provider import AnthropicProvider
    from .mock_provider import MockProvider
    from .openai_compatible import OpenAICompatibleProvider

    _FACTORIES.setdefault("anthropic", AnthropicProvider)
    _FACTORIES.setdefault("openai_compatible", OpenAICompatibleProvider)
    _FACTORIES.setdefault("mock", MockProvider)


_cache: dict[str, LLMProvider] = {}


def get_provider(name: str, models_config: dict[str, Any]) -> LLMProvider:
    _builtin()
    if name in _cache:
        return _cache[name]
    cfg = dict(models_config.get("providers", {}).get(name) or {"type": name})
    ptype = cfg.pop("type", name)
    if ptype not in _FACTORIES:
        raise KeyError(f"Unknown provider type '{ptype}'. Known: {sorted(_FACTORIES)}")
    _cache[name] = _FACTORIES[ptype](**cfg)
    return _cache[name]


def reset_cache() -> None:
    _cache.clear()
