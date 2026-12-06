from fakes import ScriptedChatModel
from langchain_core.messages import AIMessage
from langgraph.types import Command

from java_agent.eval.runner import Case
from java_agent.graph import build_repair_graph
from java_agent.sandbox.base import ExecResult
from java_agent.tools import requires_approval


class GraphSandbox:
    def __init__(self) -> None:
        self.test_calls = 0
        self.calls: list[list[str]] = []

    def exec(self, args, cwd=None, timeout=600) -> ExecResult:
        self.calls.append(list(args))
        command = " ".join(str(arg) for arg in args)
        if "defects4j test" in command:
            self.test_calls += 1
            failing = self.test_calls == 1
            return ExecResult(
                1 if failing else 0,
                "Failing tests: 1\n\t- FooTest::bar\n" if failing else "Failing tests: 0\n",
                "",
            )
        if "defects4j export" in command:
            return ExecResult(0, "FooTest::bar\n", "")
        if "status" in command:
            return ExecResult(0, " M src/main/java/Foo.java\n", "")
        if "--numstat" in command:
            return ExecResult(0, "3\t1\tsrc/main/java/Foo.java\n", "")
        if "diff" in command:
            return ExecResult(0, "diff --git a/Foo.java b/Foo.java\n", "")
        return ExecResult(0, "", "")

    def close(self) -> None:
        return None


def _model() -> ScriptedChatModel:
    def call(name: str, args: dict, call_id: str) -> AIMessage:
        return AIMessage(
            content="",
            tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
        )

    return ScriptedChatModel(
        responses=[
            call("bash", {"command": "git push origin main"}, "c1"),
            call("finish", {"summary": "done"}, "c2"),
        ]
    )


def test_dangerous_commands_need_approval() -> None:
    assert requires_approval("git push origin main")
    assert requires_approval("rm -rf build")
    assert not requires_approval("mvn test")


def test_graph_pauses_then_resumes_on_approval() -> None:
    sandbox = GraphSandbox()
    graph = build_repair_graph(
        sandbox,
        _model(),
        case=Case("Lang", 1),
        max_attempts=1,
        max_steps=5,
    )
    config = {"configurable": {"thread_id": "approval"}}

    paused = graph.invoke({"project": "Lang", "bug": 1}, config)
    assert paused.get("__interrupt__")

    resumed = graph.invoke(Command(resume="approve"), config)
    assert resumed["status"] == "fixed"
    assert any("git push" in " ".join(call) for call in sandbox.calls)
