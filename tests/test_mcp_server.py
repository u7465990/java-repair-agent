import pytest

from java_agent import mcp_server


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("JAVA_AGENT_MCP_ROOT", str(tmp_path))
    source = tmp_path / "src" / "main" / "java" / "Foo.java"
    source.parent.mkdir(parents=True)
    source.write_text("package demo;\n\nclass Foo {\n    int value = 1;\n}\n", encoding="utf-8")
    return tmp_path


def test_read_file_has_line_numbers(repo) -> None:
    output = mcp_server.read_file("src/main/java/Foo.java")
    assert "class Foo" in output
    assert output.splitlines()[0].startswith("     1")


def test_read_file_rejects_escape(repo) -> None:
    with pytest.raises(ValueError):
        mcp_server.read_file("../outside.txt")


def test_search_code_finds_symbol(repo) -> None:
    output = mcp_server.search_code("class Foo")
    assert "Foo.java" in output


def test_list_files(repo) -> None:
    output = mcp_server.list_files("**/*.java")
    assert "src/main/java/Foo.java" in output


def test_run_tests_without_build_file(repo) -> None:
    assert mcp_server.run_tests().startswith("ERROR")


def test_test_command_detects_maven(repo) -> None:
    (repo / "pom.xml").write_text("<project/>", encoding="utf-8")
    command = mcp_server._test_command(repo)
    assert command is not None
    assert command[-2:] == ["-q", "test"]
