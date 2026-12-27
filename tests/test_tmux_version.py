from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "clilane"


class TmuxVersionTests(unittest.TestCase):
    def run_with_fake_tmux(self, version_line: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory(prefix="clilane-tmux-ver-") as directory:
            root = Path(directory)
            fake = root / "tmux"
            fake.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' {version_line!r}\n",
                encoding="utf-8",
            )
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            environment = {
                key: value
                for key, value in os.environ.items()
                if key in {"HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR"}
            }
            environment.update(
                PATH=f"{root}{os.pathsep}{os.environ.get('PATH', '')}",
                CLILANE_STATE_HOME=str(root / "state"),
                CLILANE_TMUX_SOCKET=f"tmux-ver-{os.getpid()}",
                TMUX_TMPDIR=str(root / "tmux-tmp"),
                XDG_CONFIG_HOME=str(root / "config"),
                CLILANE_CONFIRM="yes",
            )
            (root / "tmux-tmp").mkdir()
            return subprocess.run(
                [sys.executable, str(SCRIPT), "run", "too-old", "--", "/bin/true"],
                env=environment,
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )

    def test_old_tmux_error_is_actionable(self) -> None:
        result = self.run_with_fake_tmux("tmux 3.5a")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("tmux 3.6 or newer is required", result.stderr)
        self.assertIn("found tmux 3.5a", result.stderr)
        self.assertIn("put that binary first on PATH", result.stderr)
        self.assertIn("tmux -V", result.stderr)
        self.assertIn("Ubuntu 24.04 apt ships tmux 3.4", result.stderr)
        self.assertIn("Debian 13 ships tmux 3.5a", result.stderr)
        self.assertIn("brew install tmux", result.stderr)

    def test_unparseable_tmux_version_is_reported(self) -> None:
        result = self.run_with_fake_tmux("not-a-version")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("could not determine the tmux version", result.stderr)
        self.assertIn("not-a-version", result.stderr)


if __name__ == "__main__":
    unittest.main()
