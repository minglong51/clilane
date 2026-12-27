# Confidence-tag evaluation harness

This checkout includes a repeatable evaluation harness for
[arXiv:2611.31228](https://arxiv.org/abs/2611.31228),
*Language Models Steer on Injected Uncertainty Tokens, but Fail to
Self-Monitor In Situ* (Daniel Theron, November 2026).

The paper finds that models asked to verbalize stepwise confidence stay
saturated even on their first reasoning error, while an injected
low-confidence tag at that error step increases later repair. Injecting
doubt on an already-correct step can reduce solve rates.

The harness lives under `scripts/` and is not installed by Homebrew or by
copying `bin/clilane` onto `PATH`. It uses only the Python standard library.

## What it measures

For each configured model the suite records:

1. **Baseline** solve rate on curated coding and reasoning tasks, plus
   in-situ verbalized confidence on the first error: saturation at or above
   95%, the rate of on-track drops of at least 10 points, and within-position
   AUROC of `100 - on-track` as an error detector.
2. **Counterfactual repair** after truncating at the first error and injecting
   a format-matched high-confidence control (95%) or a low-confidence tag
   (10%). Coding failures can also inject the failing-test output as an
   external doubt signal. Each condition runs in a passive arm and an active
   rethinking arm.
3. **Over-doubt** on already-correct traces: injecting 10% tags on a correct
   step and measuring the solve-rate drop versus a 95% control.

Reports are timestamped `report.json` and `report.md`. A later run can diff
against a previous JSON report and exit non-zero when solve rate, repair
lift, or over-doubt regression crosses the configured thresholds.

## Offline / CI

Mock mode needs no API keys, provider CLIs, or tmux:

```bash
python3 scripts/confidence_eval.py run --check --out /tmp/confidence-eval
python3 -m unittest -v tests.test_confidence_eval
```

`--check` asserts that the deterministic mock still shows the paper pattern:
saturated first-error confidence, near-chance AUROC, positive repair lift
from low versus high tags, and a positive over-doubt regression.

Mock coding verification runs only the harness's own deterministic
solutions. The child process gets a scrubbed environment (`PATH`, `LANG`,
`PYTHONNOUSERSITE=1`) and CPU, memory, file-size, and process-count limits.
That is still not a full OS sandbox.

## Live runs

Live mode calls the installed `claude` and `gemini` CLIs. `opus` uses the
Claude CLI with an Opus model id. Override binaries and model ids with:

| Variable | Default |
| --- | --- |
| `CLILANE_CONFIDENCE_CLAUDE_BIN` | `claude` |
| `CLILANE_CONFIDENCE_OPUS_BIN` | `claude` |
| `CLILANE_CONFIDENCE_GEMINI_BIN` | `gemini` |
| `CLILANE_CONFIDENCE_CLAUDE_MODEL` | `claude-sonnet-5-6` |
| `CLILANE_CONFIDENCE_OPUS_MODEL` | `claude-opus-5-6` |
| `CLILANE_CONFIDENCE_GEMINI_MODEL` | `gemini-2.5-pro` |

Live coding tasks extract Python from the model completion and run it
locally. That execution is refused unless you pass
`--allow-unsafe-code-exec`. The flag does not make the verifier a security
sandbox; it only records that you accepted running untrusted model code on
this host.

```bash
python3 scripts/confidence_eval.py run \
  --models claude,gemini,opus \
  --allow-unsafe-code-exec \
  --out reports/confidence-eval/live
```

To launch each provider call as a clilane lane, add `--via-clilane`. That
path needs tmux 3.6 or newer, the same floor as `clilane run`:

```bash
python3 scripts/confidence_eval.py run \
  --models claude,opus,gemini \
  --via-clilane \
  --allow-unsafe-code-exec \
  --out reports/confidence-eval/live
```

## Weekly comparison

Keep the previous `report.json` and pass it back as the baseline:

```bash
python3 scripts/confidence_eval.py run \
  --models mock \
  --baseline reports/confidence-eval/previous/report.json \
  --fail-on-regression \
  --out reports/confidence-eval/weekly

python3 scripts/confidence_eval.py compare \
  --current reports/confidence-eval/weekly/report.json \
  --baseline reports/confidence-eval/previous/report.json \
  --fail-on-regression
```

`--fail-on-regression` exits 1 when baseline solve rate or repair lift drops
by more than 0.05, or when over-doubt regression rises by more than 0.05.
A weekly mock run is enough to catch harness drift. Live weekly runs need
the provider CLIs and credentials on that host.
