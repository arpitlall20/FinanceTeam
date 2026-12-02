from types import SimpleNamespace

from financeteam.llm.anthropic_provider import AnthropicProvider


class StrictMessages:
    """Mimics a newer Claude SDK that rejects `temperature`."""
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        if "temperature" in kwargs:
            raise TypeError("Messages.create() got an unexpected keyword argument 'temperature'")
        self.calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="hello")],
                               usage=SimpleNamespace(input_tokens=3, output_tokens=1))


def _provider():
    p = AnthropicProvider()
    p._client = SimpleNamespace(messages=StrictMessages())
    return p


MSG = [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]


def test_no_temperature_sent_by_default():
    p = _provider()
    r = p.complete(system="s", messages=MSG, tools=[], model="claude-sonnet-5-5")
    assert r.text == "hello" and "temperature" not in p._client.messages.calls[0]


def test_retries_without_temperature_if_sdk_rejects_it():
    p = _provider()
    r = p.complete(system="s", messages=MSG, tools=[], model="claude-sonnet-5-5", temperature=0)
    assert r.text == "hello" and len(p._client.messages.calls) == 1


def test_agents_do_not_set_temperature(rt):
    assert all("temperature" not in rt.settings.agent_config(a) for a in rt.settings.agent_names())
