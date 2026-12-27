#!/usr/bin/env python3
"""Run the confidence-tag evaluation harness."""

from __future__ import annotations

import sys
from pathlib import Path


sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from confidence_eval.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
