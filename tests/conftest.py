import pytest

from financeteam.config import load_settings
from financeteam.llm.registry import reset_cache
from financeteam.runtime import build_runtime


@pytest.fixture
def rt(tmp_path):
    reset_cache()
    settings = load_settings(var_dir=tmp_path / "var", provider_override="mock")
    return build_runtime(settings)


@pytest.fixture
def real_person_org(rt):
    """Fill the controller placeholder so dual control can be satisfied."""
    for p in rt.settings.org["people"]:
        if p["id"] == "controller":
            p["placeholder"] = False
            p["name"] = "Test Controller"
    return rt
