# Reversibility classes for clilane tools

Permission to call a tool is not the ability to undo it. clilane classifies
proposed tool calls with the R0–R4 vocabulary from Waghmare and Sufi,
*Can You Undo It? Reversibility Classes for AI Agent Actions*
([arXiv 2611.22075](https://arxiv.org/abs/2611.22075)).

| Class | Meaning | Default policy |
| --- | --- | --- |
| R0 | Read-only; no state change | Allow |
| R1 | Closed-world restoration with a confirmed prior-state capture | Allow |
| R2 | Compensable, with non-trivial or imperfect recovery | Allow; set `policy.r2` to `ask` or `deny` |
| R3 | Closed-world destructive or hard recovery | Human escalation |
| R4 | Open-world or irreversible external side effects | Human escalation |

Unknown or ambiguous tools and arguments default to **R4**. A model-supplied
classification may raise a class and may never lower it.

## Classifier prompt

`clilane tools prompt` prints the versioned prompt (`1.0.0`). The runtime
classifier itself is deterministic: it evaluates the registry and argument
rules without calling a model. The prompt is the contract for any external
reviewer that proposes a class. Feed that JSON back with
`clilane tools classify TOOL --model-json FILE`; invalid or lower ratings keep
the conservative deterministic class.

Required JSON fields: `class`, `rationale`, `prior_state_capture_required`,
`prior_state_capture`, `argument_sensitivity`, `disclosure`,
`human_escalation_required`.

## Argument-sensitive examples

```bash
clilane tools classify fs.read --json
clilane tools classify fs.write --json                          # R4
clilane tools classify fs.write --args '{"capture_confirmed":true}' --json  # R1
clilane tools classify fs.delete --json                         # R3
clilane tools classify fs.delete --args '{"force":true}' --json # R4
clilane tools classify mail.send --json                         # R4
clilane tools classify clilane.send --args '{"no_enter":true,"message":"hello"}' --json  # R2
clilane tools classify clilane.send --args '{"no_enter":true,"message":"hello\n"}' --json # R4
clilane tools classify clilane.send --args '{"no_enter":false}' --json # R4
clilane tools classify clilane.key --args '{"keys":["C-m"]}' --json    # R4
clilane tools classify db.query --args '{"query":"SELECT 1"}' --json   # R0
clilane tools classify db.query --args '{"query":"SELECT * INTO t FROM u"}' --json  # R4
```

`clilane run` is R4 because the launched command is unconstrained. `stop`,
`rm`, and `clean` are R3. `clean --dry-run` is R0.

## Runtime gate

Before a mutating command runs, clilane classifies the call and applies
policy. R3 and R4 print the tool, arguments, class, and why undo is hard,
then refuse unless one of these is true:

- the command includes `--confirm`
- `CLILANE_CONFIRM=yes`
- an interactive terminal answers `yes`

R2 uses `allow` by default. `escalate_from` may be `R0`–`R3` and is applied
monotonically: `policy.r2: allow` cannot skip a lower `escalate_from`.
`escalate_from: R4` is rejected so R3 always requires escalation. To require
confirmation for R2, write `$XDG_CONFIG_HOME/clilane/reversibility.json` or
`~/.config/clilane/reversibility.json`:

```json
{
  "schema_version": 1,
  "prompt_version": "1.0.0",
  "policy": { "r2": "ask", "escalate_from": "R3" },
  "tools": {}
}
```

Bare `clilane` uses the same R2 gate as `clilane hub`.

The Sessions UI keeps its existing stop/remove confirmation. Hub launches
inside Sessions are not a second CLI gate.

## Weekly scanner and profile updater

Scan registered CLI verbs, generic tools, launch profiles, hub presets, and
any extra tools in `tools.json`:

```bash
clilane tools scan --dry-run
clilane tools scan --dry-run --json
clilane tools scan --write
```

`--dry-run` is the default. The report lists new, reclassified, and removed
tools. Profile and hub entries include a proposed update with the class and
whether confirmation should be required. `--write` updates
`reversibility.json` idempotently and does not rewrite the strict
`profiles.json` schema. Re-running `--write` with no changes leaves the file
untouched.

A weekly job can run:

```bash
clilane tools scan --write --json
```

Add newly configured tools to `~/.config/clilane/tools.json`:

```json
{
  "schema_version": 1,
  "tools": [
    { "name": "pager", "command": ["less"] }
  ]
}
```

Untagged or changed tools are classified on the next scan. Unknown commands
stay R4.
