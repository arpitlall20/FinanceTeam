import os

import pytest

from financeteam import ai_settings
from financeteam.ai_settings import SettingsError


class FakeResp:
    def __init__(self, status, data=None):
        self.status_code, self._data = status, data or {}
        self.ok = 200 <= status < 300

    def json(self):
        return self._data


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# my settings\nBC_TENANT_ID=abc\n")
    monkeypatch.setattr(ai_settings, "ENV_PATH", env)
    monkeypatch.setattr(ai_settings, "write_env_var",
                        lambda n, v, path=env, _f=ai_settings.write_env_var: _f(n, v, path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return env


def _models(monkeypatch, status=200, ids=("claude-sonnet-5-5", "claude-opus-5-5")):
    calls = []

    def fake_get(url, **kw):
        calls.append((url, kw))
        return FakeResp(status, {"data": [{"id": i} for i in ids]})
    monkeypatch.setattr(ai_settings.requests, "get", fake_get)
    return calls


GOOD = "sk-ant-api03-" + "x" * 40


def test_test_key_ok_and_checks_agent_models(rt, monkeypatch):
    calls = _models(monkeypatch)
    r = ai_settings.test_key(rt, "anthropic", GOOD)
    assert r["ok"] and "all available" in r["detail"]
    assert calls[0][1]["headers"]["x-api-key"] == GOOD


def test_test_key_flags_missing_models(rt, monkeypatch):
    _models(monkeypatch, ids=("claude-haiku-5-5",))
    r = ai_settings.test_key(rt, "anthropic", GOOD)
    assert r["ok"] and r["missing_models"] == ["claude-opus-5-5", "claude-sonnet-5-5"]


def test_bad_key_is_not_saved(rt, monkeypatch, isolated_env):
    _models(monkeypatch, status=401)
    rt.settings.provider_override = "mock"
    with pytest.raises(SettingsError, match="rejected"):
        ai_settings.save_key(rt, "arpit", "anthropic", GOOD)
    assert "ANTHROPIC_API_KEY" not in isolated_env.read_text()
    assert rt.settings.provider_override == "mock"


def test_save_switches_to_live_keeps_other_lines_and_masks_audit(rt, monkeypatch, isolated_env):
    _models(monkeypatch)
    rt.settings.provider_override = "mock"
    r = ai_settings.save_key(rt, "arpit", "anthropic", GOOD)
    text = isolated_env.read_text()
    assert f"ANTHROPIC_API_KEY={GOOD}" in text and "BC_TENANT_ID=abc" in text and "# my settings" in text
    assert os.environ["ANTHROPIC_API_KEY"] == GOOD
    assert rt.settings.provider_override is None and r["status"]["mode"] == "live"
    assert GOOD not in rt.audit.path.read_text()          # never log the full key
    assert r["status"]["providers"]["anthropic"]["masked"].endswith(GOOD[-4:])
    # replacing the key keeps exactly one line
    ai_settings.save_key(rt, "arpit", "anthropic", GOOD[:-1] + "Z")
    assert isolated_env.read_text().count("ANTHROPIC_API_KEY=") == 1


def test_remove_key_goes_back_to_demo(rt, monkeypatch, isolated_env):
    _models(monkeypatch)
    ai_settings.save_key(rt, "arpit", "anthropic", GOOD)
    st = ai_settings.remove_key(rt, "arpit", "anthropic")
    assert st["mode"] == "demo" and "ANTHROPIC_API_KEY" not in isolated_env.read_text()


def test_live_mode_needs_a_key(rt):
    with pytest.raises(SettingsError, match="Add and test a key"):
        ai_settings.set_mode(rt, "arpit", "live")
    assert rt.settings.provider_override == "mock"


def test_only_cto_and_safe_values(rt, monkeypatch):
    _models(monkeypatch)
    with pytest.raises(SettingsError, match="Only the CTO"):
        ai_settings.save_key(rt, "financial_controller", "anthropic", GOOD)
    with pytest.raises(SettingsError, match="aren't allowed"):
        ai_settings.test_key(rt, "anthropic", "sk-ant\nEVIL=1")
