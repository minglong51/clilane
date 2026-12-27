# Repository scripts

These programs live in the git checkout. They are **not** installed by
`brew install minglong51/tap/clilane` or by copying `bin/clilane` onto `PATH`.
A standard install is the single-file executable only.

Most of the unit suite exists to keep this tooling honest. Of the 339 tests
collected from `tests/test_*.py`, 243 cover provider evidence, probes,
collectors, Codex protocol analysis, replay, and qualification. Twenty-four
cover the confidence-tag evaluation harness. The remaining 72 cover profiles,
job reliability, tmux-version checks, and the release workflow.

## Provider qualification

clilane itself is process-agnostic. The files below record whether a specific
Claude, Codex, or Kimi build can expose structured approval, input, heartbeat,
and recovery events. They do not change `run`, `ps`, or `read`.

| Script | Role |
| --- | --- |
| `provider_evidence.py` | Normalize and check the capability matrix in `docs/designs/provider-capabilities.json`. `--check` is the CI gate. |
| `provider_probe.py` | Pin a provider executable, run a bounded protocol probe, and write a private capture. |
| `provider_capture.py` | Shared capture, sanitization, and collector entry points. |
| `collect_claude_evidence.py` | Claude collector wrapper around `provider_capture.collector_main`. |
| `collect_codex_evidence.py` | Codex collector wrapper. |
| `collect_kimi_evidence.py` | Kimi collector wrapper. |
| `codex_analysis.py` | Offline Codex app-server transcript analysis. |
| `codex_observer.py` | Bind a live Codex task to observer events without treating inference as proof. |
| `codex_replay.py` | Replay recorded Codex protocol evidence. `--check` is the CI gate. |
| `codex_qualification.py` | Drive synthetic Codex qualification scenarios. |
| `codex_qualification_evidence.py` | Check `docs/designs/codex-qualification.json`. `--check` is the CI gate. |
| `confidence_eval.py` | Run the arXiv:2611.31228 confidence-tag evaluation. `--check` is the offline mock gate. |

Typical offline checks from the repository root:

```bash
python3 scripts/provider_evidence.py --check
python3 -B scripts/codex_replay.py --check
python3 -B scripts/codex_qualification_evidence.py --check
```

Live collectors need the matching provider CLI installed and write captures
outside the tree. Do not commit raw transcripts, home-directory paths, or
account tokens.

## Confidence-tag evaluation

`confidence_eval.py` measures the arXiv:2611.31228 pattern: verbalized
confidence stays saturated at the first error, while an injected
low-confidence tag can still steer later repair. Mock mode is offline and
is the CI gate. Live mode calls Claude, Gemini, and Opus through their CLIs,
optionally as clilane lanes. See [docs/confidence-eval.md](../docs/confidence-eval.md).

```bash
python3 scripts/confidence_eval.py run --check --out /tmp/confidence-eval
python3 -m unittest -v tests.test_confidence_eval
```

## Crash-recovery measurement

`measure_crash_recovery.py` starts an isolated clilane tmux server, writes a
marker, `kill -9`s that server, and records four public-CLI results:

1. orphan discovery (`clilane orphans`)
2. marker retrieval (`clilane log <id>`)
3. recorded outcome (`clilane status <id> --json`)
4. cleanup (`clilane clean --orphans`)

The saved outcome can remain `unknown` if the supervisor dies before it can
store an exit. A `failed` / `SIGHUP` record is also possible. Neither result
means the original process kept running. A failed `orphans` or `status` query
is an explicit trial failure, and the script exits non-zero if any trial check
or cleanup verification fails. Cleanup uses `tmux -L <socket> kill-server`
instead of signaling a remembered PID.

```bash
python3 scripts/measure_crash_recovery.py          # default 20 trials
python3 scripts/measure_crash_recovery.py --trials 5
```

`--clilane` overrides the executable path. Each trial uses a private
`CLILANE_STATE_HOME`, `CLILANE_TMUX_SOCKET`, and `TMUX_TMPDIR`. The script
needs tmux 3.6 or newer on `PATH`.
