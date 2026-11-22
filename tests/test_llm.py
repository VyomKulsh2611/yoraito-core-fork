import json

import pytest

from yoraito_core.aiboundary import Boundary, Policy
from yoraito_core.llm import (
    ChatMessage,
    LLMCircuitOpen,
    LLMError,
    LLMResponseError,
    LLM,
    ProviderConfig,
    ToolCallRequest,
)


def fake_transport(responses, calls=None):
    queue = list(responses)
    calls = calls if calls is not None else []

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": headers, "body": body, "timeout": timeout})
        return queue.pop(0)

    return transport, calls


OPENAI = (200, {
    "model": "gpt-test",
    "choices": [{"message": {"role": "assistant", "content": "hello"}}],
    "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
})


def test_openai_chat_and_cost():
    transport, calls = fake_transport([OPENAI])
    llm = LLM(ProviderConfig(name="openai", model="gpt-test", api_key="k"),
              transport=transport, prices={"gpt-test": (2.0, 4.0)})
    result = llm.chat([{"role": "user", "content": "hi"}])
    assert result.text == "hello"
    assert result.usage.prompt_tokens == 1000 and result.usage.completion_tokens == 500
    assert result.usage.cost_usd == pytest.approx(0.004)
    assert calls[0]["url"].endswith("/v1/chat/completions")
    assert calls[0]["headers"]["authorization"] == "Bearer k"
    assert calls[0]["body"]["model"] == "gpt-test"


def test_tool_calls_parse():
    transport, _ = fake_transport([(200, {
        "choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "add", "arguments": json.dumps({"a": 1, "b": 2})}}
        ]}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })])
    result = LLM(ProviderConfig(model="m"), transport=transport).chat([{"role": "user", "content": "go"}])
    assert result.tool_calls == [ToolCallRequest(id="c1", name="add", arguments={"a": 1, "b": 2})]


def test_retry_then_success():
    sleeps = []
    transport, calls = fake_transport([(500, {}), OPENAI])
    llm = LLM(ProviderConfig(model="m", max_retries=1), transport=transport, sleep=sleeps.append)
    assert llm.chat([{"role": "user", "content": "hi"}]).text == "hello"
    assert len(calls) == 2 and sleeps


def test_4xx_does_not_retry():
    transport, calls = fake_transport([(400, {"error": {"message": "bad"}})])
    llm = LLM(ProviderConfig(model="m", max_retries=3), transport=transport, sleep=lambda _: None)
    with pytest.raises(LLMResponseError):
        llm.chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 1


def test_circuit_breaker():
    now = [0.0]
    transport, _ = fake_transport([(500, {}), (500, {})])
    llm = LLM(ProviderConfig(model="m", max_retries=0, failure_threshold=1, cooldown_seconds=30),
              transport=transport, clock=lambda: now[0])
    with pytest.raises(LLMError):
        llm.chat([{"role": "user", "content": "hi"}])
    with pytest.raises(LLMCircuitOpen):
        llm.chat([{"role": "user", "content": "hi"}])
    now[0] = 31
    # after the cooldown the circuit closes and the next call is attempted
    with pytest.raises(LLMError):
        llm.chat([{"role": "user", "content": "hi"}])


def test_anthropic_payload_and_parse():
    transport, calls = fake_transport([(200, {
        "model": "claude-test",
        "content": [{"type": "text", "text": "hi"}, {"type": "tool_use", "id": "t1", "name": "add", "input": {"a": 1}}],
        "usage": {"input_tokens": 10, "output_tokens": 5},
    })])
    llm = LLM(ProviderConfig(name="anthropic", model="claude-test", api_key="k"), transport=transport)
    messages = [ChatMessage(role="system", content="rules"), ChatMessage(role="user", content="hi")]
    result = llm.chat(messages)
    assert result.text == "hi" and result.tool_calls[0].name == "add"
    body = calls[0]["body"]
    assert body["system"] == "rules"
    assert calls[0]["url"].endswith("/v1/messages")
    assert calls[0]["headers"]["x-api-key"] == "k"


def test_json_mode_and_chat_json():
    transport, calls = fake_transport([(200, {
        "choices": [{"message": {"role": "assistant", "content": '{"ok": true}'}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })])
    llm = LLM(ProviderConfig(model="m"), transport=transport)
    assert llm.chat_json([{"role": "user", "content": "json"}]) == {"ok": True}
    assert calls[0]["body"]["response_format"] == {"type": "json_object"}


def test_boundary_blocks_and_redacts():
    transport, calls = fake_transport([OPENAI])
    boundary = Boundary(Policy(allowed_providers=frozenset({"anthropic"})))
    llm = LLM(ProviderConfig(name="openai", model="m"), transport=transport, boundary=boundary)
    with pytest.raises(Exception):
        llm.chat([{"role": "user", "content": "hi"}])

    boundary = Boundary(Policy(max_cost_usd=0.001))
    transport, calls = fake_transport([OPENAI])
    llm = LLM(ProviderConfig(name="openai", model="gpt-test"), transport=transport,
              boundary=boundary, prices={"gpt-test": (2.0, 4.0)})
    with pytest.raises(Exception):
        llm.chat([{"role": "user", "content": "email ana@example.com"}])
    assert "ana@example.com" not in json.dumps(calls[0]["body"])


def test_get_llm_call():
    transport, _ = fake_transport([OPENAI, (200, {
        "choices": [{"message": {"role": "assistant", "content": '{"ok": true}'}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1}})])
    llm = LLM(ProviderConfig(model="m"), transport=transport)
    call = llm.get_llm_call("You are a controller")
    assert call("hello") == "hello"
    json_call = llm.get_json_call("Return JSON")
    assert json_call("hello") == {"ok": True}
