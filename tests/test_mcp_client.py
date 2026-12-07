from java_agent.mcp_client import _wrap, load_config, load_mcp_tools


def test_missing_config_returns_no_tools(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("JAVA_AGENT_MCP_CONFIG", str(tmp_path / "missing.yaml"))
    assert load_mcp_tools() == []


def test_config_expands_environment(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "secret-value")
    path = tmp_path / "mcp.yaml"
    path.write_text(
        """
servers:
  github:
    transport: streamable_http
    url: https://example.test/mcp
    headers:
      Authorization: Bearer $GITHUB_TOKEN
    tools:
      include: [get_issue, search_code]
""",
        encoding="utf-8",
    )

    servers, include = load_config(path)
    assert servers["github"]["headers"]["Authorization"] == "Bearer secret-value"
    assert include == {"get_issue", "search_code"}
    assert "tools" not in servers["github"]


class FakeTool:
    name = "ping"
    description = "ping a server"
    args_schema = None

    async def ainvoke(self, kwargs):
        return "pong"


def test_wrap_prefixes_and_invokes() -> None:
    wrapped = _wrap(FakeTool())
    assert wrapped.name == "mcp__ping"
    assert wrapped.invoke({}) == "pong"
