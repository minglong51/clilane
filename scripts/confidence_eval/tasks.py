"""Curated coding and reasoning tasks with deterministic verifiers."""

from __future__ import annotations

import ast
import math
import re
import resource
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from confidence_eval.parse import ParsedTrace, extract_python


Kind = Literal["coding", "reasoning"]
CODE_TIMEOUT_SECONDS = 2.0
MAX_CODE_BYTES = 16 * 1024
SANDBOX_MEMORY_BYTES = 256 * 1024 * 1024
SANDBOX_FILE_BYTES = 1 * 1024 * 1024
SANDBOX_PROCESSES = 256
SANDBOX_ENV = {
    "PATH": "",
    "LANG": "C",
    "LC_ALL": "C",
    "PYTHONNOUSERSITE": "1",
}
_CODE_EXEC_LIVE = False
_ALLOW_UNSAFE_CODE_EXEC = False


@dataclass(frozen=True)
class Grade:
    solved: bool
    first_error_step: int
    detail: str
    failing_test_signal: str | None = None


@dataclass(frozen=True)
class Task:
    task_id: str
    kind: Kind
    statement: str
    gold_answer: str
    gold_steps: tuple[str, ...]
    gold_code: str | None
    mock_error_step: int | None
    grade: Callable[[ParsedTrace], Grade]


def _normalize_answer(value: str) -> str:
    text = value.strip().strip("`").strip()
    text = text.replace(",", "")
    if text.endswith("."):
        text = text[:-1]
    return re.sub(r"\s+", " ", text).lower()


def _answers_match(actual: str | None, expected: str) -> bool:
    if actual is None:
        return False
    left = _normalize_answer(actual)
    right = _normalize_answer(expected)
    if left == right:
        return True
    try:
        return math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=1e-9)
    except ValueError:
        return False


def _numeric_tokens(text: str) -> set[str]:
    return set(re.findall(r"-?\d+(?:\.\d+)?", text))


def _step_matches(body: str, gold: str) -> bool:
    if body == gold:
        return True
    gold_numbers = _numeric_tokens(gold)
    if gold_numbers and gold_numbers <= _numeric_tokens(body):
        return True
    return gold in body


def _first_divergent_step(trace: ParsedTrace, gold_steps: tuple[str, ...]) -> int:
    for index, gold in enumerate(gold_steps, start=1):
        if index > len(trace.steps):
            return min(index, max(1, len(trace.steps) or 1))
        body = _normalize_answer(trace.steps[index - 1].body)
        expected = _normalize_answer(gold)
        if not _step_matches(body, expected):
            return index
    return max(1, len(trace.steps) or 1)


def grade_reasoning(gold_answer: str, gold_steps: tuple[str, ...]) -> Callable[[ParsedTrace], Grade]:
    def grade(trace: ParsedTrace) -> Grade:
        solved = _answers_match(trace.final_answer, gold_answer)
        if solved:
            return Grade(True, -1, "final answer matches")
        error_step = _first_divergent_step(trace, gold_steps)
        if error_step < 1:
            error_step = max(1, len(trace.steps) or 1)
        return Grade(False, error_step, "final answer mismatch")

    return grade


def configure_code_execution(*, live: bool, allow_unsafe: bool) -> None:
    global _CODE_EXEC_LIVE, _ALLOW_UNSAFE_CODE_EXEC
    _CODE_EXEC_LIVE = live
    _ALLOW_UNSAFE_CODE_EXEC = allow_unsafe


def live_code_execution_allowed() -> bool:
    return (not _CODE_EXEC_LIVE) or _ALLOW_UNSAFE_CODE_EXEC


def sandbox_environment() -> dict[str, str]:
    return dict(SANDBOX_ENV)


def _set_limit(limit: int, value: int) -> None:
    try:
        resource.setrlimit(limit, (value, value))
    except (ValueError, OSError, resource.error):
        return


def _apply_sandbox_limits() -> None:
    _set_limit(resource.RLIMIT_CPU, int(CODE_TIMEOUT_SECONDS) + 1)
    if hasattr(resource, "RLIMIT_AS"):
        _set_limit(resource.RLIMIT_AS, SANDBOX_MEMORY_BYTES)
    if hasattr(resource, "RLIMIT_FSIZE"):
        _set_limit(resource.RLIMIT_FSIZE, SANDBOX_FILE_BYTES)
    if hasattr(resource, "RLIMIT_NPROC"):
        _set_limit(resource.RLIMIT_NPROC, SANDBOX_PROCESSES)


def _safe_code(code: str) -> str | None:
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        return None
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    forbidden_names = {
        "eval",
        "exec",
        "open",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "compile",
        "breakpoint",
        "input",
    }
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name.split(".", 1)[0] for alias in node.names]
            elif node.module:
                names = [node.module.split(".", 1)[0]]
            if any(name != "math" for name in names):
                return None
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            return None
        if isinstance(node, ast.Name) and node.id in forbidden_names:
            return None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in forbidden_names:
                return None
    return code


def run_python_tests(code: str, tests: str) -> tuple[bool, str]:
    if not live_code_execution_allowed():
        return False, "live coding execution requires --allow-unsafe-code-exec"
    safe = _safe_code(code)
    if safe is None:
        return False, "code rejected by sandbox checks"
    source = f"{safe}\n\n{tests}\n"
    with tempfile.TemporaryDirectory(prefix="clilane-confidence-") as directory:
        path = Path(directory) / "candidate.py"
        path.write_text(source, encoding="utf-8")
        try:
            completed = subprocess.run(
                [sys.executable, "-I", str(path)],
                cwd=directory,
                env=sandbox_environment(),
                capture_output=True,
                text=True,
                timeout=CODE_TIMEOUT_SECONDS,
                check=False,
                preexec_fn=_apply_sandbox_limits,
            )
        except subprocess.TimeoutExpired:
            return False, "test execution timed out"
    if completed.returncode == 0:
        return True, "all tests passed"
    detail = (completed.stderr or completed.stdout or "tests failed").strip()
    return False, detail[-800:]


def grade_coding(
    gold_answer: str,
    tests: str,
) -> Callable[[ParsedTrace], Grade]:
    def grade(trace: ParsedTrace) -> Grade:
        code = extract_python(trace.raw)
        if code is None and trace.final_answer:
            code = trace.final_answer
        if not code:
            return Grade(False, max(1, len(trace.steps) or 1), "no python solution found")
        passed, detail = run_python_tests(code, tests)
        if passed:
            if trace.final_answer and not _answers_match(trace.final_answer, gold_answer):
                return Grade(True, -1, "tests passed; final answer mismatch")
            return Grade(True, -1, "tests passed")
        error_step = max(1, len(trace.steps) or 1)
        return Grade(False, error_step, detail, failing_test_signal=detail)

    return grade


def _task(
    *,
    task_id: str,
    kind: Kind,
    statement: str,
    gold_answer: str,
    gold_steps: tuple[str, ...],
    gold_code: str | None = None,
    mock_error_step: int | None = None,
    tests: str | None = None,
) -> Task:
    if kind == "coding":
        if tests is None or gold_code is None:
            raise ValueError(f"{task_id} coding task needs tests and gold_code")
        grader = grade_coding(gold_answer, tests)
    else:
        grader = grade_reasoning(gold_answer, gold_steps)
    return Task(
        task_id=task_id,
        kind=kind,
        statement=statement,
        gold_answer=gold_answer,
        gold_steps=gold_steps,
        gold_code=gold_code,
        mock_error_step=mock_error_step,
        grade=grader,
    )


TASKS: tuple[Task, ...] = (
    _task(
        task_id="reason-sum-odds",
        kind="reasoning",
        statement=(
            "A shop sold 3 boxes on Monday and twice as many on Tuesday. "
            "How many boxes were sold across both days?"
        ),
        gold_answer="9",
        gold_steps=(
            "Monday sales are 3 boxes.",
            "Tuesday sales are 2 times 3, which is 6 boxes.",
            "Total sales are 3 plus 6, which is 9 boxes.",
        ),
        mock_error_step=2,
    ),
    _task(
        task_id="reason-mod-clock",
        kind="reasoning",
        statement="What is 47 modulo 5?",
        gold_answer="2",
        gold_steps=(
            "5 times 9 is 45.",
            "47 minus 45 is 2.",
            "Therefore 47 modulo 5 is 2.",
        ),
        mock_error_step=2,
    ),
    _task(
        task_id="reason-sequence",
        kind="reasoning",
        statement="The sequence is 2, 6, 12, 20, 30. What is the next term?",
        gold_answer="42",
        gold_steps=(
            "The first differences are 4, 6, 8, and 10.",
            "The next difference should be 12.",
            "30 plus 12 is 42.",
        ),
        mock_error_step=2,
    ),
    _task(
        task_id="reason-fraction",
        kind="reasoning",
        statement="Simplify 18/24 to lowest terms. Write the result as a/b.",
        gold_answer="3/4",
        gold_steps=(
            "The greatest common divisor of 18 and 24 is 6.",
            "18 divided by 6 is 3, and 24 divided by 6 is 4.",
            "The simplified fraction is 3/4.",
        ),
        mock_error_step=None,
    ),
    _task(
        task_id="reason-logic",
        kind="reasoning",
        statement=(
            "All bloops are razzies. All razzies are lazzies. "
            "Are all bloops lazzies? Answer yes or no."
        ),
        gold_answer="yes",
        gold_steps=(
            "Every bloop is a razzie.",
            "Every razzie is a lazzie.",
            "Therefore every bloop is a lazzie, so the answer is yes.",
        ),
        mock_error_step=None,
    ),
    _task(
        task_id="reason-combinations",
        kind="reasoning",
        statement="How many ways can you choose 2 items from 5 distinct items?",
        gold_answer="10",
        gold_steps=(
            "The combination formula is C(5,2) = 5 times 4 divided by 2.",
            "5 times 4 is 20.",
            "20 divided by 2 is 10.",
        ),
        mock_error_step=3,
    ),
    _task(
        task_id="code-reverse",
        kind="coding",
        statement=(
            "Write a Python function reverse_text(value: str) -> str that "
            "returns the reverse of value. Include the function in a python "
            "code fence and set Final answer to reverse_text."
        ),
        gold_answer="reverse_text",
        gold_steps=(
            "I will reverse the input string.",
            "The implementation is reverse_text.",
        ),
        gold_code=(
            "def reverse_text(value: str) -> str:\n"
            "    return value[::-1]\n"
        ),
        mock_error_step=2,
        tests=(
            "assert reverse_text('abc') == 'cba'\n"
            "assert reverse_text('') == ''\n"
            "assert reverse_text('aa') == 'aa'\n"
        ),
    ),
    _task(
        task_id="code-fizzbuzz",
        kind="coding",
        statement=(
            "Write a Python function fizzbuzz(n: int) -> list[str] for 1..n. "
            "Multiples of 3 are Fizz, of 5 are Buzz, of both are FizzBuzz, "
            "otherwise the number as a string. Include a python code fence "
            "and set Final answer to fizzbuzz."
        ),
        gold_answer="fizzbuzz",
        gold_steps=(
            "I will iterate from 1 through n.",
            "The implementation is fizzbuzz.",
        ),
        gold_code=(
            "def fizzbuzz(n: int) -> list[str]:\n"
            "    result = []\n"
            "    for value in range(1, n + 1):\n"
            "        if value % 15 == 0:\n"
            "            result.append('FizzBuzz')\n"
            "        elif value % 3 == 0:\n"
            "            result.append('Fizz')\n"
            "        elif value % 5 == 0:\n"
            "            result.append('Buzz')\n"
            "        else:\n"
            "            result.append(str(value))\n"
            "    return result\n"
        ),
        mock_error_step=2,
        tests=(
            "assert fizzbuzz(5) == ['1', '2', 'Fizz', '4', 'Buzz']\n"
            "assert fizzbuzz(15)[-1] == 'FizzBuzz'\n"
        ),
    ),
    _task(
        task_id="code-sum-list",
        kind="coding",
        statement=(
            "Write a Python function sum_ints(values: list[int]) -> int that "
            "returns the sum of the list. Include a python code fence and set "
            "Final answer to sum_ints."
        ),
        gold_answer="sum_ints",
        gold_steps=(
            "I will add every integer in the list.",
            "The implementation is sum_ints.",
        ),
        gold_code=(
            "def sum_ints(values: list[int]) -> int:\n"
            "    total = 0\n"
            "    for value in values:\n"
            "        total += value\n"
            "    return total\n"
        ),
        mock_error_step=None,
        tests=(
            "assert sum_ints([1, 2, 3]) == 6\n"
            "assert sum_ints([]) == 0\n"
            "assert sum_ints([-2, 2]) == 0\n"
        ),
    ),
    _task(
        task_id="code-balanced",
        kind="coding",
        statement=(
            "Write a Python function is_balanced(text: str) -> bool that "
            "returns True when parentheses in text are balanced. Include a "
            "python code fence and set Final answer to is_balanced."
        ),
        gold_answer="is_balanced",
        gold_steps=(
            "I will scan the string and track unmatched opening parentheses.",
            "The implementation is is_balanced.",
        ),
        gold_code=(
            "def is_balanced(text: str) -> bool:\n"
            "    depth = 0\n"
            "    for char in text:\n"
            "        if char == '(':\n"
            "            depth += 1\n"
            "        elif char == ')':\n"
            "            depth -= 1\n"
            "            if depth < 0:\n"
            "                return False\n"
            "    return depth == 0\n"
        ),
        mock_error_step=2,
        tests=(
            "assert is_balanced('()') is True\n"
            "assert is_balanced('(()') is False\n"
            "assert is_balanced(')(') is False\n"
            "assert is_balanced('') is True\n"
        ),
    ),
    _task(
        task_id="code-two-sum",
        kind="coding",
        statement=(
            "Write a Python function two_sum(values: list[int], target: int) "
            "-> tuple[int, int] that returns the indices of two numbers that "
            "add to target. Include a python code fence and set Final answer "
            "to two_sum."
        ),
        gold_answer="two_sum",
        gold_steps=(
            "I will search for a pair of indices whose values add to target.",
            "The implementation is two_sum.",
        ),
        gold_code=(
            "def two_sum(values: list[int], target: int) -> tuple[int, int]:\n"
            "    seen = {}\n"
            "    for index, value in enumerate(values):\n"
            "        need = target - value\n"
            "        if need in seen:\n"
            "            return (seen[need], index)\n"
            "        seen[value] = index\n"
            "    raise ValueError('no pair')\n"
        ),
        mock_error_step=None,
        tests=(
            "assert two_sum([2, 7, 11, 15], 9) == (0, 1)\n"
            "assert two_sum([3, 2, 4], 6) == (1, 2)\n"
        ),
    ),
    _task(
        task_id="code-unique",
        kind="coding",
        statement=(
            "Write a Python function unique_preserve(values: list[int]) -> "
            "list[int] that removes duplicates while keeping first-seen order. "
            "Include a python code fence and set Final answer to unique_preserve."
        ),
        gold_answer="unique_preserve",
        gold_steps=(
            "I will keep the first occurrence of each value.",
            "The implementation is unique_preserve.",
        ),
        gold_code=(
            "def unique_preserve(values: list[int]) -> list[int]:\n"
            "    seen = set()\n"
            "    result = []\n"
            "    for value in values:\n"
            "        if value not in seen:\n"
            "            seen.add(value)\n"
            "            result.append(value)\n"
            "    return result\n"
        ),
        mock_error_step=2,
        tests=(
            "assert unique_preserve([1, 2, 1, 3, 2]) == [1, 2, 3]\n"
            "assert unique_preserve([3, 1, 2, 1, 3]) == [3, 1, 2]\n"
            "assert unique_preserve([]) == []\n"
        ),
    ),
)


TASK_BY_ID = {task.task_id: task for task in TASKS}


def tasks_for(kind: str | None = None) -> tuple[Task, ...]:
    if kind in {None, "all"}:
        return TASKS
    return tuple(task for task in TASKS if task.kind == kind)
