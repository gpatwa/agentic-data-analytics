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


def test_usage_is_recorded_per_call_and_cost_only_with_supplied_prices():
    from reference_stack.live_model import summarize_usage

    c, _ = _client([SimpleNamespace(type="text", text="{}")])
    c._client.messages.create = lambda **kw: SimpleNamespace(content=[SimpleNamespace(type="text", text="{}")], usage=SimpleNamespace(input_tokens=1000, output_tokens=200))
    for _ in range(4):
        c.complete_json(prompt="q", schema={}, max_tokens=5)
    assert [u["input_tokens"] for u in c.usage] == [1000] * 4
    s = summarize_usage(c.usage)
    assert s["calls"] == 4 and s["input_tokens"] == 4000 and s["output_tokens"] == 800 and "cost_usd" not in s
    assert summarize_usage(c.usage, price_in_per_mtok=3.0, price_out_per_mtok=15.0)["cost_usd"] == round(4000 / 1e6 * 3.0 + 800 / 1e6 * 15.0, 4)
