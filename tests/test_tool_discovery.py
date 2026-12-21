"""Tests for static discovery of agent tool declarations."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openeval.tool_discovery import discover_python_tools


class TestStaticToolDiscovery(unittest.TestCase):
    def test_discovers_common_framework_schemas_without_executing_module(self) -> None:
        source = '''
raise RuntimeError("module code must not execute")

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "openai_search",
            "description": "Search items.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "name": "claude_search",
        "description": "Search with Anthropic schema.",
        "input_schema": {
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
            "required": ["query"],
        },
    },
]

def get_weather(city: str):
    """Look up weather for a city."""

class Agent:
    pass

agent = Agent(tools=[get_weather])

FunctionDeclaration(
    name="google_search",
    description="Search using a Google function declaration.",
    parameters={"type": "OBJECT", "properties": {"term": {"type": "STRING"}}},
)

def lookup_record(record_id: int):
    """Look up a record."""

StructuredTool.from_function(func=lookup_record, name="lookup_record")

@tool("decorated_tool")
def decorate(value: bool = False):
    """A decorated function tool."""
'''
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "agent.py").write_text(source, encoding="utf-8")

            result = discover_python_tools(root, "agent:Agent")

        tools = {tool["name"]: tool for tool in result.tools}
        self.assertEqual(
            set(tools),
            {
                "claude_search",
                "decorated_tool",
                "get_weather",
                "google_search",
                "lookup_record",
                "openai_search",
            },
        )
        self.assertEqual(
            tools["claude_search"]["parameters"]["properties"]["query"]["type"],
            "string",
        )
        self.assertEqual(
            tools["get_weather"]["parameters"]["required"],
            ["city"],
        )
        self.assertEqual(
            tools["decorated_tool"]["parameters"]["properties"]["value"]["type"],
            "boolean",
        )
        self.assertEqual(
            tools["decorated_tool"]["parameters"].get("required", []),
            [],
        )

    def test_extracts_langchain_args_schema_fields_from_tool_class(self) -> None:
        source = '''
class SearchArgs(BaseModel):
    query: str = Field(description="Search phrase.")
    limit: int = 10

class SearchTool(BaseTool):
    name = "search"
    description = "Search records."
    args_schema = SearchArgs
'''
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "agent.py").write_text(source, encoding="utf-8")

            result = discover_python_tools(root, "agent:SearchTool")

        self.assertEqual(len(result.tools), 1)
        tool = result.tools[0]
        self.assertEqual(tool["name"], "search")
        self.assertEqual(tool["parameters"]["required"], ["query"])
        self.assertEqual(
            tool["parameters"]["properties"]["limit"]["type"],
            "integer",
        )

    def test_discovers_mock_tools_only_when_test_path_is_explicitly_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "agent.py").write_text("class Agent:\n    pass\n", encoding="utf-8")
            test_tools = root / "tests"
            test_tools.mkdir()
            (test_tools / "mock_tools.py").write_text(
                '''
class MockTool:
    pass

class SearchTool(MockTool):
    name = "search"
    description = "Search mock records."
    parameters = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }
''',
                encoding="utf-8",
            )

            default_result = discover_python_tools(root, "agent:Agent")
            explicit_result = discover_python_tools(
                root,
                "agent:Agent",
                scan_paths=[Path("tests")],
            )

        self.assertEqual(default_result.tools, [])
        self.assertEqual([tool["name"] for tool in explicit_result.tools], ["search"])

    def test_rejects_missing_entry_point_attribute(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "agent.py").write_text("class Agent:\n    pass\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "was not found"):
                discover_python_tools(root, "agent:missing")


if __name__ == "__main__":
    unittest.main()
