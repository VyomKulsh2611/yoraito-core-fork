import pytest

from yoraito_core.tools import Tool, ToolRegistry, ToolResult


def make_registry():
    registry = ToolRegistry()

    @registry.tool(name="add", description="Add two numbers",
                   parameters={"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                               "required": ["a", "b"]},
                   tags=("math",))
    def add(a, b):
        return a + b

    @registry.tool(name="post", description="Post an entry", parameters={"type": "object", "properties": {}},
                   side_effects=True, read_only=False, tags=("write",))
    def post():
        return {"posted": True}

    @registry.tool(name="explode", description="Raise", parameters={"type": "object", "properties": {}})
    def explode():
        raise ValueError("boom")

    @registry.tool(name="secret", description="Echo", parameters={
        "type": "object", "properties": {"api_key": {"type": "string"}}, "required": ["api_key"]})
    def secret(api_key):
        return api_key

    return registry


def test_schema_styles():
    registry = make_registry()
    mcp = registry.list("mcp")
    assert any(item["name"] == "add" and item["inputSchema"]["required"] == ["a", "b"] for item in mcp)
    openai = registry.list("openai")
    assert openai[0]["type"] == "function"


def test_invoke_success():
    result = make_registry().invoke("add", {"a": 2, "b": 3})
    assert result.ok and result.value == 5
    assert result.call.ok


def test_validation():
    registry = make_registry()
    assert not registry.invoke("add", {"a": 2}).ok
    assert not registry.invoke("add", {"a": "two", "b": 3}).ok
    assert not registry.invoke("missing", {}).ok


def test_side_effect_guard():
    registry = make_registry()
    assert not registry.invoke("post").ok
    assert registry.invoke("post", allow_side_effects=True).ok


def test_handler_error_is_reported():
    result = make_registry().invoke("explode")
    assert not result.ok
    assert "ValueError" in result.error
    assert result.call.ok is False


def test_audit_gets_redacted_arguments():
    seen = []
    make_registry().invoke("secret", {"api_key": "abcd1234"}, on_call=seen.append)
    assert seen and seen[0].arguments["api_key"] == "[REDACTED]"


def test_filter():
    registry = make_registry()
    assert [t["name"] for t in registry.list(tags=["write"])] == ["post"]
    assert "post" not in [t["name"] for t in registry.list(read_only=True)]


def test_duplicate_and_decorator_schema():
    registry = ToolRegistry()
    registry.register(Tool("x", "x", {"type": "object", "properties": {}}, lambda: 1))
    with pytest.raises(ValueError):
        registry.register(Tool("x", "x", {"type": "object", "properties": {}}, lambda: 1))

    registry2 = ToolRegistry()

    @registry2.tool()
    def greet(name: str = "world") -> str:
        """Say hello"""
        return "hello " + name

    schema = registry2.get("greet").parameters
    assert schema["properties"]["name"]["type"] == "string"
    assert schema["required"] == []
