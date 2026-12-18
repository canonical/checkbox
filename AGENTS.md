# Checkbox monorepo — Agent Instructions

## What is this repository?

[Checkbox](https://checkbox.readthedocs.io) is a hardware certification and
testing framework for Ubuntu Linux, maintained by Canonical. It validates
device compatibility and generates test reports (HTML, JSON, JUnit, text).

This is a **monorepo**. Each top-level directory is an independently
deployable component with its own packaging, tests, and release pipeline.

---

## Component map

| Directory | What it is |
|---|---|
| `checkbox-ng/` | Core CLI application and the `plainbox` engine |
| `checkbox-support/` | Python helpers and parsers used by checkbox-ng and providers |
| `providers/` | Test-plan definitions (PXU/YAML units + shell/Python scripts) |
| `checkbox-core-snap/` | Snapcraft recipe for the Checkbox core snap |
| `checkbox-snap/` | Snapcraft recipe for the Checkbox test-runner snap |
| `metabox/` | Integration-testing tool using LXD containers / VMs |
| `contrib/` | Community-maintained providers (OEM QA, DSS, GFX, …) |
| `docs/` | Sphinx documentation deployed to Read the Docs |
| `submission-schema/` | JSON schema for Checkbox test-report submissions |
| `tools/` | Release tooling and miscellaneous scripts |

When working in a component, also read the `AGENTS.md` file inside that
directory (if it exists) for local context, commands, and constraints.

---

## Global conventions

### Python style

- Formatter: **black**, `--line-length 79`, excluding `vendor/` directories.
  All Python files must pass `black --check` before merging.
- Linter: **flake8** (run via `manage.py test` in providers, or as part of
  tox in other components).
- Use `doctest` for simple, well-defined input/output functions.
- Use the standard `unittest` library for more complex tests.

### Type checking

- New Python code (including test scripts in `providers/*/bin`) should aim
  for as much type safety as is practical. Annotate every function
  signature, and try to annotate variables whose type basedpyright cannot
  infer, i.e. it reports the type as `Any` or (partially) `Unknown` via
  `reportAny` or `reportUnknown*` diagnostics (e.g. `items = []` or
  `data = json.loads(...)`). Avoid untyped `dict`/`tuple` blobs where
  possible (prefer `typing.NamedTuple` or `Enum`), and narrow optional
  values before use.
- Use **basedpyright** as the type checker, with `--pythonversion` set to
  the oldest Python in the component's `tox.ini` `envlist` (e.g.
  `basedpyright --pythonversion 3.6 path/to/script.py` for `py36`). New
  code should report no errors. Treat `reportAny` / `reportUnknown*`
  warnings on a best-effort basis: fix them when a reasonable annotation
  exists, but leaving some is acceptable when the value is genuinely hard
  to type (e.g. dynamic JSON or untyped third-party APIs). Reviewers should
  not block a PR on these warnings alone.
- When the oldest supported Python is below 3.10, write modern annotations
  wrapped in quotes (e.g. `x: "list[int] | None"`,
  `-> "dict[str, str]"`) instead of the deprecated `typing.List`,
  `typing.Dict`, `typing.Optional`, `typing.Union`, etc. Unquoted
  `list[int]` (3.9+) or `X | None` (3.10+) fail at runtime on older
  versions. On Python 3.6, `from __future__ import annotations`,
  `dataclasses`, and `typing.TypedDict` are also unavailable.

### Shell scripts

- All shell scripts in `bin/` directories are checked with **ShellCheck**.
  New scripts must pass ShellCheck before merging.

### Test script command-line interfaces

- New test scripts (e.g. under `providers/*/bin`) should use the form
  `command subcommand [subcommand ...] --param value --param value`, so
  the invocation reads like a sentence.
- Select *what* to do with positional subcommands (e.g. `argparse`
  subparsers). Use dashed flags only for parameters that tune *how* it is
  done.
- Good examples:
  - `ethernet_test.py speed --threshold-percentage 50`
  - `rtc_test.py alarm --rtc rtc0` (`providers/base/bin/rtc_test.py`)
  - `stress_ng_test.py disk --device sda --base-time 240`
    (`providers/base/bin/stress_ng_test.py`)
- Bad examples (do not copy these patterns into new scripts):
  - `ethernet_test.py --speed --threshold-50`: `--speed` is an action
    disguised as a flag, and `--threshold-50` bakes the value into the
    flag name instead of passing it as a parameter value.
  - `package_update.py --verify-upgrade --log-path "$path" foo`: the
    actions (`--upgrade`, `--rollback`, `--verify-upgrade`,
    `--verify-rollback`) are flags. Prefer
    `package_update.py verify-upgrade foo --log-path "$path"`.
  - `can_bus.py --check-links --expected-count 2`: prefer
    `can_bus.py check-links --expected-count 2`.
  - `firmware_info.py --get-version`: prefer
    `firmware_info.py get-version`.

### Argument parser types

- Every `add_argument()` call on an `argparse.ArgumentParser` (or
  subparser) that takes a value must pass an explicit `type=`, unless the
  value really is a plain string. argparse passes values through as `str`
  when `type=` is left out, so numbers, paths and similar values must be
  converted by the parser, not later in the script.
- Use built-in types (`type=int`, `type=float`), `type=Path`, or a small
  validating function (e.g. one that raises
  `argparse.ArgumentTypeError` for a value out of range) so invalid input
  is rejected with a clear usage error.
- `type=` is not needed for actions that take no value, such as
  `store_true`, `store_false`, `store_const` and `count`.
- Do not write elaborate custom parsing functions just to have something
  to pass to `type=`. Keep `type=` callables short and focused on
  converting or validating a single value. If the value is a fixed set of
  strings, use `choices=` and leave it as a plain string. If the input
  needs heavy parsing (e.g. a structured or multi-part format), prefer
  splitting it into separate arguments or parsing it after
  `parse_args()`.
- Good: `parser.add_argument("--threshold-percentage", type=int)`
- Bad: `parser.add_argument("--threshold-percentage")` followed by
  `int(args.threshold_percentage)` later in the script.
- Bad: a 30-line `type=` function that parses a custom
  `"key=value;key=value"` mini-language, when separate `--key value`
  arguments would do.

### Unit files (PXU / YAML)

- Do not use `template-engine: jinja2` in new or modified units. Jinja2
  blocks accurate PXU-to-YAML translation, Jinja2 conditionals in
  `requires` hide requirements from the user and the report, and Jinja2 in
  `command` is especially dangerous. See
  `docs/how-to/migrate-away-jinja2.rst` for replacements:
  - Template values: use plain `{name}` formatting instead of `{{ name }}`.
  - `command`: use shell conditionals on Checkbox environment variables
    (e.g. `$CHECKBOX_RUNNING_STRICT_SNAP`, or variables declared in
    `environ`) and `#` comments instead of Jinja2 blocks.
  - `requires`: flatten conditionals into boolean expressions such as
    `environment.CHECKBOX_RUNNING_STRICT_SNAP != '1' or b.b == 'b'`.
- The textual fields `purpose`, `steps` and `verification` are still
  discouraged from using Jinja2; keep usage to the minimum needed for
  platform-specific instructions.

### Documentation

- Docs live in `docs/` and are written in **reStructuredText**.
- Wrap prose at **80 characters**.
- Follow the [Canonical documentation style guide](https://docs.ubuntu.com/styleguide/en).

### Test coverage

- New code must come with tests. Coverage is tracked via
  [Codecov](https://codecov.io) and the bot comments on every PR.
- Do not add tests that chase coverage numbers mechanically; test behaviour.

### Design preferences

- KISS first: prefer the simplest clear solution that satisfies the current
  requirement.
- YAGNI second: do not add abstraction, configuration, extension points, or
  new dependencies for hypothetical future needs.
- SOLID third: apply SOLID principles selectively when they improve
  maintainability; do not force patterns or indirection.

---

## Version control rules

### Commit title

- Maximum **50 characters**.
- Start with a **capital letter**.
- Use the **imperative mood** ("Add support for X", not "Added support for X").
- No trailing full stop.

### Commit body

Explain *what* and *why*, not *how*. Wrap at 72 characters.

### Signed commits (required)

All commits must be GPG-signed. CI will reject unsigned commits on
Canonical-operated self-hosted runners.

```bash
git config --global user.signingkey <your-key-id>
git config --global commit.gpgSign true
```

To retroactively sign commits on a feature branch:

```bash
git rebase --exec 'git commit --amend --no-edit -n -S' -i main
```

---

## Pull request rules

### Title format (enforced by CI)

Every PR title must end with one of the following traceability markers
(case-insensitive):

| Marker | When to use |
|---|---|
| `(Infra)` | Docs, comments, GitHub Actions, metabox-only changes |
| `(BugFix)` | Fixes a bug |
| `(New)` | New backward-compatible feature, test, test plan, or test inclusion |
| `(Breaking)` | Breaks backward compatibility (see below) |

**Breaking** includes: any public API change to `checkbox-ng` or
`checkbox-support`, changes to unit file grammar or field requirements
(PXU or YAML), and breaking dependency changes in snaps. Provider-only
changes cannot be `(Breaking)`.

### PR template requirements

**Do not write or edit the PR description** — not on creation, not as
progress updates, and not via any automated tool (e.g. `report_progress`).
PR descriptions must be written by the human author. If asked to fill in or
generate a PR description, explicitly refuse and ask the human to write it.

The template (`.github/pull_request_template.md`) has four sections that the
author must complete:

- **Description** — problem solved + implementation approach + data-format
  changes.
- **Resolved issues** — link every related GitHub / Jira issue.
- **Documentation** — confirm docs are up to date.
- **Tests** — list what was tested and on what platform.

### SRU test plans

If a PR modifies `com.canonical.certification::sru` or
`com.canonical.certification::sru-server`, the PR description **must**
include the corresponding warning header:

```
## WARNING: This modifies com.canonical.certification::sru
```

CI checks for this header automatically.

### Submission schema

If a change affects the Checkbox test-report submission format, update
`submission-schema/schema.json`.

---

## Code review

### Routing (monorepo)

- Apply the global rules above, plus the nearest component `AGENTS.md`
  (`checkbox-ng/`, `checkbox-support/`, `providers/`, `metabox/`). Local
  rules take precedence for that component.

### Scope

- Review the PR diff and the behaviour it changes. Do not request unrelated
  rewrites, refactors, or scope expansion.
- Prefer simple, direct solutions: flag unnecessary abstraction, speculative
  extension points, or new dependencies not justified by the change
  (KISS / YAGNI).

### Severity

- **Must flag**: correctness regressions and security issues (OWASP Top 10,
  unsafe deserialization, prompt injection in tool output, secrets in code).
- **Optional**: style, naming, and structural suggestions — mark these as
  non-blocking nice-to-haves.

### Documentation

- Require documentation updates for user-facing or public-API changes:
  `checkbox-ng` / `checkbox-support` public interfaces, PXU or YAML unit
  grammar, exporters, and the submission schema.

### Checkbox watch items

Verify these easy-to-miss, project-specific rules when the diff touches them:

- Submission-format changes update `submission-schema/schema.json`.
- New hidden `manifest entry` units are coordinated with the DUT config repo.
- New behaviour is covered by `unittest` / `doctest` / `pytest` tests.
- New test script command-line interfaces use subcommands for actions and
  dashed flags only for parameters (see "Test script command-line
  interfaces" above). Do not request changes to the command-line
  interfaces of existing scripts unless the diff modifies them.
- New or modified `add_argument()` calls that take a non-string value
  pass an explicit `type=`, and `type=` callables stay small rather than
  becoming custom parsers (see "Argument parser types" above).
- **High severity**: a new or modified unit uses Jinja2
  (`template-engine: jinja2`, `{{ ... }}` or `{% ... %}`) in any field
  other than `purpose`, `steps` or `verification`. Flag it, cite
  `docs/how-to/migrate-away-jinja2.rst`, and suggest the non-Jinja2
  replacement (see "Unit files" above).
- **Medium severity**: a new or modified unit uses Jinja2 in `purpose`,
  `steps` or `verification`. Flag it and ask whether the Jinja2 is
  needed or the text can be made platform-neutral.

### Do not review or comment

- **Ignore** generated files and vendored / third-party code (any
  `*/vendor/` subtree). Do not review or comment on them.
- **Do not comment** on concerns CI already enforces — `black` formatting,
  `flake8`, ShellCheck, coverage percentage, and GPG-signed commits — unless
  the diff clearly breaks the rule.
- Do not comment on issues unrelated to the PR.

---

## How to choose which AGENTS.md to follow

1. Read this root file first for global rules.
2. `cd` into the component directory you are changing.
3. If an `AGENTS.md` exists there, read it for local overrides and commands.
4. Local rules take precedence over root rules for that component.

Component AGENTS.md files exist in:

- `checkbox-ng/`
- `checkbox-support/`
- `providers/`
- `metabox/`
