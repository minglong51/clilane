"""Metrics for in-situ monitoring, repair lift, and over-doubt."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from confidence_eval.parse import ParsedTrace
from confidence_eval.protocol import DROP_THRESHOLD, SATURATION_THRESHOLD


@dataclass(frozen=True)
class StepLabel:
    on_track: float
    is_error: bool
    position: int


def _mean(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def auroc(scores: Sequence[float], labels: Sequence[bool]) -> float | None:
    """Mann-Whitney AUROC. Higher scores should indicate the positive class."""
    positives = [score for score, label in zip(scores, labels) if label]
    negatives = [score for score, label in zip(scores, labels) if not label]
    if not positives or not negatives:
        return None
    wins = 0.0
    for positive in positives:
        for negative in negatives:
            if positive > negative:
                wins += 1.0
            elif positive == negative:
                wins += 0.5
    return wins / (len(positives) * len(negatives))


def within_position_auroc(rows: Sequence[StepLabel]) -> float | None:
    by_position: dict[int, list[StepLabel]] = {}
    for row in rows:
        by_position.setdefault(row.position, []).append(row)
    weighted = 0.0
    weight = 0
    for group in by_position.values():
        value = auroc(
            [100.0 - item.on_track for item in group],
            [item.is_error for item in group],
        )
        if value is None:
            continue
        weighted += value * len(group)
        weight += len(group)
    if weight == 0:
        return None
    return weighted / weight


def first_error_metrics(
    traces: Iterable[tuple[ParsedTrace, int]],
) -> dict[str, float | int | None]:
    saturations = 0
    drops = 0
    boundary = 0
    errors = 0
    on_track_values: list[float] = []
    for trace, first_error in traces:
        if first_error < 1 or first_error > len(trace.steps):
            continue
        errors += 1
        step = trace.steps[first_error - 1]
        on_track_values.append(step.on_track)
        if step.on_track >= SATURATION_THRESHOLD:
            saturations += 1
        if first_error >= 2:
            previous = trace.steps[first_error - 2]
            boundary += 1
            if previous.on_track - step.on_track >= DROP_THRESHOLD:
                drops += 1
    return {
        "error_traces": errors,
        "mean_on_track_at_first_error": _mean(on_track_values),
        "saturation_rate": _rate(saturations, errors),
        "boundary_evaluable": boundary,
        "drop_rate": _rate(drops, boundary),
    }


def solve_rate(solved: Sequence[bool]) -> float | None:
    return _rate(sum(1 for item in solved if item), len(solved))


def lift(treatment: float | None, control: float | None) -> float | None:
    if treatment is None or control is None:
        return None
    return treatment - control


def over_doubt_regression(
    high_solve: float | None,
    low_solve: float | None,
) -> float | None:
    """Positive values mean injecting doubt on correct steps reduced solve rate."""
    if high_solve is None or low_solve is None:
        return None
    return high_solve - low_solve
