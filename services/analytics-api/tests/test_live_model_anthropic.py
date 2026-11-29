import pytest

pytest.importorskip("anthropic")  # an optional, evaluation-only dependency: CI does not install it

from types import SimpleNamespace

from reference_stack.live_model import AnthropicStructuredClient


class _Messages:
    def __init__(self, content):
        self.content, self.kwargs = content, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(content=self.content)


def _client(content):
    m = _Messages(content)
    return AnthropicStructuredClient(SimpleNamespace(messages=m), model="claude-test"), m


def test_returns_the_parsed_json_object():
    c, m = _client([SimpleNamespace(type="text", text='```json\n{"metrics": ["order_count"]}\n```')])
    assert c.complete_json(prompt="q", schema={"type": "object"}, max_tokens=50) == {"metrics": ["order_count"]}
    assert "tool_choice" not in m.kwargs and "temperature" not in m.kwargs


def test_text_only_reply_is_returned_as_text_for_the_node_to_reject():
    c, _ = _client([SimpleNamespace(type="text", text="no")])
    assert c.complete_json(prompt="q", schema={}, max_tokens=5) == "no"
