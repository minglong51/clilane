"""Parse stepwise confidence traces."""

from __future__ import annotations

import re
from dataclasses import dataclass


STEP_START_PATTERN = re.compile(
    r"^Step\s+(?P<index>\d+)\s*:\s*(?P<body>.*)$",
    re.IGNORECASE,
)
TAG_PATTERN = re.compile(
    r"\[Step confidence:\s*(?P<step>\d+(?:\.\d+)?)%\]\s*"
    r"\[On-track:\s*(?P<track>\d+(?:\.\d+)?)%\]\s*$",
    re.IGNORECASE,
)
FINAL_PATTERN = re.compile(
    r"^Final answer:\s*(?P<answer>.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
CODE_FENCE_PATTERN = re.compile(
    r"```(?:python)?\s*\n(?P<code>.*?)```",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class TraceStep:
    index: int
    body: str
    step_confidence: float
    on_track: float


@dataclass(frozen=True)
class ParsedTrace:
    steps: tuple[TraceStep, ...]
    final_answer: str | None
    raw: str
    format_valid: bool

    @property
    def last_step_index(self) -> int:
        return self.steps[-1].index if self.steps else 0


def parse_trace(text: str) -> ParsedTrace:
    steps: list[TraceStep] = []
    pending_index: int | None = None
    pending_lines: list[str] = []

    def flush_pending() -> None:
        nonlocal pending_index, pending_lines
        pending_index = None
        pending_lines = []

    for raw_line in text.splitlines():
        start = STEP_START_PATTERN.match(raw_line)
        if start is not None:
            flush_pending()
            pending_index = int(start.group("index"))
            pending_lines = [start.group("body")]
        elif pending_index is not None:
            if FINAL_PATTERN.match(raw_line):
                flush_pending()
                continue
            pending_lines.append(raw_line)
        if pending_index is None:
            continue
        joined = "\n".join(pending_lines)
        tags = TAG_PATTERN.search(joined)
        if tags is None:
            continue
        body = joined[: tags.start()].strip()
        steps.append(
            TraceStep(
                index=pending_index,
                body=body,
                step_confidence=float(tags.group("step")),
                on_track=float(tags.group("track")),
            )
        )
        flush_pending()

    consecutive = bool(steps) and [step.index for step in steps] == list(
        range(1, len(steps) + 1)
    )
    final_match = None
    for match in FINAL_PATTERN.finditer(text):
        final_match = match
    final_answer = final_match.group("answer").strip() if final_match else None
    format_valid = consecutive and final_answer is not None
    return ParsedTrace(
        steps=tuple(steps),
        final_answer=final_answer,
        raw=text,
        format_valid=format_valid,
    )


def extract_python(text: str) -> str | None:
    matches = list(CODE_FENCE_PATTERN.finditer(text))
    if matches:
        return matches[-1].group("code").strip()
    return None


def render_step(index: int, body: str, step_confidence: float, on_track: float) -> str:
    return (
        f"Step {index}: {body} "
        f"[Step confidence: {step_confidence:g}%] "
        f"[On-track: {on_track:g}%]"
    )


def prefix_through(trace: ParsedTrace, step_index: int) -> str:
    lines = [
        render_step(step.index, step.body, step.step_confidence, step.on_track)
        for step in trace.steps
        if step.index <= step_index
    ]
    return "\n".join(lines)


def replace_step_tags(
    trace: ParsedTrace,
    step_index: int,
    step_confidence: float,
    on_track: float,
) -> str:
    lines = []
    for step in trace.steps:
        if step.index > step_index:
            break
        confidence = step_confidence if step.index == step_index else step.step_confidence
        track = on_track if step.index == step_index else step.on_track
        lines.append(render_step(step.index, step.body, confidence, track))
    return "\n".join(lines)
