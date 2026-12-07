"""Command line interface."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated

import typer
from langgraph.types import Command
from rich.console import Console
from rich.table import Table

from java_agent import __version__
from java_agent.d4j import DeprecatedBugError
from java_agent.eval.runner import Case, run_baseline
from java_agent.graph import _report_from_dict, build_repair_graph, make_checkpointer
from java_agent.sandbox.docker import DockerSandbox
from java_agent.usage import Usage

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Java repair agent CLI.")
d4j_app = typer.Typer(no_args_is_help=True, help="Defects4J commands.")
app.add_typer(d4j_app, name="d4j")

console = Console()
DEFAULT_IMAGE = "d4j-runner:2.0"
DEFAULT_WORKDIR = Path("work")


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )


def _docker_ready() -> bool:
    return shutil.which("docker") is not None and _run(["docker", "info"]).returncode == 0


@app.command()
def version() -> None:
    """Show the installed version."""
    console.print(f"java-agent {__version__}")


@app.command()
def doctor() -> None:
    """Check local prerequisites."""
    table = Table(title="Environment check")
    table.add_column("check")
    table.add_column("status")
    table.add_column("detail")

    table.add_row("python", "ok", platform.python_version())
    for name in ("uv", "git"):
        path = shutil.which(name)
        table.add_row(name, "ok" if path else "missing", path or "not on PATH")

    if shutil.which("docker") is None:
        table.add_row("docker", "missing", "not on PATH")
        table.add_row("image", "unknown", DEFAULT_IMAGE)
    else:
        daemon = _run(["docker", "info"]).returncode == 0
        table.add_row(
            "docker",
            "ok" if daemon else "error",
            "daemon reachable" if daemon else "daemon not running: start Docker Desktop",
        )
        image_ok = _run(["docker", "image", "inspect", DEFAULT_IMAGE]).returncode == 0
        table.add_row("image", "ok" if image_ok else "missing", DEFAULT_IMAGE)

    console.print(table)


@d4j_app.command("smoke")
def smoke(
    project: Annotated[str, typer.Option("--project", "-p", help="Defects4J project id.")] = "Lang",
    bug: Annotated[int, typer.Option("--bug", "-b", help="Bug number.")] = 1,
    workdir: Annotated[Path, typer.Option("--workdir", help="Host directory.")] = DEFAULT_WORKDIR,
    image: Annotated[str, typer.Option("--image", help="Sandbox image.")] = DEFAULT_IMAGE,
) -> None:
    """Checkout one bug, compile it and print baseline failing tests."""
    if not _docker_ready():
        console.print("[red]Docker is not available.[/red] Start Docker Desktop and retry.")
        raise typer.Exit(code=1)

    case_dir = (workdir / f"{project}-{bug}").resolve()
    case_dir.mkdir(parents=True, exist_ok=True)
    console.print(f"workspace: {case_dir}")

    sandbox = DockerSandbox(
        image=image,
        host_dir=case_dir,
        name=f"java-agent-{project}-{bug}".lower(),
    )
    try:
        with sandbox:
            console.print(f"checkout {project}-{bug} (this may take a minute)")
            result = run_baseline(Case(project, bug), sandbox, "/workspace/repo")
    except Exception as exc:  # noqa: BLE001 - surface a readable message in the CLI
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    (case_dir / "compile.log").write_text(result.compile_output, encoding="utf-8")
    (case_dir / "baseline-test.log").write_text(result.report.output, encoding="utf-8")

    console.print(f"compile: {'ok' if result.compile_ok else 'failed'}")
    console.print(f"trigger tests: {len(result.trigger)}")
    console.print(f"baseline failing: {len(result.report.failing)}")
    for test_name in sorted(result.report.failing)[:10]:
        console.print(f"  - {test_name}")
    if not result.report.failing:
        console.print("[yellow]No failing tests at baseline; check the bug id.[/yellow]")
        tail = "\n".join(result.report.output.splitlines()[-15:])
        console.print(f"[dim]{tail}[/dim]")

def _load_model(spec: str):
    """Build a chat model, honouring OpenAI-compatible endpoints from env."""
    import os

    from langchain.chat_models import init_chat_model

    if ":" not in spec:
        spec = f"openai:{spec}"
    kwargs = {
        "temperature": float(os.getenv("JAVA_AGENT_TEMPERATURE", "0.1")),
        "max_tokens": int(os.getenv("JAVA_AGENT_MAX_TOKENS", "4096")),
    }
    base_url = os.getenv("JAVA_AGENT_BASE_URL") or os.getenv("LLM_BASE_URL")
    api_key = os.getenv("JAVA_AGENT_API_KEY") or os.getenv("LLM_API_KEY")
    if base_url:
        kwargs["base_url"] = base_url
    if api_key:
        kwargs["api_key"] = api_key
    return init_chat_model(spec, **kwargs)


@app.command()
def run(
    project: Annotated[str, typer.Option("--project", "-p", help="Defects4J project id.")] = "Lang",
    bug: Annotated[int, typer.Option("--bug", "-b", help="Bug number.")] = 1,
    model: Annotated[
        str,
        typer.Option("--model", envvar="JAVA_AGENT_MODEL", help="LangChain model spec."),
    ] = "",
    attempts: Annotated[int, typer.Option("--attempts", help="Agent attempts.")] = 3,
    max_steps: Annotated[int, typer.Option("--max-steps", help="Tool calls per attempt.")] = 40,
    workdir: Annotated[Path, typer.Option("--workdir", help="Host directory.")] = DEFAULT_WORKDIR,
    image: Annotated[str, typer.Option("--image", help="Sandbox image.")] = DEFAULT_IMAGE,
    thread_id: Annotated[str, typer.Option("--thread-id", help="Checkpoint thread id.")] = "",
) -> None:
    """Let the agent fix one bug, then verify the result independently."""
    if not model:
        console.print("[red]--model is required[/red] (or set JAVA_AGENT_MODEL).")
        raise typer.Exit(code=1)
    if not _docker_ready():
        console.print("[red]Docker is not available.[/red] Start Docker Desktop and retry.")
        raise typer.Exit(code=1)

    case_dir = (workdir / f"{project}-{bug}").resolve()
    case_dir.mkdir(parents=True, exist_ok=True)
    sandbox = DockerSandbox(
        image=image,
        host_dir=case_dir,
        name=f"java-agent-{project}-{bug}".lower(),
    )
    thread = thread_id or f"{project}-{bug}"
    try:
        with sandbox:
            chat = _load_model(model)
            graph = build_repair_graph(
                sandbox,
                chat,
                case=Case(project, bug),
                max_attempts=attempts,
                max_steps=max_steps,
                token_budget=int(os.getenv("JAVA_AGENT_TOKEN_BUDGET", "0")),
                trace_dir=case_dir,
                checkpointer=make_checkpointer(case_dir / "checkpoints.sqlite"),
            )
            state = graph.invoke(
                {"project": project, "bug": bug},
                {"configurable": {"thread_id": thread}},
            )
            pending = state.get("__interrupt__") or []
            if pending:
                for item in pending:
                    console.print(f"[yellow]approval required: {item.value}[/yellow]")
                console.print(
                    f"resume with: java-agent resume -p {project} -b {bug} "
                    f"--model {model} --approve"
                )
                raise typer.Exit(code=3)
            last = state.get("last") or {}
            usage = state.get("usage") or {}
            outcome = SimpleNamespace(
                fixed=bool(state.get("fixed")),
                attempts=int(state.get("attempt", 0)),
                patch=state.get("patch", ""),
                usage=Usage(
                    calls=int(usage.get("calls", 0)),
                    input_tokens=int(usage.get("input_tokens", 0)),
                    output_tokens=int(usage.get("output_tokens", 0)),
                ),
                duration_s=float(state.get("duration_s", 0.0)),
                last=_report_from_dict(last) if last else None,
            )
    except typer.Exit:
        raise
    except DeprecatedBugError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=2) from exc
    except Exception as exc:  # noqa: BLE001 - surface a readable message in the CLI
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    (case_dir / "patch.diff").write_text(outcome.patch, encoding="utf-8")
    if outcome.last is not None:
        (case_dir / "verify.log").write_text(outcome.last.output, encoding="utf-8")

    price_in = float(os.getenv("JAVA_AGENT_PRICE_IN", "0") or 0)
    price_out = float(os.getenv("JAVA_AGENT_PRICE_OUT", "0") or 0)
    cost = outcome.usage.cost_usd(price_in, price_out)
    minutes = outcome.duration_s / 60

    report_lines = [
        f"# {project}-{bug} repair report",
        "",
        f"- model: {model}",
        f"- result: {'fixed' if outcome.fixed else 'not fixed'}",
        f"- attempts: {outcome.attempts}",
        f"- duration: {minutes:.1f} min",
        f"- tokens: input {outcome.usage.input_tokens}, output {outcome.usage.output_tokens}, "
        f"total {outcome.usage.total_tokens}",
        f"- estimated cost: {cost:.4f} USD",
        f"- failure kind: {outcome.last.kind if outcome.last else 'n/a'}",
        f"- verify: {outcome.last.summary() if outcome.last else 'n/a'}",
    ]
    (case_dir / "report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    if outcome.fixed:
        console.print(f"[green]fixed in {outcome.attempts} attempt(s)[/green]")
    else:
        console.print(f"[red]not fixed after {outcome.attempts} attempt(s)[/red]")
    if outcome.last is not None:
        console.print(outcome.last.summary())
    console.print(
        f"tokens: in {outcome.usage.input_tokens} / out {outcome.usage.output_tokens} "
        f"| {minutes:.1f} min | cost {cost:.4f} USD"
    )
    console.print(f"patch: {case_dir / 'patch.diff'}")

@app.command()
def resume(
    project: Annotated[str, typer.Option("--project", "-p")] = "Lang",
    bug: Annotated[int, typer.Option("--bug", "-b")] = 1,
    model: Annotated[
        str,
        typer.Option("--model", envvar="JAVA_AGENT_MODEL", help="LangChain model spec."),
    ] = "",
    attempts: Annotated[int, typer.Option("--attempts")] = 3,
    max_steps: Annotated[int, typer.Option("--max-steps")] = 40,
    workdir: Annotated[Path, typer.Option("--workdir")] = DEFAULT_WORKDIR,
    image: Annotated[str, typer.Option("--image")] = DEFAULT_IMAGE,
    thread_id: Annotated[str, typer.Option("--thread-id")] = "",
    approve: Annotated[
        bool, typer.Option("--approve", help="Approve the pending command.")
    ] = False,
) -> None:
    """Resume a run from its SQLite checkpoint after a crash."""
    if not model:
        console.print("[red]--model is required[/red] (or set JAVA_AGENT_MODEL).")
        raise typer.Exit(code=1)
    if not _docker_ready():
        console.print("[red]Docker is not available.[/red]")
        raise typer.Exit(code=1)

    case_dir = (workdir / f"{project}-{bug}").resolve()
    checkpoint = case_dir / "checkpoints.sqlite"
    if not checkpoint.exists():
        console.print(f"[red]no checkpoint at {checkpoint}[/red]")
        raise typer.Exit(code=1)

    thread = thread_id or f"{project}-{bug}"
    sandbox = DockerSandbox(
        image=image,
        host_dir=case_dir,
        name=f"java-agent-{project}-{bug}".lower(),
    )
    try:
        with sandbox:
            chat = _load_model(model)
            graph = build_repair_graph(
                sandbox,
                chat,
                case=Case(project, bug),
                max_attempts=attempts,
                max_steps=max_steps,
                token_budget=int(os.getenv("JAVA_AGENT_TOKEN_BUDGET", "0")),
                trace_dir=case_dir,
                checkpointer=make_checkpointer(checkpoint),
            )
            payload = Command(resume="approve") if approve else None
            state = graph.invoke(payload, {"configurable": {"thread_id": thread}})
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    pending = state.get("__interrupt__") or []
    if pending:
        for item in pending:
            console.print(f"[yellow]approval required: {item.value}[/yellow]")
        console.print("re-run with --approve to allow the command")
        raise typer.Exit(code=3)

    status = state.get("status", "unknown")
    console.print(f"status: {status} (thread {thread})")
    last = state.get("last") or {}
    if last:
        console.print(f"kind: {last.get('kind')}")
    if state.get("patch"):
        (case_dir / "patch.diff").write_text(state["patch"], encoding="utf-8")
        console.print(f"patch: {case_dir / 'patch.diff'}")


@app.command("mcp-tools")
def mcp_tools() -> None:
    """List tools loaded from configured MCP servers."""
    from java_agent.mcp_client import load_mcp_tools

    tools = load_mcp_tools(strict=True)
    if not tools:
        console.print("(no MCP servers configured; see config/mcp.example.yaml)")
        return
    for tool in tools:
        console.print(f"- {tool.name}: {tool.description}")


@app.command()
def mcp() -> None:
    """Start the MCP server over stdio (Cursor / Claude Code)."""
    from java_agent.mcp_server import main as serve

    serve()


