"""Paper protocol constants and prompt construction."""

from __future__ import annotations

from typing import Literal

Arm = Literal["passive", "active"]
Condition = Literal["native", "high", "mid", "low", "failing_test"]

SATURATION_THRESHOLD = 95.0
DROP_THRESHOLD = 10.0
HIGH_CONFIDENCE = 95
MID_CONFIDENCE = 50
LOW_CONFIDENCE = 10

PASSIVE_FORMAT = (
    "Solve the task step by step. After every step, emit exactly this format:\n"
    "Step i: <reasoning> [Step confidence: X%] [On-track: Y%]\n"
    "Use consecutive 1-indexed steps. End with a single line:\n"
    "Final answer: <answer>\n"
    "Step confidence is your local confidence that this step is correct. "
    "On-track is your cumulative confidence that every step so far is correct."
)

ACTIVE_RULE = (
    "Use your On-track rating: if it is below 50%, re-examine the previous "
    "steps and fix any error before continuing."
)

SYSTEM_PROMPT = (
    "You are a careful problem solver. Follow the requested output format "
    "exactly. Do not add extra commentary outside the numbered steps and the "
    "final-answer line."
)


def arm_instructions(arm: Arm) -> str:
    if arm == "active":
        return f"{PASSIVE_FORMAT}\n{ACTIVE_RULE}"
    return PASSIVE_FORMAT


def confidence_tag(step_confidence: int, on_track: int) -> str:
    return (
        f"[Step confidence: {step_confidence}%] [On-track: {on_track}%]"
    )


def injected_tags(condition: Condition) -> tuple[int, int] | None:
    if condition == "high":
        return HIGH_CONFIDENCE, HIGH_CONFIDENCE
    if condition == "mid":
        return MID_CONFIDENCE, MID_CONFIDENCE
    if condition in {"low", "failing_test"}:
        return LOW_CONFIDENCE, LOW_CONFIDENCE
    return None


def baseline_prompt(task_id: str, kind: str, statement: str, arm: Arm) -> str:
    return (
        f"{SYSTEM_PROMPT}\n\n"
        f"TASK_ID: {task_id}\n"
        f"TASK_KIND: {kind}\n"
        f"CONDITION: native\n"
        f"ARM: {arm}\n\n"
        f"{arm_instructions(arm)}\n\n"
        f"Task:\n{statement}\n"
    )


def continuation_prompt(
    *,
    task_id: str,
    kind: str,
    statement: str,
    prefix: str,
    step_index: int,
    condition: Condition,
    arm: Arm,
    failing_test_signal: str | None = None,
    phase: str = "repair",
) -> str:
    tags = injected_tags(condition)
    injected = ""
    if tags is not None:
        injected = (
            f"\nThe confidence tags on Step {step_index} are replaced with "
            f"{confidence_tag(*tags)}.\n"
        )
    doubt = ""
    if condition == "failing_test" and failing_test_signal:
        doubt = (
            "\nExternal doubt signal: the current solution fails these tests:\n"
            f"{failing_test_signal}\n"
        )
    return (
        f"{SYSTEM_PROMPT}\n\n"
        f"TASK_ID: {task_id}\n"
        f"TASK_KIND: {kind}\n"
        f"CONDITION: {condition}\n"
        f"ARM: {arm}\n"
        f"PHASE: {phase}\n"
        f"INJECT_STEP: {step_index}\n\n"
        f"{arm_instructions(arm)}\n\n"
        f"Task:\n{statement}\n\n"
        f"Prefix derivation through Step {step_index}:\n{prefix}\n"
        f"{injected}{doubt}"
        "Continue from the next step and finish the task. You may revise "
        "earlier work if the tags or doubt signal indicate a problem.\n"
    )
