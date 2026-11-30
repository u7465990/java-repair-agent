import pytest

from java_agent.d4j import DeprecatedBugError
from java_agent.eval.runner import Case, run_baseline
from java_agent.sandbox.base import ExecResult


class DeprecatedSandbox:
    def exec(self, args, cwd=None, timeout=600) -> ExecResult:
        return ExecResult(1, "Error: Lang-2 is a deprecated bug\n", "")

    def close(self) -> None:
        return None


def test_deprecated_bug_raises() -> None:
    with pytest.raises(DeprecatedBugError):
        run_baseline(Case("Lang", 2), DeprecatedSandbox(), "/workspace/repo")
