"""Loads YAML configuration and environment settings."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (no extra dependency). Existing env vars win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text()) or {}


@dataclass
class Settings:
    config_dir: Path
    var_dir: Path
    org: dict[str, Any] = field(default_factory=dict)
    agents: dict[str, Any] = field(default_factory=dict)
    policies: dict[str, Any] = field(default_factory=dict)
    models: dict[str, Any] = field(default_factory=dict)
    integrations: dict[str, Any] = field(default_factory=dict)
    workflows_dir: Path = ROOT / "workflows"
    provider_override: str | None = None

    # ---- helpers -------------------------------------------------------------
    def person(self, person_id: str) -> dict[str, Any] | None:
        return next((p for p in self.org.get("people", []) if p["id"] == person_id), None)

    def people_with_role(self, role: str) -> list[dict[str, Any]]:
        return [p for p in self.org.get("people", []) if role in p.get("roles", [])]

    def agent_config(self, name: str) -> dict[str, Any]:
        defaults = self.agents.get("defaults", {})
        agent = self.agents.get("agents", {}).get(name)
        if agent is None:
            raise KeyError(f"Unknown agent '{name}'. Defined: {list(self.agents.get('agents', {}))}")
        merged = {**defaults, **agent, "name": name}
        if self.provider_override:
            merged["provider"] = self.provider_override
        return merged

    def agent_names(self) -> list[str]:
        return list(self.agents.get("agents", {}).keys())


def load_settings(config_dir: str | Path | None = None, var_dir: str | Path | None = None,
                  provider_override: str | None = None) -> Settings:
    _load_dotenv(ROOT / ".env")
    cdir = Path(config_dir or os.environ.get("FINANCETEAM_CONFIG_DIR") or ROOT / "config")
    vdir = Path(var_dir or os.environ.get("FINANCETEAM_VAR_DIR") or ROOT / "var")
    if not vdir.is_absolute():
        vdir = ROOT / vdir
    vdir.mkdir(parents=True, exist_ok=True)
    return Settings(
        config_dir=cdir,
        var_dir=vdir,
        org=_read_yaml(cdir / "org.yaml"),
        agents=_read_yaml(cdir / "agents.yaml"),
        policies=_read_yaml(cdir / "policies.yaml"),
        models=_read_yaml(cdir / "models.yaml"),
        integrations=_read_yaml(cdir / "integrations.yaml"),
        provider_override=provider_override or os.environ.get("FINANCETEAM_PROVIDER") or None,
    )
