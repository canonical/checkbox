# Main Checkbox providers reviewer guidance

In the interest of making the code uniform and maintainable for at least the
Extended Maintenance Period (ESM) that the tests in the main providers usually
outlive, the following describes the code style we follow. There are examples
of deviation from this style in the main providers, but they either have a
motivation or are candidates for refactoring.

This document is not a replacement for automated linting, it is a supplement.

The following rules are not set in stone, but if you want to bypass them,
you need to provide a clear rationale in the PR or in the comments of the
code itself.

# Dependencies

Dependencies are very painful to manage in Checkbox because every Ubuntu
version still under ESM must be supported. Avoid using dependencies at
all costs.

If a dependency can't be avoided:
- Pick a library that is already packaged, it must be available for
Ubuntu 18.04+.
- If a package is not available, creating it/backporting it is possible in our
PPA but you will have to do it.
- If your dependency has a binary dependency, it must be available for all
architectures we support.
- Even if your test isn't supposed to run on older versions of the OS, your
unit tests may still import it. You must mock it, adding the dependency to
tox.ini is not enough.
- Vendoring is an option, but we would prefer to avoid it.
- Dependencies with side effects (like services) are not acceptable.
- Consider the license of the dependency, Checkbox is GPLv3, the dependency
must be compatible.

# Python tests

In the interest of uniformity, we try to limit the APIs that we use.
Additionally, there are several recurrent issues that we would like to start
catching before landing tests.

- Don't use `os.path`, use `pathlib` instead. [^1]
- Don't use `%` formatting, use f-string or `.format` instead. [^1]
- Don't use `os` process management (`system`, `popen` etc.), use `subprocess`. [^1][^2]
- Don't use fixed `time.sleep` beside for polling. Poll instead. [^2]
- Don't destroy command output if possible. [^3]
- Don't wrap `subprocess` calls in your `run_command` function. [^1][^2]
- Don't customize `argparse.ArgumentParser` needlessly. [^1]
- Don't use regexes. [^2]
- Don't disable/ignore linting rules. [^1]
- Don't write anything other than `main()` under `if __name__ == "__main__":` [^1][^4]
- Don't import other `bin/` scripts. Move code to `checkbox-support` instead. [^1]
- Don't `print('error message')` and `exit(1)`. [^1][^2]
`raise SystemExit('error message')` instead.
- Always look if a common utility function is provided by `checkbox-support` [^1]
- Always use `argparse.ArgumentParser` to parse your cli arguments unless your script genuinely does not need any parameters. Even if it's just a single positional parameter, write a simple `ArgumentParser` instead of just using `sys.argv[1]` [^1]
- Always print a command output that doesn't match the form you expect. For example: `Expected value='a', but got 'b' instead` [^3]
- Always favour `subprocess.check_...` functions when launching a command. Avoid `subprocess.Popen` unless absolutely necessary. [^2][^3]
- Always favour parsing `json` output rather than free text. [^2][^3]
- Always `slugify` free form text in resources (or at least, always remove
newlines) [^2]
- Always use context managers when doing an action to be undone before exit. [^2][^3]
- Always print parameters if they aren't hardcoded or default (i.e. provided via Environment variables) [^3]
- Always provide a concrete example of what a regex pattern is expected to parse in a comment near the pattern string. [^1]

# CLI Style Guide for Python Tests

To make the arguments passed to python tests easy to read, please follow these guidelines when designing your `argparse.ArgumentParser`.

- Design the CLI as `command subcommand [subcommand ...] --param value`
so the command reads like a sentence or a traditional function call: positional subcommands (`argparse`
subparsers) select *what* to do, dashed flags are only for parameters that control *how* it is done. [^1]
  - Good: `ethernet_test.py speed --threshold-percentage 50`
  - Good: `rtc_test.py alarm --rtc rtc0`
  - Good: `stress_ng_test.py disk --device sda --base-time 240`
  - Bad: `ethernet_test.py --speed --threshold-50` (`--speed` is an action
  disguised as a flag, `--threshold-50` bakes the value into the flag name)
  - Bad: `package_update.py --verify-upgrade --log-path "$path" foo`, prefer
  `package_update.py verify-upgrade foo --log-path "$path"`
  - Bad: `can_bus.py --check-links --expected-count 2`, prefer
  `can_bus.py check-links --expected-count 2`
  - Bad: `firmware_info.py --get-version`, prefer `firmware_info.py get-version`

Good external examples include `snap`, `systemctl`, and `nmcli`.
  - However, note that `systemctl` and `nmcli` genuinely have a lot of features that require them to have deeply nested subcommand chains. **Your test is very unlikely to be this complicated**. Do not use multiple subcommand verbs unless absolutely necessary.

# PlainboXUnits (PXUs)

Similarly to Python tests, PXUs often expose recurrent issues that we have to
catch at review time. Here are the most common ones

## Checkbox Jobs:

- Don't destructively redirect command output. [^3]
- Don't write nested `for` and `if` in the command section. [^1][^2]
- Don't write bash scripts, use python instead. [^2][^4]
- Don't use `in` in resource expression, prefer adding a new resource fields. [^1][^2]
- Don't use `awk`, limit the use of `sed`. Use python instead. [^1][^2]
- Always declare the environment variables your test needs. [^2][^5]

## Checkbox Templates:
- Don't use jinja. [^1][^2][^3][^5]
- Don't template non-`slugify`d fields in IDs. [^2]
- Always assume there are spaces in resource fields if they weren't explicitly
removed. [^2]
- Always add template fields at the end of the IDs. [^3]

## Checkbox Test Plans:
- Don't rely on Checkbox fixing your dependencies. If your test needs a
dependency, always add it to the test plan. [^5]
- Don't use regex inclusion, use template ids instead. [^5]
- Don't assume tests are going to be executed in the order you include them. [^2]
- Always verify your modification via `list-bootstrapped` and `expand` [^3]



[^1]: Uniformity and maintainability.
[^2]: Recurrent source of bugs.
[^3]: Simplifies debugging/reproducing issues.
[^4]: Bypasses most quality pipelines.
[^5]: Legacy compatibility behaviour now deprecated.
