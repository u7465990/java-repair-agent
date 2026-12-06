from fakes import ScriptedChatModel
from langchain_core.messages import AIMessage

from java_agent.eval.runner import Case
from java_agent.graph import build_repair_graph, make_checkpointer
from java_agent.sandbox.base import ExecResult


class GraphSandbox:
    def __init__(self, still_failing: bool = False) -> None:
        self.test_calls = 0
        self.still_failing = still_failing
        self.calls: list[list[str]] = []

    def exec(self, args, cwd=None, timeout=600) -> ExecResult:
        self.calls.append(list(args))
        command = " ".join(str(arg) for arg in args)
        if "defects4j test" in command:
            self.test_calls += 1
            failing = self.test_calls == 1 or self.still_failing
            body = (
                "Failing tests: 1\n\t- org.example.FooTest::bar\n"
                if failing
                else "Failing tests: 0\n"
            )
            return ExecResult(1 if failing else 0, body, "")
        if "defects4j export" in command:
            return ExecResult(0, "org.example.FooTest::bar\n", "")
        if "status" in command:
            return ExecResult(0, " M src/main/java/Foo.java\n", "")
        if "--numstat" in command:
            return ExecResult(0, "4\t1\tsrc/main/java/Foo.java\n", "")
        if "diff" in command:
            return ExecResult(0, "diff --git a/Foo.java b/Foo.java\n", "")
        return ExecResult(0, "", "")

    def close(self) -> None:
        return None


def _finish_model() -> ScriptedChatModel:
    return ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "finish",
                        "args": {"summary": "fixed"},
                        "id": "c1",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    )


def test_graph_fixes_and_delivers_patch() -> None:
    sandbox = GraphSandbox()
    graph = build_repair_graph(
        sandbox,
        _finish_model(),
        case=Case("Lang", 1),
        max_attempts=1,
        max_steps=3,
    )
    state = graph.invoke({"project": "Lang", "bug": 1}, {"configurable": {"thread_id": "t1"}})

    assert state["status"] == "fixed"
    assert state["fixed"]
    assert state["patch"]


def test_graph_reports_unsolved() -> None:
    sandbox = GraphSandbox(still_failing=True)
    graph = build_repair_graph(
        sandbox,
        _finish_model(),
        case=Case("Lang", 1),
        max_attempts=1,
        max_steps=3,
    )
    state = graph.invoke({"project": "Lang", "bug": 1}, {"configurable": {"thread_id": "t2"}})

    assert state["status"] == "unsolved"
    assert not state["fixed"]
    assert state["last"]["kind"] == "trigger_failing"


def test_sqlite_checkpoint_is_written(tmp_path) -> None:
    path = tmp_path / "checkpoints.sqlite"
    graph = build_repair_graph(
        GraphSandbox(),
        _finish_model(),
        case=Case("Lang", 1),
        max_attempts=1,
        max_steps=3,
        checkpointer=make_checkpointer(path),
    )
    graph.invoke({"project": "Lang", "bug": 1}, {"configurable": {"thread_id": "t3"}})

    assert path.exists()
