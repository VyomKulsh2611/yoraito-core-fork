import json

from yoraito_core.llm import ChatMessage
from yoraito_core.llm_litellm import LiteLLMClient


def test_litellm_adapter_with_fake_completion():
    captured = {}

    def completion(**kwargs):
        captured.update(kwargs)
        return {
            "model": "vendor/model",
            "choices": [{"message": {"role": "assistant", "content": "hi", "tool_calls": [
                {"id": "c1", "function": {"name": "add", "arguments": json.dumps({"a": 1})}}
            ]}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            "_hidden_params": {"response_cost": 0.002},
        }

    client = LiteLLMClient("vendor/model", completion=completion)
    result = client.chat([ChatMessage(role="user", content="hi")],
                         tools=[{"type": "function", "function": {"name": "add", "parameters": {}}}])
    assert result.text == "hi"
    assert result.tool_calls[0].name == "add"
    assert result.usage.cost_usd == 0.002
    assert captured["model"] == "vendor/model"
    assert captured["tools"][0]["function"]["name"] == "add"


def test_litellm_object_response():
    from types import SimpleNamespace

    def completion(**kwargs):
        return SimpleNamespace(
            model="m",
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=[]))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=2),
            _hidden_params={},
        )

    client = LiteLLMClient("m", completion=completion)
    assert client.chat([{"role": "user", "content": "hi"}]).usage.total_tokens == 3
