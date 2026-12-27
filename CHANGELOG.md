# Changelog

Entries from 0.14.2 onward were backfilled from the commit history and release
tags; pull request numbers are in parentheses.

## [Unreleased]

### Added

- Reversibility classes R0–R4 classify clilane tools and configured launches. A runtime gate requires human confirmation for R3 and R4, R2 policy is configurable, and `clilane tools scan` reports or writes tagged tools, including newly added profiles and `tools.json` entries. See `docs/reversibility.md`.
- Checkout-only confidence-tag evaluation harness for arXiv:2611.31228. `scripts/confidence_eval.py` measures baseline solve rate, first-error confidence saturation and AUROC, low-versus-high repair lift, and over-doubt regression on curated coding and reasoning tasks. Mock mode runs offline; live mode can call Claude, Gemini, and Opus, optionally through `clilane run`. Live coding verification requires `--allow-unsafe-code-exec`. Reports are timestamped JSON and Markdown, with baseline diffs for weekly regression checks.

### Fixed

- Reversibility classification now treats `C-m`/`C-j` as R4, `C-\`/`C-z` as R3, keeps `send --no-enter` at R4 when the message contains a newline, rejects `SELECT ... INTO` and `SELECT ... FOR UPDATE` as R0, and evaluates `escalate_from` monotonically without accepting `R4`.
- Linux test flakes: the observer integration test no longer assumes that an external process is always refused as `task-process-not-owned`, which failed when the suite ran under a process owned by another user. It now asserts that the external process is refused, with `task-process-invalid`, `task-process-not-owned`, or `task-ancestry-limit`, since which of these applies depends on the host's process tree. The record-replacement test keeps replaced files linked so a reused inode cannot hide the swap, and the collector repository-write test no longer fails when the test runner itself has written `scripts/__pycache__`.
- An older tmux now fails with the found version plus install and `PATH` guidance, instead of only naming the 3.6 floor.

### Documentation

- The README opens with a quickstart and a tmux 3.6+ warning, compares clilane with pm2 and supervisord, and uses the lowercase name `clilane` in prose. The **Leave CliLane** menu label is quoted as the program shows it.
- The quickstart waits, with a bound and explicit failure output, until the first `read demo` contains `hello`. Ubuntu 24.04 and Debian 13 now include a tested tmux 3.7c tarball build. `scripts/README.md` documents the provider-qualification tools that Homebrew and single-file installs do not ship.
- `docs/reversibility.md` documents the R0–R4 classifier prompt, runtime gate, and weekly `clilane tools scan` workflow.

### Changed

- CI crash recovery now reads `ci-crash-marker` back through `clilane log <id>` after the isolated tmux server is killed. `scripts/measure_crash_recovery.py` repeats that isolated `kill -9` trial and reports orphan discovery, marker retrieval, recorded outcome, and cleanup. Failed `orphans` or `status` queries fail the measurement, and cleanup uses the isolated tmux socket instead of a remembered PID.

## [0.23.2] - 2026-11-22

### Fixed

- Extended keys are sent in CSI u form (`extended-keys-format csi-u`), the form Codex reads, so Codex can tell Shift+Enter from Enter when extended keys are in use (#87).

## [0.23.1] - 2026-11-22

### Fixed

- The tmux server enables extended keys before a task starts and requests them from xterm-compatible terminals on attach, so programs that ask for extended keys can tell Shift+Enter and Ctrl+Enter from a plain Enter. Kimi takes Shift+Enter as a newline from this release; Codex needed the 0.23.2 format change (#82).
- When lane tabs do not fit, the top bar limits which tabs it shows around the current lane and marks hidden ones with previous and next controls (#83).
- `read` of a finished pane leaves out the final "Job ended" banner line (#84).

## [0.23.0] - 2026-11-22

### Added

- Agent jobs (Codex, Kimi, OMP) whose terminal was lost before they finished can be resumed with `Ctrl-R` once the recorded process and session are confirmed gone. A job whose process is still running is refused, and plain commands with an unknown outcome are never rerun (#79).
- `Ctrl-R` can reopen the Codex or OMP conversation named in the resume line printed at exit, when clilane recovers that id from the job's log and the job is eligible for resume (#79).

### Fixed

- `send` pastes text in bracketed mode, so Codex accepts the Enter that follows instead of keeping the message in its composer (#80).

## [0.22.1] - 2026-11-21

### Fixed

- Saved-log previews remove terminal control sequences so they show readable text (#77).

## [0.22.0] - 2026-11-21

### Changed

- Finished panes show a banner such as `Job ended · exit code N · Ctrl-B opens Sessions` (or `· signal N` when a signal ended it) instead of tmux's dead-pane text, a missing command logs `clilane: command not found: NAME`, `run` warns when the command is not on `PATH`, and Sessions refuses to launch a preset whose command is not installed (#73).
- Clearer first run and messages: empty Sessions guidance fits on one line, stop and remove confirmations name retitled jobs, `status` prints a title line when a job's title differs from its name, `watch` and `fleet --watch` refuse to run without a terminal, top-level `--help` is shorter, and `read` no longer pads output with blank rows (#74).
- A name with no live task but a saved job says which id to use, and `orphans` lists ids (#75).

### Documentation

- README prepared for launch, with a short terminal demo (#71).

## [0.21.1] - 2026-11-12

### Fixed

- The idle Sessions list no longer flickers when it redraws (#72).

## [0.21.0] - 2026-11-12

### Added

- Explicit shell access from Sessions, and durable job history that recovers into linked attempts (#70).
- OMP sessions recover through OMP's own picker (#70).

### Changed

- Better session titles and status display, and faster Sessions setup (#70).

## [0.20.0] - 2026-11-08

### Changed

- OMP and Kiro navigation matches the Sessions workflow, with an improved first-message flow (#69).

## [0.19.0] - 2026-11-05

### Changed

- `Ctrl-B` opens Sessions with one shortcut, and menus show their actions (#68).

## [0.18.0] - 2026-11-04

### Changed

- Keyboard navigation is portable across Mac and PC keyboards, and session drafts are preserved (#67).

## [0.17.0] - 2026-11-04

### Added

- Sessions discovers common agent CLIs on `PATH` and opens their native sessions (#66).

## [0.16.0] - 2026-11-02

### Fixed

- Switcher state is kept in per-client tmux sessions and survives terminal resizes (#64).

## [0.15.0] - 2026-11-01

### Added

- Tracked Claude jobs that exit cleanly through the native prompt record their conversation identity for resume (#63).

## [0.14.4] - 2026-11-01

### Fixed

- Resuming a Claude job with an explicit session id works again (#62).

## [0.14.3] - 2026-11-01

### Fixed

- Compact terminal layouts and resume of saved commands (#61).

## [0.14.2] - 2026-11-01

### Fixed

- Session startup, cancellation, and terminal lifecycle reliability (#59).
- Live task binding and provider cancellation are hardened, alongside offline Codex capture analysis and qualification evidence tooling (#46–#57).

## [0.14.1] - 2026-09-20

### Fixed

- Task creation waits until the supervisor and child can handle stop signals, so stopping a newly created task preserves its exit hook.
- Returning from the session picker closes its popup before switching to the job, so an immediate `Ctrl-Q` can reopen the picker.

## [0.14.0] - 2026-09-19

### Added

- Clickable session tabs at the top of each lane show running jobs and highlight the current session. Click Sessions or press `Ctrl-Q` to open the full switcher; `Ctrl-PageUp` and `Ctrl-PageDown` cycle between lanes.
- Click a job in the switcher to open it, or scroll over the job list to change the selection. Mouse navigation preserves a message being composed.

### Changed

- `Left` and `Right` at an empty Claude, Codex, or Kimi prompt now switch directly to the previous or next session, wrapping at either end. Prompt drafts and copy mode retain ordinary arrow-key behavior.

### Fixed

- An empty first line of a multiline prompt no longer counts as an empty composer: text on subsequent lines keeps arrows in the agent.
- Plain pipe and box characters in drafts are no longer mistaken for UI borders.

## [0.13.0] - 2026-09-11

### Changed

- `run` now refuses tmux older than 3.6, matching the documented minimum. tmux 3.4 and 3.5 servers can crash while the switcher opens and closes its popup, ending every lane on that server; Ubuntu 24.04's packaged tmux is 3.4, so build a newer release or use Homebrew there.

## [0.12.0] - 2026-09-11

### Added

- `Left` at an empty Claude, Codex, or Kimi prompt returns to the switcher, like Claude's agent view. CLI Lane reads the prompt row the agent drew: the cursor must sit right after the prompt glyph with nothing after it but spaces, borders, or a faint placeholder. Anywhere else `Left` reaches the agent unchanged, and `Ctrl-Q` still works everywhere.

## [0.11.1] - 2026-09-09

### Fixed

- Terminals whose terminfo is provided through `TERMINFO` or `TERMINFO_DIRS`, such as Ghostty's `xterm-ghostty`, no longer fail every command with `missing or unsuitable terminal`. tmux resolves terminfo in each client, so CLI Lane's internal tmux commands now run without a terminal on stdin (tmux then skips the lookup) and forward both variables. When the host has no entry for the terminal at all, `attach` and the switcher retry as `xterm-256color` for that session and print how to install the entry.

## [0.11.0] - 2026-09-09

### Added

- `Ctrl-R` in the switcher resumes a finished job: the same command relaunches in the same directory under the same name, with `--continue` for Claude and Kimi and `resume --last` for Codex. Jobs matching a configured preset relaunch through it, profile included; others use the raw environment. The previous log becomes the new job's `.previous` log until the new log rotates. Commands whose flags cannot combine with the continue flag are refused before anything is removed.
- `Enter` on a finished Claude, Codex, or Kimi job resumes it and opens the new session; on any other finished job it opens the dead pane. `Right` always opens the pane.
- The switcher list is split into `ONGOING` and `HISTORY` sections. History shows the latest 20 finished jobs and reveals the next batch when the selection moves past the last one; `CLILANE_HUB_HISTORY` sets the batch size.

### Changed

- The documented tmux minimum is now 3.6. tmux 3.4 and 3.5 servers can crash while the switcher opens and closes its popup, ending every lane on that server; `run` still refuses only releases older than 3.3.

## [0.10.0] - 2026-09-07

### Added

- `Space` in the switcher peeks at the selected job's latest terminal output without opening it, and turns the composer into a reply composer for that job; `Enter` delivers the message through the same path as `clilane send --enter`. `Space` or `Esc` closes the peek.
- `Ctrl-X` in the switcher stops the selected running job or removes a finished one. It asks for a second press within 2 seconds, and any other key cancels.

## [0.9.0] - 2026-08-31

### Fixed

- `Left` in the switcher no longer detaches the client; it only moves the composer cursor. A bare `Esc` clears the composer, returns to the job the switcher was opened from, and detaches only when there is no job to return to.
- Unrecognised key sequences such as `Delete`, `Home`, `PageUp`, and `Ctrl-Left` are consumed whole instead of leaking stray `~` or `;5D` characters into the composer.
- `killpg` returning `EPERM` for a reported provider process group is treated as the group having exited, since a recycled group id no longer names a group the probe owns; this removes a macOS CI flake in the collector-cleanup tests.

### Changed

- `Ctrl-C` and `Ctrl-D` clear the composer; on an empty composer, the same key pressed twice within 2 seconds leaves the switcher. `Ctrl-Q` still leaves immediately. Every job keeps running.

## [0.8.1] - 2026-08-25

### Fixed

- `clilane hub` now returns control cleanly when its switcher popup closes, including when launched from `c` or `cdev` tmux panes.
- Stale popup processes can no longer detach a client or overwrite a newer switcher session.
- Running `clilane hub` inside CLI Lane now reports the same-server conflict instead of recursively attaching tmux.

### Changed

- The hidden hub backing pane now uses an inert standby screen instead of a login shell.
