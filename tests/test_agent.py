import json

from yoraito_core.agent import Agent
from yoraito_core.llm import ChatMessage, ChatResult, ToolCallRequest, Usage
from yoraito_core.skills import SkillIndex
from yoraito_core.tools import ToolRegistry


class FakeChat:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, messages, tools=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def result(text=None, calls=None, cost=0.0):
    return ChatResult(
        ChatMessage(role="assistant", content=text, tool_calls=calls or []),
        Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2, cost_usd=cost),
        "fake",
    )


def registry():
    reg = ToolRegistry()

    @reg.tool(name="add", description="Add", parameters={
        "type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]})
    def add(a, b):
        return a + b

    return reg


def test_tool_then_answer():
    chat = FakeChat([
        result(calls=[ToolCallRequest(id="1", name="add", arguments={"a": 2, "b": 3})]),
        result(text="5"),
    ])
    agent = Agent(chat, registry(), max_steps=4)
    out = agent.run("add 2 and 3")
    assert out.stopped == "final" and out.answer == "5"
    assert any(message.role == "tool" and json.loads(message.content) == 5 for message in out.messages)
    kinds = [event.kind for event in out.events]
    assert "tool" in kinds and "observation" in kinds and "final" in kinds


def test_max_steps():
    chat = FakeChat([result(calls=[ToolCallRequest(id=str(i), name="add", arguments={"a": 1, "b": 1})]) for i in range(3)])
    out = Agent(chat, registry(), max_steps=2).run("loop")
    assert out.stopped == "max_steps"


def test_budget():
    chat = FakeChat([
        result(calls=[ToolCallRequest(id="1", name="add", arguments={"a": 1, "b": 1})], cost=1.0),
        result(text="done"),
    ])
    out = Agent(chat, registry(), max_cost_usd=0.5).run("spend")
    assert out.stopped == "budget"


def test_skill_event_and_system():
    skills = SkillIndex.from_source([{
        "id": "bank-rec", "name": "Bank Rec", "description": "Match bank to ledger",
        "triggers": ["bank reconciliation"], "outputs": ["matches"],
    }])
    chat = FakeChat([result(text="ok")])
    out = Agent(chat, None, skills=skills).run("do a bank reconciliation")
    assert out.skill == "bank-rec"
    assert any(event.kind == "skill" and event.data["id"] == "bank-rec" for event in out.events)
    assert "Bank Rec" in chat.calls[0]["messages"][0].content


def test_error():
    chat = FakeChat([RuntimeError("down")])
    out = Agent(chat, registry()).run("x")
    assert out.stopped == "error"
    assert any(event.kind == "error" for event in out.events)


def test_side_effects_blocked():
    reg = ToolRegistry()
    called = []

    @reg.tool(name="post", description="Post", parameters={"type": "object", "properties": {}}, side_effects=True)
    def post():
        called.append(True)
        return True

    chat = FakeChat([result(calls=[ToolCallRequest(id="1", name="post", arguments={})]), result(text="done")])
    out = Agent(chat, reg).run("post it")
    assert called == []
    assert any(event.kind == "observation" and event.data["ok"] is False for event in out.events)


def test_no_tools_registered():
    chat = FakeChat([result(calls=[ToolCallRequest(id="1", name="add", arguments={})]), result(text="done")])
    out = Agent(chat, None).run("x")
    assert out.stopped == "final"
    tool_messages = [message for message in out.messages if message.role == "tool"]
    assert tool_messages and "no tools" in tool_messages[0].content
