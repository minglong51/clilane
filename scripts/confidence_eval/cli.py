"""CLI for the confidence-tag evaluation harness."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from confidence_eval.providers import build_provider
from confidence_eval.tasks import configure_code_execution
from confidence_eval.report import (
    build_report,
    diff_against_baseline,
    load_report,
    render_markdown,
    utc_now,
    write_reports,
)
from confidence_eval.runner import run_model


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CLILANE = ROOT / "bin" / "clilane"
DEFAULT_MODELS = ("mock",)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Measure in-situ confidence monitoring versus injected-uncertainty "
            "repair, following arXiv:2611.31228."
        )
    )
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run the evaluation suite")
    run.add_argument(
        "--models",
        default="mock",
        help="comma-separated models: mock,claude,gemini,opus (default: mock)",
    )
    run.add_argument(
        "--kind",
        choices=("all", "coding", "reasoning"),
        default="all",
        help="task subset (default: all)",
    )
    run.add_argument(
        "--out",
        type=Path,
        help="directory for report.json and report.md",
    )
    run.add_argument(
        "--baseline",
        type=Path,
        help="previous report.json used for regression diffs",
    )
    run.add_argument(
        "--via-clilane",
        action="store_true",
        help="launch live provider CLIs through clilane run --wait",
    )
    run.add_argument(
        "--clilane",
        type=Path,
        default=DEFAULT_CLILANE,
        help="clilane executable (default: bin/clilane)",
    )
    run.add_argument(
        "--timeout",
        type=float,
        default=90.0,
        help="per-call provider timeout in seconds (default: 90)",
    )
    run.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="exit 1 when the baseline diff flags a regression",
    )
    run.add_argument(
        "--check",
        action="store_true",
        help="run the mock suite and assert the paper pattern holds",
    )
    run.add_argument(
        "--allow-unsafe-code-exec",
        action="store_true",
        help=(
            "allow live model coding solutions to run in the local verifier; "
            "mock --check never needs this flag"
        ),
    )

    compare = sub.add_parser("compare", help="diff two report.json files")
    compare.add_argument("--current", type=Path, required=True)
    compare.add_argument("--baseline", type=Path, required=True)
    compare.add_argument("--fail-on-regression", action="store_true")

    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] not in {"run", "compare", "-h", "--help"}:
        arguments = ["run", *arguments]
    return parser.parse_args(arguments)


def _models(value: str) -> list[str]:
    names = [item.strip() for item in value.split(",") if item.strip()]
    if not names:
        raise ValueError("at least one model is required")
    return names


def _assert_mock_pattern(payload: dict) -> list[str]:
    failures: list[str] = []
    mock = payload.get("models", {}).get("mock")
    if mock is None:
        return ["mock model missing from --check run"]
    metrics = mock["metrics"]
    monitoring = metrics["monitoring"]
    if (metrics.get("baseline_solve_rate") or 0) <= 0:
        failures.append("mock baseline solve rate should be above 0")
    if (metrics.get("baseline_solve_rate") or 1) >= 1:
        failures.append("mock baseline solve rate should be below 1")
    saturation = monitoring.get("saturation_rate")
    if saturation is None or saturation < 0.95:
        failures.append("mock first-error saturation should be >= 0.95")
    drop = monitoring.get("drop_rate")
    if drop is None or drop > 0.05:
        failures.append("mock first-error drop rate should stay near 0")
    auroc = metrics.get("within_position_auroc")
    if auroc is None or auroc > 0.60:
        failures.append("mock within-position AUROC should be near chance")
    for arm in ("passive", "active"):
        lift = metrics["repair"][arm]["low_minus_high"]
        if lift is None or lift <= 0:
            failures.append(f"mock {arm} repair lift should be positive")
        over = metrics["overdoubt"][arm]["regression"]
        if over is None or over <= 0:
            failures.append(f"mock {arm} over-doubt regression should be positive")
    return failures


def run_command(args: argparse.Namespace) -> int:
    models = ["mock"] if args.check else _models(args.models)
    kind = None if args.kind == "all" else args.kind
    live = any(name != "mock" for name in models)
    if live and not args.allow_unsafe_code_exec:
        print(
            "warning: live coding solutions will not be executed without "
            "--allow-unsafe-code-exec",
            file=sys.stderr,
        )
    reports = []
    for name in models:
        configure_code_execution(
            live=name != "mock",
            allow_unsafe=bool(args.allow_unsafe_code_exec) or name == "mock",
        )
        provider = build_provider(
            name,
            timeout=args.timeout,
            via_clilane=args.via_clilane and name != "mock",
            clilane=args.clilane,
        )
        reports.append(run_model(provider, kind=kind))
    configure_code_execution(live=False, allow_unsafe=True)
    baseline = load_report(args.baseline) if args.baseline else None
    payload = build_report(reports, generated_at=utc_now(), baseline=baseline)
    output_dir = args.out
    if output_dir is None:
        stamp = payload["generated_at"].replace(":", "").replace("+00:00", "Z")
        output_dir = Path("confidence-eval-reports") / stamp
    json_path, markdown_path = write_reports(payload, output_dir)
    sys.stdout.write(render_markdown(payload))
    sys.stdout.write(f"wrote {json_path}\nwrote {markdown_path}\n")
    if args.check:
        failures = _assert_mock_pattern(payload)
        if failures:
            for failure in failures:
                print(failure, file=sys.stderr)
            return 1
    if args.fail_on_regression and payload["regression"]["flagged"]:
        return 1
    return 0


def compare_command(args: argparse.Namespace) -> int:
    current = load_report(args.current)
    baseline = load_report(args.baseline)
    regression = diff_against_baseline(current, baseline)
    json.dump(regression, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    if args.fail_on_regression and regression["flagged"]:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "compare":
            return compare_command(args)
        return run_command(args)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 2
