from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "clilane"
LOADER = importlib.machinery.SourceFileLoader("clilane_reversibility_test", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
assert SPEC is not None
clilane = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = clilane
LOADER.exec_module(clilane)


class ClassifierTests(unittest.TestCase):
    def classify(self, tool: str, arguments: dict[str, object] | None = None) -> str:
        return clilane.classify_call(tool, arguments).rclass

    def test_prompt_is_versioned_and_requires_machine_readable_fields(self) -> None:
        prompt = clilane.REVERSIBILITY_CLASSIFIER_PROMPT
        self.assertEqual(clilane.REVERSIBILITY_PROMPT_VERSION, "1.0.0")
        self.assertIn("prompt version 1.0.0", prompt)
        for field in (
            "class",
            "rationale",
            "prior_state_capture_required",
            "argument_sensitivity",
            "human_escalation_required",
        ):
            self.assertIn(field, prompt)
        self.assertIn("never lower", prompt)
        self.assertIn("R4", prompt)

    def test_read_only_cli_and_generic_tools_are_r0(self) -> None:
        for tool in ("clilane.list", "clilane.status", "clilane.read", "fs.read"):
            with self.subTest(tool=tool):
                result = clilane.classify_call(tool, {})
                self.assertEqual(result.rclass, "R0")
                self.assertFalse(result.prior_state_capture_required)
                self.assertFalse(result.as_dict()["human_escalation_required"])

    def test_rename_is_r1_and_requires_prior_state_capture(self) -> None:
        result = clilane.classify_call("clilane.rename", {"target": "demo"})
        self.assertEqual(result.rclass, "R1")
        self.assertTrue(result.prior_state_capture_required)
        self.assertTrue(result.prior_state_capture_state)
        self.assertTrue(result.prior_state_capture_restore)

    def test_argument_sensitive_write_delete_and_send(self) -> None:
        self.assertEqual(self.classify("fs.read"), "R0")
        self.assertEqual(self.classify("fs.read", {"filename": "out.txt"}), "R4")
        self.assertEqual(self.classify("fs.write", {}), "R4")
        captured = clilane.classify_call("fs.write", {"capture_confirmed": True})
        self.assertEqual(captured.rclass, "R1")
        self.assertTrue(captured.prior_state_capture_required)
        self.assertEqual(self.classify("fs.delete", {}), "R3")
        self.assertEqual(self.classify("fs.delete", {"force": True}), "R4")
        self.assertEqual(self.classify("mail.send", {"to": "ops@example.test"}), "R4")
        self.assertTrue(clilane.classify_call("mail.send", {}).disclosure)

    def test_sql_select_lowers_only_for_a_single_uncommented_select(self) -> None:
        self.assertEqual(self.classify("db.query", {"query": "SELECT 1"}), "R0")
        self.assertEqual(self.classify("db.query", {"query": "SELECT 1; DROP TABLE t"}), "R4")
        self.assertEqual(self.classify("db.query", {"query": "SELECT 1 -- hide"}), "R4")
        self.assertEqual(self.classify("db.query", {}), "R4")
        self.assertEqual(
            self.classify("db.query", {"query": "SELECT * INTO OUTFILE '/tmp/dump' FROM secrets"}),
            "R4",
        )
        self.assertEqual(
            self.classify("db.query", {"query": "SELECT * INTO new_table FROM users"}),
            "R4",
        )
        self.assertEqual(self.classify("db.query", {"query": "SELECT 1 FOR UPDATE"}), "R4")
        self.assertEqual(self.classify("db.query", {"query": "SELECT 1 FOR SHARE"}), "R4")

    def test_cli_send_key_stop_and_clean_are_argument_sensitive(self) -> None:
        self.assertEqual(self.classify("clilane.send", {"no_enter": True}), "R2")
        self.assertEqual(
            self.classify("clilane.send", {"no_enter": True, "message": "hello"}),
            "R2",
        )
        self.assertEqual(
            self.classify("clilane.send", {"no_enter": True, "message": "rm -rf /tmp/x\n"}),
            "R4",
        )
        self.assertEqual(
            self.classify("clilane.send", {"no_enter": True, "message": "line\r"}),
            "R4",
        )
        self.assertEqual(
            self.classify("clilane.send", {"no_enter": True, "message": 12}),
            "R4",
        )
        self.assertEqual(self.classify("clilane.send", {"no_enter": False}), "R4")
        self.assertEqual(self.classify("clilane.key", {"list": True}), "R0")
        self.assertEqual(self.classify("clilane.key", {"keys": ["Up"]}), "R2")
        self.assertEqual(self.classify("clilane.key", {"keys": ["C-c"]}), "R3")
        self.assertEqual(self.classify("clilane.key", {"keys": ["C-d"]}), "R3")
        self.assertEqual(self.classify("clilane.key", {"keys": ["C-\\"]}), "R3")
        self.assertEqual(self.classify("clilane.key", {"keys": ["C-z"]}), "R3")
        self.assertEqual(self.classify("clilane.key", {"keys": ["Enter"]}), "R4")
        self.assertEqual(self.classify("clilane.key", {"keys": ["C-m"]}), "R4")
        self.assertEqual(self.classify("clilane.key", {"keys": ["C-j"]}), "R4")
        self.assertEqual(self.classify("clilane.key", {"keys": ["M-Enter"]}), "R4")
        self.assertEqual(self.classify("clilane.key", {"keys": ["C-M-m"]}), "R4")
        self.assertEqual(self.classify("clilane.key", {"keys": ["M-C-j"]}), "R4")
        self.assertEqual(self.classify("clilane.stop", {}), "R3")
        self.assertEqual(self.classify("clilane.rm", {"force": True}), "R3")
        self.assertEqual(self.classify("clilane.clean", {"dry_run": True}), "R0")
        self.assertEqual(self.classify("clilane.clean", {"orphans": True}), "R3")
        self.assertEqual(self.classify("clilane.run", {"command": ["/bin/true"]}), "R4")
        self.assertEqual(
            self.classify("clilane.run", {"command": ["codex"], "on_exit": "echo done"}),
            "R4",
        )

    def test_unknown_and_ambiguous_inputs_default_to_r4(self) -> None:
        self.assertEqual(self.classify("mystery.tool", {"x": 1}), "R4")
        self.assertEqual(self.classify("", {}), "R4")
        self.assertEqual(self.classify("profile:new", {}), "R4")
        self.assertEqual(
            self.classify("tool:custom", {"command": ["weird-binary"]}),
            "R4",
        )

    def test_model_output_may_raise_but_never_lower(self) -> None:
        base = clilane.classify_call("fs.read", {})
        raised = clilane.apply_model_classification(
            base, {"class": "R3", "rationale": "filename writes a file"}
        )
        self.assertEqual(raised.rclass, "R3")
        lowered = clilane.apply_model_classification(
            clilane.classify_call("mail.send", {}),
            {"class": "R0", "rationale": "looks harmless"},
        )
        self.assertEqual(lowered.rclass, "R4")
        invalid = clilane.apply_model_classification(base, {"class": "nope"})
        self.assertEqual(invalid.rclass, "R4")

    def test_classification_json_contains_required_fields(self) -> None:
        payload = clilane.classify_call("fs.write", {"capture_confirmed": True}).as_dict()
        self.assertEqual(payload["class"], "R1")
        self.assertEqual(payload["prompt_version"], "1.0.0")
        self.assertTrue(payload["prior_state_capture_required"])
        self.assertIn("argument_sensitivity", payload)
        self.assertIn("rationale", payload)
        json.dumps(payload)


class GateAndScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.config = self.root / "config"
        self.config.mkdir()
        self.environment = {
            "HOME": str(self.root),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "USER": "reversibility-user",
            "LANG": "C",
            "XDG_CONFIG_HOME": str(self.config),
            "CLILANE_STATE_HOME": str(self.root / "state"),
            "CLILANE_TMUX_SOCKET": f"rev-{os.getpid()}",
        }

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_cli(self, *parts: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        environment = dict(self.environment)
        if extra_env:
            environment.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *parts],
            env=environment,
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )

    def write_json(self, path: Path, value: object) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        path.chmod(0o600)

    def test_r3_and_r4_require_confirmation_and_surface_the_reason(self) -> None:
        refused = self.run_cli("run", "gated", "--", "/bin/true")
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn("reversibility R4", refused.stderr)
        self.assertIn("tool: clilane.run", refused.stderr)
        self.assertIn("why undo is hard:", refused.stderr)
        self.assertIn("/bin/true", refused.stderr)

        stop = self.run_cli("stop", "missing")
        self.assertEqual(stop.returncode, 1)
        self.assertIn("reversibility R3", stop.stderr)
        self.assertIn("tool: clilane.stop", stop.stderr)

    def test_confirm_and_environment_allow_high_risk_calls_to_reach_the_command(self) -> None:
        missing = self.run_cli("stop", "missing", "--confirm")
        self.assertEqual(missing.returncode, 1)
        self.assertNotIn("reversibility R3", missing.stderr)

        env_allowed = self.run_cli(
            "stop", "missing", extra_env={"CLILANE_CONFIRM": "yes"}
        )
        self.assertEqual(env_allowed.returncode, 1)
        self.assertNotIn("reversibility R3", env_allowed.stderr)

    def test_r0_and_default_r2_do_not_require_confirmation(self) -> None:
        listed = self.run_cli("list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        classified = self.run_cli("tools", "classify", "clilane.send", "--args", '{"no_enter":true}', "--json")
        self.assertEqual(classified.returncode, 0, classified.stderr)
        self.assertEqual(json.loads(classified.stdout)["class"], "R2")

    def test_policy_is_monotonic_and_rejects_escalate_from_r4(self) -> None:
        allow_r2 = clilane.ReversibilityPolicy(r2="allow", escalate_from="R2")
        ask_from_r1 = clilane.ReversibilityPolicy(r2="allow", escalate_from="R1")
        deny_r2 = clilane.ReversibilityPolicy(r2="deny", escalate_from="R3")
        r1 = clilane.classify_call("clilane.rename", {"target": "demo"})
        r2 = clilane.classify_call("clilane.send", {"no_enter": True, "message": "hello"})
        r3 = clilane.classify_call("clilane.stop", {})
        self.assertEqual(clilane.reversibility_decision(r2, allow_r2), "ask")
        self.assertEqual(clilane.reversibility_decision(r1, ask_from_r1), "ask")
        self.assertEqual(clilane.reversibility_decision(r2, ask_from_r1), "ask")
        self.assertEqual(clilane.reversibility_decision(r3, ask_from_r1), "ask")
        self.assertEqual(clilane.reversibility_decision(r2, deny_r2), "deny")

        self.write_json(
            self.config / "clilane" / "reversibility.json",
            {
                "schema_version": 1,
                "prompt_version": "1.0.0",
                "policy": {"r2": "allow", "escalate_from": "R4"},
                "tools": {},
            },
        )
        refused = self.run_cli("stop", "missing")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("escalate_from must be R0-R3", refused.stderr)

        self.write_json(
            self.config / "clilane" / "reversibility.json",
            {
                "schema_version": 1,
                "prompt_version": "1.0.0",
                "policy": {"r2": "allow", "escalate_from": "R2"},
                "tools": {},
            },
        )
        paste = self.run_cli("send", "demo", "hello", "--no-enter")
        self.assertEqual(paste.returncode, 1)
        self.assertIn("reversibility R2", paste.stderr)

    def test_r2_ask_policy_requires_confirmation(self) -> None:
        self.write_json(
            self.config / "clilane" / "reversibility.json",
            {
                "schema_version": 1,
                "prompt_version": "1.0.0",
                "policy": {"r2": "ask", "escalate_from": "R3"},
                "tools": {},
            },
        )
        refused = self.run_cli("attach", "demo")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("reversibility R2", refused.stderr)
        allowed = self.run_cli("attach", "demo", "--confirm")
        self.assertNotIn("reversibility R2", allowed.stderr)

    def test_scanner_dry_run_write_and_idempotent_rescan(self) -> None:
        profiles = {
            "schema_version": 1,
            "profiles": {
                "claude-clean": {
                    "provider": "claude",
                    "command": ["claude"],
                    "cwd": {"mode": "explicit"},
                    "env": {"inherit": [], "set": {}},
                }
            },
        }
        self.write_json(self.config / "clilane" / "profiles.json", profiles)
        self.write_json(
            self.config / "clilane" / "tools.json",
            {
                "schema_version": 1,
                "tools": [{"name": "pager", "command": ["less"]}],
            },
        )

        dry = self.run_cli("tools", "scan", "--dry-run", "--json")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        report = json.loads(dry.stdout)
        self.assertFalse(report["write"])
        self.assertFalse(report["wrote"])
        ids = {change["id"] for change in report["changes"]}
        self.assertIn("profile:claude-clean", ids)
        self.assertIn("tool:pager", ids)
        self.assertIn("clilane.run", ids)
        profile_change = next(
            change for change in report["changes"] if change["id"] == "profile:claude-clean"
        )
        self.assertEqual(profile_change["class"], "R4")
        self.assertEqual(
            profile_change["proposed_profile_update"]["require_confirm"],
            True,
        )
        registry = self.config / "clilane" / "reversibility.json"
        self.assertFalse(registry.exists())

        written = self.run_cli("tools", "scan", "--write", "--json")
        self.assertEqual(written.returncode, 0, written.stderr)
        written_report = json.loads(written.stdout)
        self.assertTrue(written_report["wrote"])
        self.assertTrue(registry.is_file())
        saved = json.loads(registry.read_text(encoding="utf-8"))
        self.assertEqual(saved["tools"]["profile:claude-clean"]["class"], "R4")
        self.assertEqual(saved["tools"]["tool:pager"]["class"], "R4")

        again = self.run_cli("tools", "scan", "--write", "--json")
        self.assertEqual(again.returncode, 0, again.stderr)
        again_report = json.loads(again.stdout)
        self.assertEqual(again_report["changes"], [])
        self.assertFalse(again_report["wrote"])

        self.write_json(
            self.config / "clilane" / "tools.json",
            {
                "schema_version": 1,
                "tools": [
                    {"name": "pager", "command": ["less"]},
                    {"name": "fresh", "command": ["fresh-tool"]},
                ],
            },
        )
        rescanned = self.run_cli("tools", "scan", "--json")
        self.assertEqual(rescanned.returncode, 0, rescanned.stderr)
        rescanned_report = json.loads(rescanned.stdout)
        new_ids = {change["id"] for change in rescanned_report["changes"]}
        self.assertEqual(new_ids, {"tool:fresh"})

    def test_prompt_and_classify_cli(self) -> None:
        prompt = self.run_cli("tools", "prompt", "--json")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)
        payload = json.loads(prompt.stdout)
        self.assertEqual(payload["prompt_version"], "1.0.0")
        self.assertIn("prior_state_capture_required", payload["prompt"])

        classified = self.run_cli(
            "tools",
            "classify",
            "fs.delete",
            "--args",
            '{"force":true}',
            "--json",
        )
        self.assertEqual(classified.returncode, 0, classified.stderr)
        body = json.loads(classified.stdout)
        self.assertEqual(body["class"], "R4")
        self.assertIn("Force-delete", body["rationale"])

        nan_args = self.run_cli("tools", "classify", "fs.read", "--args", '{"x": NaN}')
        self.assertEqual(nan_args.returncode, 1)
        self.assertIn("invalid --args JSON", nan_args.stderr)
        self.assertNotIn("Traceback", nan_args.stderr)

    def test_scan_write_accepts_confirm_after_the_verb(self) -> None:
        written = self.run_cli("tools", "scan", "--write", "--confirm", "--json")
        self.assertEqual(written.returncode, 0, written.stderr)

    def test_tools_json_rejects_empty_and_duplicate_names(self) -> None:
        self.write_json(
            self.config / "clilane" / "tools.json",
            {"schema_version": 1, "tools": [{"name": "  "}]},
        )
        empty = self.run_cli("tools", "scan", "--json")
        self.assertEqual(empty.returncode, 1)
        self.assertIn("non-empty name", empty.stderr)

        self.write_json(
            self.config / "clilane" / "tools.json",
            {
                "schema_version": 1,
                "tools": [{"name": "pager"}, {"name": "pager"}],
            },
        )
        duplicate = self.run_cli("tools", "scan", "--json")
        self.assertEqual(duplicate.returncode, 1)
        self.assertIn("duplicate tool name", duplicate.stderr)

    def test_reversibility_config_rejects_symlink(self) -> None:
        target = self.root / "outside.json"
        target.write_text("{}", encoding="utf-8")
        config_dir = self.config / "clilane"
        config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        link = config_dir / "reversibility.json"
        link.symlink_to(target)
        refused = self.run_cli("list")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("must not be a symlink", refused.stderr)

    def test_bare_hub_uses_the_same_r2_gate(self) -> None:
        self.write_json(
            self.config / "clilane" / "reversibility.json",
            {
                "schema_version": 1,
                "prompt_version": "1.0.0",
                "policy": {"r2": "ask", "escalate_from": "R3"},
                "tools": {},
            },
        )
        refused = self.run_cli()
        self.assertEqual(refused.returncode, 1)
        self.assertIn("reversibility R2", refused.stderr)
        self.assertIn("tool: clilane.hub", refused.stderr)


if __name__ == "__main__":
    unittest.main()
