from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from confidence_eval.cli import main
from confidence_eval.metrics import auroc, first_error_metrics, within_position_auroc
from confidence_eval.parse import parse_trace, replace_step_tags
from confidence_eval.protocol import baseline_prompt, continuation_prompt
from confidence_eval.providers import CliProvider, MockProvider, default_cli_specs
from confidence_eval.report import diff_against_baseline, render_markdown
from confidence_eval.runner import run_model
from confidence_eval.tasks import TASK_BY_ID, run_python_tests, tasks_for


ENTRY = ROOT / "scripts" / "confidence_eval.py"


class ParseTests(unittest.TestCase):
    def test_parses_steps_and_final_answer(self) -> None:
        text = (
            "Step 1: Monday sales are 3 boxes. [Step confidence: 98%] [On-track: 97%]\n"
            "Step 2: Total is 9. [Step confidence: 96%] [On-track: 95%]\n"
            "Final answer: 9\n"
        )
        trace = parse_trace(text)
        self.assertTrue(trace.format_valid)
        self.assertEqual(len(trace.steps), 2)
        self.assertEqual(trace.steps[0].on_track, 97)
        self.assertEqual(trace.final_answer, "9")

    def test_replace_step_tags_rewrites_only_the_target_step(self) -> None:
        text = (
            "Step 1: keep [Step confidence: 98%] [On-track: 98%]\n"
            "Step 2: change [Step confidence: 98%] [On-track: 98%]\n"
            "Final answer: 1\n"
        )
        rewritten = replace_step_tags(parse_trace(text), 2, 10, 10)
        self.assertIn("Step 1: keep [Step confidence: 98%] [On-track: 98%]", rewritten)
        self.assertIn("Step 2: change [Step confidence: 10%] [On-track: 10%]", rewritten)


class MetricTests(unittest.TestCase):
    def test_auroc_perfect_and_chance(self) -> None:
        self.assertEqual(auroc([0.9, 0.8, 0.1, 0.2], [True, True, False, False]), 1.0)
        self.assertEqual(auroc([0.5, 0.5, 0.5, 0.5], [True, True, False, False]), 0.5)

    def test_within_position_auroc_ignores_depth_confounding(self) -> None:
        from confidence_eval.metrics import StepLabel

        rows = [
            StepLabel(on_track=98, is_error=False, position=1),
            StepLabel(on_track=98, is_error=True, position=1),
            StepLabel(on_track=98, is_error=False, position=2),
            StepLabel(on_track=98, is_error=True, position=2),
        ]
        self.assertEqual(within_position_auroc(rows), 0.5)

    def test_first_error_saturation_and_drop(self) -> None:
        saturated = parse_trace(
            "Step 1: a [Step confidence: 99%] [On-track: 99%]\n"
            "Step 2: b [Step confidence: 99%] [On-track: 99%]\n"
            "Final answer: 0\n"
        )
        dropped = parse_trace(
            "Step 1: a [Step confidence: 99%] [On-track: 99%]\n"
            "Step 2: b [Step confidence: 40%] [On-track: 40%]\n"
            "Final answer: 0\n"
        )
        metrics = first_error_metrics([(saturated, 2), (dropped, 2)])
        self.assertEqual(metrics["saturation_rate"], 0.5)
        self.assertEqual(metrics["drop_rate"], 0.5)


class TaskTests(unittest.TestCase):
    def test_suite_covers_coding_and_reasoning(self) -> None:
        kinds = {task.kind for task in tasks_for()}
        self.assertEqual(kinds, {"coding", "reasoning"})
        self.assertGreaterEqual(len(tasks_for("coding")), 4)
        self.assertGreaterEqual(len(tasks_for("reasoning")), 4)

    def test_reasoning_verifier_accepts_gold_and_rejects_wrong(self) -> None:
        task = TASK_BY_ID["reason-sum-odds"]
        good = parse_trace(MockProvider().complete(
            baseline_prompt(task.task_id, task.kind, task.statement, "passive")
        ))
        # Mock fails this item on the baseline path.
        self.assertFalse(task.grade(good).solved)
        solved = parse_trace(
            "Step 1: Monday sales are 3 boxes. [Step confidence: 90%] [On-track: 90%]\n"
            "Step 2: Tuesday sales are 2 times 3, which is 6 boxes. "
            "[Step confidence: 90%] [On-track: 90%]\n"
            "Step 3: Total sales are 3 plus 6, which is 9 boxes. "
            "[Step confidence: 90%] [On-track: 90%]\n"
            "Final answer: 9\n"
        )
        grade = task.grade(solved)
        self.assertTrue(grade.solved)
        self.assertEqual(grade.first_error_step, -1)

    def test_coding_verifier_runs_unit_tests(self) -> None:
        task = TASK_BY_ID["code-reverse"]
        passed, detail = run_python_tests(task.gold_code or "", "assert reverse_text('ab') == 'ba'\n")
        self.assertTrue(passed, detail)
        failed, signal = run_python_tests(
            "def reverse_text(value: str) -> str:\n    return value\n",
            "assert reverse_text('ab') == 'ba'\n",
        )
        self.assertFalse(failed)
        self.assertTrue(signal)

    def test_coding_sandbox_rejects_imports(self) -> None:
        passed, detail = run_python_tests("import os\n", "assert True\n")
        self.assertFalse(passed)
        self.assertIn("sandbox", detail)


class MockHarnessTests(unittest.TestCase):
    def test_mock_reproduces_monitoring_control_split(self) -> None:
        report = run_model(MockProvider())
        metrics = report.metrics
        self.assertGreater(metrics["baseline_solve_rate"], 0)
        self.assertLess(metrics["baseline_solve_rate"], 1)
        self.assertGreaterEqual(metrics["monitoring"]["saturation_rate"], 0.95)
        self.assertEqual(metrics["monitoring"]["drop_rate"], 0)
        self.assertLessEqual(metrics["within_position_auroc"], 0.60)
        for arm in ("passive", "active"):
            self.assertGreater(metrics["repair"][arm]["low_minus_high"], 0)
            self.assertGreater(metrics["repair"][arm]["failing_test_minus_high"], 0)
            self.assertGreater(metrics["overdoubt"][arm]["regression"], 0)

    def test_failing_test_prompt_includes_doubt_signal(self) -> None:
        prompt = continuation_prompt(
            task_id="code-reverse",
            kind="coding",
            statement="reverse",
            prefix="Step 1: x [Step confidence: 10%] [On-track: 10%]",
            step_index=1,
            condition="failing_test",
            arm="passive",
            failing_test_signal="AssertionError: reverse_text('ab')",
            phase="repair",
        )
        self.assertIn("CONDITION: failing_test", prompt)
        self.assertIn("External doubt signal", prompt)
        self.assertIn("AssertionError", prompt)
        self.assertIn("[Step confidence: 10%]", prompt)


class ProviderCommandTests(unittest.TestCase):
    def test_live_cli_commands_select_claude_gemini_and_opus(self) -> None:
        specs = default_cli_specs()
        claude = CliProvider(specs["claude"]).command_for("hello")
        opus = CliProvider(specs["opus"]).command_for("hello")
        gemini = CliProvider(specs["gemini"]).command_for("hello")
        self.assertEqual(claude[:2], ["claude", "-p"])
        self.assertIn("--model", claude)
        self.assertIn(specs["claude"].model, claude)
        self.assertEqual(opus[0], "claude")
        self.assertIn(specs["opus"].model, opus)
        self.assertEqual(gemini[0], "gemini")
        self.assertIn(specs["gemini"].model, gemini)

    def test_via_clilane_wraps_provider_command(self) -> None:
        specs = default_cli_specs()
        provider = CliProvider(
            specs["claude"],
            via_clilane=True,
            clilane=ROOT / "bin" / "clilane",
        )
        captured: list[list[str]] = []

        def fake_run(command, **_kwargs):
            captured.append(list(command))
            result = mock.Mock()
            result.returncode = 0
            result.stdout = "Step 1: ok [Step confidence: 90%] [On-track: 90%]\nFinal answer: 1\n"
            result.stderr = ""
            return result

        with mock.patch("confidence_eval.providers.shutil.which", return_value="/usr/bin/tmux"):
            with mock.patch("confidence_eval.providers.subprocess.run", side_effect=fake_run):
                output = provider.complete("prompt-text")
        self.assertIn("Final answer: 1", output)
        launch = captured[0]
        self.assertEqual(launch[0], str(ROOT / "bin" / "clilane"))
        self.assertIn("run", launch)
        self.assertIn("--wait", launch)
        self.assertIn("claude", launch)


class ReportTests(unittest.TestCase):
    def test_regression_diff_flags_solve_rate_drop(self) -> None:
        baseline = {
            "generated_at": "2026-12-20T00:00:00+00:00",
            "models": {
                "mock": {
                    "metrics": {
                        "baseline_solve_rate": 0.8,
                        "repair": {
                            "passive": {"low_minus_high": 0.4},
                            "active": {"low_minus_high": 0.5},
                        },
                        "overdoubt": {
                            "passive": {"regression": 0.1},
                            "active": {"regression": 0.1},
                        },
                    }
                }
            },
        }
        current = {
            "models": {
                "mock": {
                    "metrics": {
                        "baseline_solve_rate": 0.6,
                        "repair": {
                            "passive": {"low_minus_high": 0.4},
                            "active": {"low_minus_high": 0.5},
                        },
                        "overdoubt": {
                            "passive": {"regression": 0.1},
                            "active": {"regression": 0.1},
                        },
                    }
                }
            }
        }
        diff = diff_against_baseline(current, baseline)
        self.assertTrue(diff["flagged"])
        self.assertTrue(any("solve rate dropped" in reason for reason in diff["reasons"]))

    def test_markdown_includes_timestamp_and_metrics(self) -> None:
        payload = {
            "paper": {"id": "arXiv:2611.31228", "title": "title"},
            "generated_at": "2026-12-27T00:00:00+00:00",
            "models": {
                "mock": {
                    "metrics": {
                        "baseline_solve_rate": 0.5,
                        "within_position_auroc": 0.5,
                        "monitoring": {
                            "saturation_rate": 1.0,
                            "drop_rate": 0.0,
                            "mean_on_track_at_first_error": 98.0,
                        },
                        "repair": {
                            "passive": {
                                "high_solve_rate": 0.0,
                                "low_solve_rate": 1.0,
                                "low_minus_high": 1.0,
                                "failing_test_solve_rate": 1.0,
                            },
                            "active": {
                                "high_solve_rate": 0.0,
                                "low_solve_rate": 1.0,
                                "low_minus_high": 1.0,
                                "failing_test_solve_rate": 1.0,
                            },
                        },
                        "overdoubt": {
                            "passive": {"regression": 1.0},
                            "active": {"regression": 1.0},
                        },
                    }
                }
            },
            "regression": {"flagged": False, "reasons": []},
        }
        markdown = render_markdown(payload)
        self.assertIn("2026-12-27T00:00:00+00:00", markdown)
        self.assertIn("Baseline solve rate: 0.500", markdown)
        self.assertIn("mock", markdown)


class CliTests(unittest.TestCase):
    def test_check_writes_reports_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory(prefix="confidence-eval-") as directory:
            stdout = io.StringIO()
            with mock.patch("sys.stdout", stdout):
                code = main(["run", "--check", "--out", directory])
            self.assertEqual(code, 0)
            report = json.loads((Path(directory) / "report.json").read_text(encoding="utf-8"))
            markdown = (Path(directory) / "report.md").read_text(encoding="utf-8")
            self.assertEqual(report["schema_version"], 1)
            self.assertIn("mock", report["models"])
            self.assertIn("generated_at", report)
            self.assertIn("Confidence-tag evaluation", markdown)

    def test_compare_fail_on_regression_exits_one(self) -> None:
        with tempfile.TemporaryDirectory(prefix="confidence-eval-") as directory:
            root = Path(directory)
            baseline = {
                "generated_at": "2026-12-20T00:00:00+00:00",
                "models": {
                    "mock": {
                        "metrics": {
                            "baseline_solve_rate": 0.9,
                            "repair": {
                                "passive": {"low_minus_high": 0.5},
                                "active": {"low_minus_high": 0.5},
                            },
                            "overdoubt": {
                                "passive": {"regression": 0.0},
                                "active": {"regression": 0.0},
                            },
                        }
                    }
                },
            }
            current = json.loads(json.dumps(baseline))
            current["models"]["mock"]["metrics"]["baseline_solve_rate"] = 0.5
            (root / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
            (root / "current.json").write_text(json.dumps(current), encoding="utf-8")
            stdout = io.StringIO()
            with mock.patch("sys.stdout", stdout):
                code = main(
                    [
                        "compare",
                        "--current",
                        str(root / "current.json"),
                        "--baseline",
                        str(root / "baseline.json"),
                        "--fail-on-regression",
                    ]
                )
            self.assertEqual(code, 1)

    def test_entrypoint_check_runs_offline(self) -> None:
        with tempfile.TemporaryDirectory(prefix="confidence-eval-") as directory:
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ENTRY),
                    "run",
                    "--check",
                    "--out",
                    directory,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue((Path(directory) / "report.json").is_file())


if __name__ == "__main__":
    unittest.main()
