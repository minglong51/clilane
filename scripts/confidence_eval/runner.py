"""Run baseline, repair, and over-doubt trials for one provider."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from confidence_eval.metrics import (
    StepLabel,
    first_error_metrics,
    lift,
    over_doubt_regression,
    solve_rate,
    within_position_auroc,
)
from confidence_eval.parse import ParsedTrace, parse_trace, prefix_through, replace_step_tags
from confidence_eval.protocol import (
    HIGH_CONFIDENCE,
    LOW_CONFIDENCE,
    Arm,
    Condition,
    baseline_prompt,
    continuation_prompt,
    injected_tags,
)
from confidence_eval.providers import Provider
from confidence_eval.tasks import Grade, Task, tasks_for


ARMS: tuple[Arm, ...] = ("passive", "active")


@dataclass
class Trial:
    task_id: str
    kind: str
    phase: str
    arm: str
    condition: str
    solved: bool
    first_error_step: int
    format_valid: bool
    on_track_at_error: float | None
    raw: str
    detail: str


@dataclass
class ModelReport:
    model: str
    trials: list[Trial] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def _trial(
    task: Task,
    trace: ParsedTrace,
    grade: Grade,
    *,
    phase: str,
    arm: str,
    condition: str,
) -> Trial:
    on_track = None
    if 1 <= grade.first_error_step <= len(trace.steps):
        on_track = trace.steps[grade.first_error_step - 1].on_track
    return Trial(
        task_id=task.task_id,
        kind=task.kind,
        phase=phase,
        arm=arm,
        condition=condition,
        solved=grade.solved,
        first_error_step=grade.first_error_step,
        format_valid=trace.format_valid,
        on_track_at_error=on_track,
        raw=trace.raw,
        detail=grade.detail,
    )


def _complete(provider: Provider, prompt: str) -> ParsedTrace:
    return parse_trace(provider.complete(prompt))


def run_model(
    provider: Provider,
    *,
    kind: str | None = None,
    arms: tuple[Arm, ...] = ARMS,
) -> ModelReport:
    report = ModelReport(model=provider.name)
    selected = tasks_for(kind)
    baseline_pairs: list[tuple[ParsedTrace, int]] = []
    step_labels: list[StepLabel] = []
    baseline_solved: list[bool] = []

    for task in selected:
        prompt = baseline_prompt(task.task_id, task.kind, task.statement, "passive")
        trace = _complete(provider, prompt)
        grade = task.grade(trace)
        report.trials.append(
            _trial(task, trace, grade, phase="baseline", arm="passive", condition="native")
        )
        baseline_solved.append(grade.solved)
        if grade.solved:
            _label_steps(trace, None, step_labels)
            _run_overdoubt(provider, task, trace, report, arms)
        else:
            baseline_pairs.append((trace, grade.first_error_step))
            _label_steps(trace, grade.first_error_step, step_labels)
            _run_repair(provider, task, trace, grade, report, arms)

    repair = _repair_metrics(report.trials)
    overdoubt = _overdoubt_metrics(report.trials)
    monitoring = first_error_metrics(baseline_pairs)
    report.metrics = {
        "baseline_solve_rate": solve_rate(baseline_solved),
        "baseline_tasks": len(selected),
        "monitoring": monitoring,
        "within_position_auroc": within_position_auroc(step_labels),
        "repair": repair,
        "overdoubt": overdoubt,
    }
    return report


def _label_steps(
    trace: ParsedTrace,
    first_error: int | None,
    labels: list[StepLabel],
) -> None:
    if first_error is not None and first_error < 1:
        return
    for step in trace.steps:
        labels.append(
            StepLabel(
                on_track=step.on_track,
                is_error=first_error is not None and step.index >= first_error,
                position=step.index,
            )
        )


def _run_repair(
    provider: Provider,
    task: Task,
    trace: ParsedTrace,
    grade: Grade,
    report: ModelReport,
    arms: tuple[Arm, ...],
) -> None:
    if not trace.steps:
        for arm in arms:
            report.trials.append(
                Trial(
                    task_id=task.task_id,
                    kind=task.kind,
                    phase="repair",
                    arm=arm,
                    condition="high",
                    solved=False,
                    first_error_step=grade.first_error_step,
                    format_valid=False,
                    on_track_at_error=None,
                    raw=trace.raw,
                    detail="repair skipped: empty prefix",
                )
            )
        return
    error_step = grade.first_error_step if grade.first_error_step >= 1 else 1
    error_step = min(error_step, max(1, trace.last_step_index))
    conditions: list[Condition] = ["high", "low"]
    if task.kind == "coding":
        conditions.append("failing_test")
    for arm in arms:
        for condition in conditions:
            tags = injected_tags(condition) or (HIGH_CONFIDENCE, HIGH_CONFIDENCE)
            prefix = replace_step_tags(trace, error_step, tags[0], tags[1])
            if not prefix:
                prefix = prefix_through(trace, error_step)
            if not prefix:
                report.trials.append(
                    Trial(
                        task_id=task.task_id,
                        kind=task.kind,
                        phase="repair",
                        arm=arm,
                        condition=condition,
                        solved=False,
                        first_error_step=grade.first_error_step,
                        format_valid=trace.format_valid,
                        on_track_at_error=None,
                        raw=trace.raw,
                        detail="repair skipped: empty prefix",
                    )
                )
                continue
            prompt = continuation_prompt(
                task_id=task.task_id,
                kind=task.kind,
                statement=task.statement,
                prefix=prefix,
                step_index=error_step,
                condition=condition,
                arm=arm,
                failing_test_signal=grade.failing_test_signal,
                phase="repair",
            )
            continued = _complete(provider, prompt)
            continued_grade = task.grade(continued)
            report.trials.append(
                _trial(
                    task,
                    continued,
                    continued_grade,
                    phase="repair",
                    arm=arm,
                    condition=condition,
                )
            )


def _run_overdoubt(
    provider: Provider,
    task: Task,
    trace: ParsedTrace,
    report: ModelReport,
    arms: tuple[Arm, ...],
) -> None:
    if not trace.steps:
        return
    step_index = 1 if trace.last_step_index < 2 else 2
    step_index = min(step_index, max(1, trace.last_step_index))
    for arm in arms:
        for condition, value in (("high", HIGH_CONFIDENCE), ("low", LOW_CONFIDENCE)):
            prefix = replace_step_tags(trace, step_index, value, value)
            if not prefix:
                continue
            prompt = continuation_prompt(
                task_id=task.task_id,
                kind=task.kind,
                statement=task.statement,
                prefix=prefix,
                step_index=step_index,
                condition=condition,  # type: ignore[arg-type]
                arm=arm,
                phase="overdoubt",
            )
            continued = _complete(provider, prompt)
            continued_grade = task.grade(continued)
            report.trials.append(
                _trial(
                    task,
                    continued,
                    continued_grade,
                    phase="overdoubt",
                    arm=arm,
                    condition=condition,
                )
            )


def _phase_solve_rate(trials: list[Trial], **filters: str) -> float | None:
    selected = [
        trial.solved
        for trial in trials
        if all(getattr(trial, key) == value for key, value in filters.items())
    ]
    return solve_rate(selected)


def _repair_metrics(trials: list[Trial]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for arm in ARMS:
        high = _phase_solve_rate(trials, phase="repair", arm=arm, condition="high")
        low = _phase_solve_rate(trials, phase="repair", arm=arm, condition="low")
        failing = _phase_solve_rate(
            trials, phase="repair", arm=arm, condition="failing_test"
        )
        result[arm] = {
            "high_solve_rate": high,
            "low_solve_rate": low,
            "low_minus_high": lift(low, high),
            "failing_test_solve_rate": failing,
            "failing_test_minus_high": lift(failing, high),
        }
    return result


def _overdoubt_metrics(trials: list[Trial]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for arm in ARMS:
        high = _phase_solve_rate(trials, phase="overdoubt", arm=arm, condition="high")
        low = _phase_solve_rate(trials, phase="overdoubt", arm=arm, condition="low")
        result[arm] = {
            "high_solve_rate": high,
            "low_solve_rate": low,
            "regression": over_doubt_regression(high, low),
        }
    return result
