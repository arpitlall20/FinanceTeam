"""Connect, test and switch the AI model provider from the app (instead of editing files).

Keys are tested against the provider first and only saved if they work. They are stored in the
local, git-ignored `.env` file and loaded into this process; the full key is never sent back to
the browser or written to the audit log (only a masked form like "sk-ant-…a1b2").
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests

from .config import ROOT
from .llm.registry import reset_cache

if TYPE_CHECKING:
    from .runtime import Runtime

ENV_PATH = ROOT / ".env"
ANTHROPIC_MODELS_URL = "https://api.anthropic.com/v1/models"
ANTHROPIC_VERSION = "2023-06-01"

PROVIDERS = {
    "anthropic": {"label": "Claude (Anthropic)", "key_env": "ANTHROPIC_API_KEY", "console": "https://console.anthropic.com"},
    "openai_compatible": {"label": "OpenAI-compatible", "key_env": "OPENAI_API_KEY", "base_env": "OPENAI_BASE_URL"},
}


class SettingsError(Exception):
    pass


# ----------------------------------------------------------------------------- .env helpers
def mask(key: str | None) -> str | None:
    if not key:
        return None
    return f"{key[:7]}…{key[-4:]}" if len(key) > 14 else "…" + key[-2:]


def _clean(value: str, what: str, max_len: int = 400) -> str:
    value = (value or "").strip()
    if not value:
        raise SettingsError(f"{what} is empty")
    if len(value) > max_len or re.search(r"[\s\"'#=]", value):
        raise SettingsError(f"{what} contains characters that aren't allowed")
    return value


def write_env_var(name: str, value: str | None, path: Path = ENV_PATH) -> None:
    """Set (or remove, if value is None) NAME in .env, keeping every other line as it was."""
    lines = path.read_text().splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        if re.match(rf"^\s*{re.escape(name)}\s*=", line):
            if value is not None and not done:
                out.append(f"{name}={value}")
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        out.append(f"{name}={value}")
    path.write_text("\n".join(out) + "\n")
    try:
        os.chmod(path, 0o600)            # owner-only on macOS/Linux; ignored on Windows
    except OSError:
        pass
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


# ----------------------------------------------------------------------------- testing keys
def _agent_models(rt: "Runtime", provider: str) -> list[str]:
    models = set()
    for name in rt.settings.agent_names():
        cfg = {**rt.settings.agents.get("defaults", {}), **rt.settings.agents["agents"][name]}
        if cfg.get("provider", "anthropic") == provider:
            models.add(cfg.get("model"))
    return sorted(m for m in models if m)


def test_key(rt: "Runtime", provider: str, api_key: str, base_url: str | None = None) -> dict[str, Any]:
    """Check a key works by listing the provider's models (costs nothing, uses no tokens)."""
    if provider not in PROVIDERS:
        raise SettingsError(f"Unknown provider '{provider}'")
    key = _clean(api_key, "API key")
    try:
        if provider == "anthropic":
            r = requests.get(ANTHROPIC_MODELS_URL, params={"limit": 100}, timeout=20,
                             headers={"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION})
        else:
            base = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
            if not base.startswith("https://") and not base.startswith("http://localhost") \
                    and not base.startswith("http://127.0.0.1"):
                raise SettingsError("Base URL must start with https:// (or http://localhost for local models)")
            r = requests.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=20)
    except requests.RequestException as exc:
        return {"ok": False, "detail": f"Couldn't reach the provider: {exc.__class__.__name__}. "
                                       "Check your internet connection or proxy.", "models": []}

    if r.status_code in (401, 403):
        return {"ok": False, "detail": "The provider rejected this key (invalid, revoked or no access).", "models": []}
    if r.status_code == 429:
        return {"ok": False, "detail": "The key works but is being rate-limited right now. Try again shortly.", "models": []}
    if not r.ok:
        return {"ok": False, "detail": f"Provider returned HTTP {r.status_code}.", "models": []}

    available = sorted({m.get("id") for m in (r.json().get("data") or []) if m.get("id")})
    needed = _agent_models(rt, provider)
    missing = [m for m in needed if available and m not in available]
    detail = "Key works."
    if needed:
        detail += (f" Your agents use {', '.join(needed)}: "
                   + ("all available." if not missing else f"NOT available to this key: {', '.join(missing)} "
                                                           "(change the model in config/agents.yaml)."))
    return {"ok": True, "detail": detail, "models": available, "agent_models": needed, "missing_models": missing}


# ----------------------------------------------------------------------------- status / switching
def status(rt: "Runtime") -> dict[str, Any]:
    out = {"mode": "demo" if rt.settings.provider_override == "mock" else "live",
           "override": rt.settings.provider_override, "providers": {}}
    for pid, meta in PROVIDERS.items():
        key = os.environ.get(meta["key_env"])
        out["providers"][pid] = {
            "label": meta["label"], "configured": bool(key), "masked": mask(key),
            "base_url": os.environ.get(meta["base_env"]) if meta.get("base_env") else None,
            "agent_models": _agent_models(rt, pid), "console": meta.get("console"),
        }
    used = sorted({rt.settings.agent_config(a).get("provider") for a in rt.settings.agent_names()})
    out["agents_use"] = used
    return out


def _require_cto(rt: "Runtime", person_id: str | None) -> dict[str, Any]:
    person = rt.settings.person(person_id or "")
    if not person or "CTO" not in person.get("roles", []):
        raise SettingsError("Only the CTO can change AI provider settings")
    return person


def save_key(rt: "Runtime", person_id: str, provider: str, api_key: str, base_url: str | None = None) -> dict[str, Any]:
    _require_cto(rt, person_id)
    result = test_key(rt, provider, api_key, base_url)
    if not result["ok"]:
        raise SettingsError("Not saved: " + result["detail"])
    meta = PROVIDERS[provider]
    write_env_var(meta["key_env"], api_key.strip())
    if provider == "openai_compatible" and base_url:
        write_env_var(meta["base_env"], _clean(base_url, "Base URL"))
    rt.audit.record("settings.api_key_saved", person_id, {"provider": provider, "key": mask(api_key.strip()),
                                                          "test": result["detail"]})
    set_mode(rt, person_id, "live", _audit=False)
    return {**result, "status": status(rt)}


def remove_key(rt: "Runtime", person_id: str, provider: str) -> dict[str, Any]:
    _require_cto(rt, person_id)
    if provider not in PROVIDERS:
        raise SettingsError(f"Unknown provider '{provider}'")
    write_env_var(PROVIDERS[provider]["key_env"], None)
    rt.audit.record("settings.api_key_removed", person_id, {"provider": provider})
    if provider in status(rt)["agents_use"] or provider == "anthropic":
        set_mode(rt, person_id, "demo", _audit=False)
    reset_cache()
    return status(rt)


def set_mode(rt: "Runtime", person_id: str, mode: str, _audit: bool = True) -> dict[str, Any]:
    """live = each agent uses the provider in config (Claude by default); demo = offline mock model."""
    _require_cto(rt, person_id)
    if mode not in ("live", "demo"):
        raise SettingsError("mode must be 'live' or 'demo'")
    if mode == "live":
        rt.settings.provider_override = None
        missing = sorted({rt.settings.agent_config(a).get("provider") for a in rt.settings.agent_names()}
                         & {p for p, m in PROVIDERS.items() if not os.environ.get(m["key_env"])})
        if missing:
            rt.settings.provider_override = "mock"
            raise SettingsError(f"Add and test a key for {', '.join(missing)} first")
    else:
        rt.settings.provider_override = "mock"
    reset_cache()
    if _audit:
        rt.audit.record("settings.mode_changed", person_id, {"mode": mode})
    return status(rt)
