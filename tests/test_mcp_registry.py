import pytest

from yoraito_core.tools import ToolRegistry


def test_registry_on_an_mcp_server():
    pytest.importorskip("mcp.server.mcpserver")
    from yoraito_core.mcp.server import create_server, register_registry

    registry = ToolRegistry()

    @registry.tool(name="add", description="Add two numbers", parameters={
        "type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
        "required": ["a", "b"]})
    def add(a, b):
        return a + b

    server = create_server("test", "test server")
    assert register_registry(server, registry) == ["add"]
    import asyncio
    tools = asyncio.run(server.list_tools())
    assert tools[0].name == "add"
    assert tools[0].input_schema["required"] == ["a", "b"]
    assert tools[0].input_schema["properties"]["a"]["type"] == "number"
