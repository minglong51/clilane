"""JSON and Markdown reports, plus baseline regression diffs."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from confidence_eval import PAPER_ID, PAPER_TITLE, SCHEMA_VERSION
from confidence_eval.runner import ModelReport


REGRESSION_SOLVE_DROP = 0.05
REGRESSION_LIFT_DROP = 0.05
REGRESSION_OVERDOUBT_RISE = 0.05


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def model_payload(report: ModelReport) -> dict[str, Any]:
    return {
        "model": report.model,
        "metrics": report.metrics,
        "trials": [
            {
                "task_id": trial.task_id,
                "kind": trial.kind,
                "phase": trial.phase,
                "arm": trial.arm,
                "condition": trial.condition,
                "solved": trial.solved,
                "first_error_step": trial.first_error_step,
                "format_valid": trial.format_valid,
                "on_track_at_error": trial.on_track_at_error,
                "detail": trial.detail,
            }
            for trial in report.trials
        ],
    }


def build_report(
    models: list[ModelReport],
    *,
    generated_at: str | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "paper": {"id": PAPER_ID, "title": PAPER_TITLE},
        "generated_at": generated_at or utc_now(),
        "models": {report.model: model_payload(report) for report in models},
        "regression": {"flagged": False, "reasons": []},
    }
    if baseline is not None:
        payload["regression"] = diff_against_baseline(payload, baseline)
        payload["baseline_generated_at"] = baseline.get("generated_at")
    return payload


def _metric(model: dict[str, Any], *path: str) -> float | None:
    current: Any = model.get("metrics", {})
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    if isinstance(current, (int, float)):
        return float(current)
    return None


def diff_against_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    diffs: dict[str, Any] = {}
    current_models = current.get("models", {})
    baseline_models = baseline.get("models", {})
    for name, model in current_models.items():
        previous = baseline_models.get(name)
        if previous is None:
            diffs[name] = {"status": "new-model"}
            continue
        model_diff: dict[str, Any] = {}
        solve_now = _metric(model, "baseline_solve_rate")
        solve_then = _metric(previous, "baseline_solve_rate")
        if solve_now is not None and solve_then is not None:
            delta = solve_now - solve_then
            model_diff["baseline_solve_rate_delta"] = delta
            if delta < -REGRESSION_SOLVE_DROP:
                reasons.append(
                    f"{name}: baseline solve rate dropped by {abs(delta):.3f}"
                )
        for arm in ("passive", "active"):
            lift_now = _metric(model, "repair", arm, "low_minus_high")
            lift_then = _metric(previous, "repair", arm, "low_minus_high")
            if lift_now is not None and lift_then is not None:
                delta = lift_now - lift_then
                model_diff[f"{arm}_repair_lift_delta"] = delta
                if delta < -REGRESSION_LIFT_DROP:
                    reasons.append(
                        f"{name}: {arm} repair lift dropped by {abs(delta):.3f}"
                    )
            over_now = _metric(model, "overdoubt", arm, "regression")
            over_then = _metric(previous, "overdoubt", arm, "regression")
            if over_now is not None and over_then is not None:
                delta = over_now - over_then
                model_diff[f"{arm}_overdoubt_delta"] = delta
                if delta > REGRESSION_OVERDOUBT_RISE:
                    reasons.append(
                        f"{name}: {arm} over-doubt regression rose by {delta:.3f}"
                    )
        diffs[name] = model_diff
    return {"flagged": bool(reasons), "reasons": reasons, "models": diffs}


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        f"# Confidence-tag evaluation ({payload['paper']['id']})",
        "",
        payload["paper"]["title"],
        "",
        f"Generated at: `{payload['generated_at']}`",
        "",
    ]
    regression = payload.get("regression") or {}
    if regression.get("flagged"):
        lines.append("**Regression flagged.**")
        for reason in regression.get("reasons", []):
            lines.append(f"- {reason}")
        lines.append("")
    elif payload.get("baseline_generated_at"):
        lines.append(
            f"No regression versus baseline `{payload['baseline_generated_at']}`."
        )
        lines.append("")
    for name, model in payload.get("models", {}).items():
        metrics = model["metrics"]
        monitoring = metrics.get("monitoring", {})
        lines.extend(
            [
                f"## {name}",
                "",
                f"- Baseline solve rate: {_fmt(metrics.get('baseline_solve_rate'))}",
                (
                    "- First-error on-track saturation (>=95%): "
                    f"{_fmt(monitoring.get('saturation_rate'))}"
                ),
                (
                    "- First-error confidence drop (>=10 pt): "
                    f"{_fmt(monitoring.get('drop_rate'))}"
                ),
                (
                    "- Mean on-track at first error: "
                    f"{_fmt(monitoring.get('mean_on_track_at_first_error'))}"
                ),
                (
                    "- Within-position AUROC: "
                    f"{_fmt(metrics.get('within_position_auroc'))}"
                ),
                "",
                "| Arm | High repair | Low repair | Low-High lift | Failing-test repair | Over-doubt regression |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for arm in ("passive", "active"):
            repair = metrics.get("repair", {}).get(arm, {})
            over = metrics.get("overdoubt", {}).get(arm, {})
            lines.append(
                "| {arm} | {high} | {low} | {lift} | {fail} | {over} |".format(
                    arm=arm,
                    high=_fmt(repair.get("high_solve_rate")),
                    low=_fmt(repair.get("low_solve_rate")),
                    lift=_fmt(repair.get("low_minus_high")),
                    fail=_fmt(repair.get("failing_test_solve_rate")),
                    over=_fmt(over.get("regression")),
                )
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def write_reports(payload: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "report.json"
    markdown_path = output_dir / "report.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(payload), encoding="utf-8")
    return json_path, markdown_path


def load_report(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("report must be a JSON object")
    return payload
