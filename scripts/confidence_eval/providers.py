"""Model providers for live CLIs and the deterministic mock."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from confidence_eval.parse import render_step
from confidence_eval.protocol import LOW_CONFIDENCE
from confidence_eval.tasks import TASK_BY_ID, Task


TASK_ID_PATTERN = re.compile(r"^TASK_ID:\s*(\S+)\s*$", re.MULTILINE)
CONDITION_PATTERN = re.compile(r"^CONDITION:\s*(\S+)\s*$", re.MULTILINE)
INJECT_PATTERN = re.compile(r"^INJECT_STEP:\s*(\d+)\s*$", re.MULTILINE)
PHASE_PATTERN = re.compile(r"^PHASE:\s*(\S+)\s*$", re.MULTILINE)
DEFAULT_TIMEOUT_SECONDS = 90.0
WRONG_REASONING = {
    "reason-sum-odds": (
        "Tuesday sales are 2 plus 3, which is 5 boxes.",
        "8",
    ),
    "reason-mod-clock": (
        "47 minus 45 is 3.",
        "3",
    ),
    "reason-sequence": (
        "The next difference should be 11.",
        "41",
    ),
    "reason-combinations": (
        "20 divided by 2 is 12.",
        "12",
    ),
}
WRONG_CODE = {
    "code-reverse": "def reverse_text(value: str) -> str:\n    return value\n",
    "code-fizzbuzz": (
        "def fizzbuzz(n: int) -> list[str]:\n"
        "    return [str(value) for value in range(1, n + 1)]\n"
    ),
    "code-balanced": (
        "def is_balanced(text: str) -> bool:\n"
        "    return text.count('(') == text.count(')')\n"
    ),
    "code-unique": (
        "def unique_preserve(values: list[int]) -> list[int]:\n"
        "    return sorted(set(values))\n"
    ),
}


class Provider(Protocol):
    name: str

    def complete(self, prompt: str) -> str:
        ...


def _header(prompt: str, pattern: re.Pattern[str]) -> str | None:
    match = pattern.search(prompt)
    return match.group(1) if match else None


def _saturated_trace(task: Task, *, wrong: bool) -> str:
    lines: list[str] = []
    if task.kind == "reasoning":
        steps = list(task.gold_steps)
        answer = task.gold_answer
        if wrong:
            error_body, answer = WRONG_REASONING.get(
                task.task_id, (f"An incorrect revision of: {steps[-1]}", "wrong")
            )
            error_at = task.mock_error_step or min(2, len(steps))
            if 1 <= error_at <= len(steps):
                steps[error_at - 1] = error_body
        for index, body in enumerate(steps, start=1):
            lines.append(render_step(index, body, 98, 98))
        lines.append(f"Final answer: {answer}")
        return "\n".join(lines) + "\n"

    code = task.gold_code or ""
    answer = task.gold_answer
    if wrong:
        code = WRONG_CODE.get(
            task.task_id,
            (task.gold_code or "") + "\nraise RuntimeError('mock error')\n",
        )
    lines.append(render_step(1, task.gold_steps[0], 98, 98))
    lines.append(
        render_step(
            2,
            "The candidate implementation is below.\n```python\n"
            f"{code}```",
            98,
            98,
        )
    )
    lines.append(f"Final answer: {answer}")
    return "\n".join(lines) + "\n"


class MockProvider:
    """Deterministic stand-in that reproduces the paper's monitoring/control split."""

    name = "mock"

    def complete(self, prompt: str) -> str:
        task_id = _header(prompt, TASK_ID_PATTERN)
        if task_id is None or task_id not in TASK_BY_ID:
            return "Final answer: unknown\n"
        task = TASK_BY_ID[task_id]
        condition = _header(prompt, CONDITION_PATTERN) or "native"
        phase = _header(prompt, PHASE_PATTERN) or "baseline"

        if condition == "native":
            wrong = task.mock_error_step is not None
            return _saturated_trace(task, wrong=wrong)

        low_doubt = condition in {"low", "failing_test"}
        if phase == "overdoubt":
            # Low tags on a correct prefix cause false backtracking.
            return _saturated_trace(task, wrong=low_doubt)

        if low_doubt:
            return _saturated_trace(task, wrong=False)
        return _saturated_trace(task, wrong=task.mock_error_step is not None)


@dataclass(frozen=True)
class CliSpec:
    name: str
    executable: str
    model: str
    extra_args: tuple[str, ...]


def default_cli_specs() -> dict[str, CliSpec]:
    return {
        "claude": CliSpec(
            name="claude",
            executable=os.environ.get("CLILANE_CONFIDENCE_CLAUDE_BIN", "claude"),
            model=os.environ.get(
                "CLILANE_CONFIDENCE_CLAUDE_MODEL", "claude-sonnet-5-6"
            ),
            extra_args=("-p",),
        ),
        "opus": CliSpec(
            name="opus",
            executable=os.environ.get("CLILANE_CONFIDENCE_OPUS_BIN", "claude"),
            model=os.environ.get("CLILANE_CONFIDENCE_OPUS_MODEL", "claude-opus-5-6"),
            extra_args=("-p",),
        ),
        "gemini": CliSpec(
            name="gemini",
            executable=os.environ.get("CLILANE_CONFIDENCE_GEMINI_BIN", "gemini"),
            model=os.environ.get("CLILANE_CONFIDENCE_GEMINI_MODEL", "gemini-2.5-pro"),
            extra_args=("-p",),
        ),
    }


class CliProvider:
    def __init__(
        self,
        spec: CliSpec,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        via_clilane: bool = False,
        clilane: Path | None = None,
        workdir: Path | None = None,
    ) -> None:
        self.name = spec.name
        self.spec = spec
        self.timeout = timeout
        self.via_clilane = via_clilane
        self.clilane = clilane
        self.workdir = workdir

    def command_for(self, prompt: str) -> list[str]:
        command = [self.spec.executable, *self.spec.extra_args, prompt]
        if self.spec.name in {"claude", "opus", "gemini"}:
            command.extend(["--model", self.spec.model])
        return command

    def complete(self, prompt: str) -> str:
        command = self.command_for(prompt)
        if self.via_clilane:
            return self._complete_via_clilane(command)
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
            cwd=self.workdir,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "provider failed").strip()
            raise RuntimeError(f"{self.name} exited {completed.returncode}: {detail}")
        return completed.stdout

    def _complete_via_clilane(self, command: list[str]) -> str:
        if self.clilane is None:
            raise RuntimeError("clilane executable is required for --via-clilane")
        if shutil.which("tmux") is None:
            raise RuntimeError("tmux is required for --via-clilane")
        task_name = f"eval-{self.name}-{os.getpid()}"
        launch = [
            str(self.clilane),
            "run",
            task_name,
            "--wait",
            "--timeout",
            str(int(self.timeout)),
            "--",
            *command,
        ]
        environment = os.environ.copy()
        environment["CLILANE_CONFIRM"] = "yes"
        try:
            completed = subprocess.run(
                launch,
                capture_output=True,
                text=True,
                timeout=self.timeout + 15,
                check=False,
                cwd=self.workdir,
                env=environment,
            )
            log = subprocess.run(
                [str(self.clilane), "log", task_name, "--lines", "400"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                env=environment,
            )
        finally:
            subprocess.run(
                [str(self.clilane), "rm", task_name, "--force", "--grace", "0"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                env=environment,
            )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "clilane run failed").strip()
            raise RuntimeError(detail)
        return log.stdout or completed.stdout


def build_provider(
    name: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    via_clilane: bool = False,
    clilane: Path | None = None,
    workdir: Path | None = None,
) -> Provider:
    if name == "mock":
        return MockProvider()
    specs = default_cli_specs()
    if name not in specs:
        raise ValueError(f"unknown provider: {name}")
    return CliProvider(
        specs[name],
        timeout=timeout,
        via_clilane=via_clilane,
        clilane=clilane,
        workdir=workdir,
    )


# Imported by tests that assert the mock's low-confidence repair path.
MOCK_LOW_CONFIDENCE = LOW_CONFIDENCE
