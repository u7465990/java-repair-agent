"""Durable lifecycle graph: prepare -> agent -> verify -> deliver."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from java_agent.agent.orchestrator import reset_workspace
from java_agent.agent.prompts import system_prompt, user_prompt
from java_agent.agent.react import build_react_agent
from java_agent.audit import DiffAudit
from java_agent.d4j import TestReport
from java_agent.eval.runner import Case, CaseResult, run_baseline
from java_agent.mcp_client import load_mcp_tools
from java_agent.sandbox.base import Sandbox
from java_agent.skills import SkillRegistry, build_skill_tools
from java_agent.tools import ToolContext, build_tools
from java_agent.usage import usage_from_messages
from java_agent.verify import VerifyReport, verify


class RepairState(TypedDict, total=False):
    project: str
    bug: int
    attempt: int
    baseline: dict
    last: dict
    fixed: bool
    patch: str
    status: str
    usage: dict
    started_at: float
    duration_s: float


def _baseline_to_dict(result: CaseResult) -> dict:
    return {
        "compile_ok": result.compile_ok,
        "failing": sorted(result.report.failing),
        "trigger": sorted(result.trigger),
        "output": result.report.output,
    }


def _baseline_from_dict(data: dict, case: Case) -> CaseResult:
    return CaseResult(
        case=case,
        compile_ok=bool(data.get("compile_ok")),
        report=TestReport(
            failing=set(data.get("failing", [])),
            exit_code=0,
            output=data.get("output", ""),
        ),
        trigger=set(data.get("trigger", [])),
    )


def _report_to_dict(report: VerifyReport) -> dict:
    return {
        "ok": report.ok,
        "compile_ok": report.compile_ok,
        "failing": sorted(report.failing),
        "new_failures": sorted(report.new_failures),
        "trigger": sorted(report.trigger),
        "output": report.output,
        "diff_stat": report.diff_stat,
        "kind": report.kind,
        "audit_ok": report.audit.ok,
        "violations": list(report.audit.violations),
    }


def _report_from_dict(data: dict) -> VerifyReport:
    return VerifyReport(
        ok=bool(data.get("ok")),
        compile_ok=bool(data.get("compile_ok")),
        failing=set(data.get("failing", [])),
        new_failures=set(data.get("new_failures", [])),
        trigger=set(data.get("trigger", [])),
        output=data.get("output", ""),
        diff_stat=data.get("diff_stat", ""),
        audit=DiffAudit(
            ok=bool(data.get("audit_ok", True)),
            violations=list(data.get("violations", [])),
        ),
        kind=data.get("kind", "unknown"),
    )


def make_checkpointer(path: str | Path | None):
    """SQLite on disk when a path is given, in-memory otherwise."""
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(target), check_same_thread=False)
        from langgraph.checkpoint.sqlite import SqliteSaver

        return SqliteSaver(connection)
    return InMemorySaver()


def build_repair_graph(
    sandbox: Sandbox,
    model: BaseChatModel,
    *,
    case: Case,
    workdir: str = "/workspace/repo",
    max_attempts: int = 3,
    max_steps: int = 40,
    token_budget: int = 0,
    trace_dir: Path | None = None,
    skill_roots: list[Path] | None = None,
    checkpointer=None,
):
    """Compile the lifecycle graph. Pass a checkpointer to make it durable."""
    registry = SkillRegistry.discover(skill_roots or [Path("skills")])
    mcp_tools = load_mcp_tools()
    checkpointer = checkpointer or InMemorySaver()

    def prepare(state: RepairState) -> dict:
        baseline = run_baseline(case, sandbox, workdir)
        if not baseline.compile_ok:
            raise RuntimeError(f"baseline for {case.key} does not compile")
        return {
            "baseline": _baseline_to_dict(baseline),
            "attempt": 0,
            "status": "running",
            "started_at": time.time(),
            "usage": {"calls": 0, "input_tokens": 0, "output_tokens": 0},
        }

    def run_agent(state: RepairState) -> dict:
        attempt = state.get("attempt", 0) + 1
        baseline = _baseline_from_dict(state["baseline"], case)
        previous = _report_from_dict(state["last"]) if state.get("last") else None

        tools = build_tools(ToolContext(sandbox=sandbox, workdir=workdir))
        tools += build_skill_tools(registry)
        tools += mcp_tools
        agent = build_react_agent(
            model,
            tools,
            system_prompt(workdir, registry.index()),
            max_steps=max_steps,
            keep_messages=8,
            token_budget=token_budget,
        )
        result = agent.invoke(
            {"messages": [HumanMessage(user_prompt(case, baseline, attempt, previous))]},
            config={"recursion_limit": max_steps * 4 + 10},
        )

        if trace_dir is not None:
            path = trace_dir / f"trajectory-{attempt}.jsonl"
            with path.open("w", encoding="utf-8") as handle:
                for message in result["messages"]:
                    handle.write(
                        json.dumps(
                            {
                                "role": getattr(message, "type", "unknown"),
                                "content": str(message.content),
                                "tool_calls": getattr(message, "tool_calls", None),
                            },
                            ensure_ascii=False,
                            default=str,
                        )
                        + "\n"
                    )

        used = usage_from_messages(result["messages"])
        usage = dict(state.get("usage", {}))
        usage["calls"] = usage.get("calls", 0) + used.calls
        usage["input_tokens"] = usage.get("input_tokens", 0) + used.input_tokens
        usage["output_tokens"] = usage.get("output_tokens", 0) + used.output_tokens
        return {"attempt": attempt, "usage": usage}

    def check(state: RepairState) -> dict:
        baseline = _baseline_from_dict(state["baseline"], case)
        report = verify(
            sandbox,
            workdir,
            baseline.report.failing,
            baseline.trigger,
        )
        return {"last": _report_to_dict(report)}

    def reset(state: RepairState) -> dict:
        reset_workspace(sandbox, workdir)
        return {}

    def route_after_verify(state: RepairState) -> str:
        last = state["last"]
        if last.get("ok"):
            return "deliver"
        if state.get("attempt", 0) >= max_attempts:
            return "deliver"
        return "reset"

    def deliver(state: RepairState) -> dict:
        fixed = bool(state["last"].get("ok"))
        patch = ""
        if fixed:
            patch = sandbox.exec(["git", "-C", workdir, "--no-pager", "diff", "HEAD"]).stdout
        return {
            "fixed": fixed,
            "patch": patch,
            "status": "fixed" if fixed else "unsolved",
            "duration_s": time.time() - state.get("started_at", time.time()),
        }

    graph = StateGraph(RepairState)
    graph.add_node("prepare", prepare)
    graph.add_node("agent", run_agent)
    graph.add_node("verify", check)
    graph.add_node("reset", reset)
    graph.add_node("deliver", deliver)

    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "agent")
    graph.add_edge("agent", "verify")
    graph.add_conditional_edges(
        "verify", route_after_verify, {"reset": "reset", "deliver": "deliver"}
    )
    graph.add_edge("reset", "agent")
    graph.add_edge("deliver", END)
    return graph.compile(checkpointer=checkpointer)
