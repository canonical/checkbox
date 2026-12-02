#!/usr/bin/env python3

"""
Require a warning in the PR description for each modified high level test plan.

Takes two snapshots made by snapshot_high_level_testplans.py (one of the PR
and one of main). The PR description is read from the PR_BODY environment
variable. Exits with 1 if a modified test plan is not acknowledged by a line
like:

    ## WARNING: This modifies com.canonical.certification::sru
"""

import argparse
import difflib
import json
import os
import sys

MAX_DIFF_LINES = 100


def open_json(json_file: str) -> dict:
    with open(json_file) as fp:
        return json.load(fp)


def diff_testplans(this_branch: dict, main: dict) -> list[str]:
    """
    Return the ids of the test plans that were changed or removed by the
    branch. Test plans only present in the branch are new, so nobody can be
    surprised by their modification.
    """
    return sorted(
        testplan_id
        for testplan_id, content in main.items()
        if this_branch.get(testplan_id) != content
    )


def warning_for(testplan_id: str) -> str:
    return "## WARNING: This modifies " + testplan_id


def has_warning(pr_body: str, testplan_id: str) -> bool:
    """
    Check that the whole line is there, so that the warning for
    `...::sru-server` doesn't count as the one for `...::sru`.
    """
    expected = warning_for(testplan_id)
    return any(line.strip() == expected for line in pr_body.splitlines())


def show_diff(testplan_id: str, this_branch: dict, main: dict) -> None:
    def dump(content):
        if content is None:
            return []
        return json.dumps(content, indent=2, sort_keys=True).splitlines()

    diff = list(
        difflib.unified_diff(
            dump(main.get(testplan_id)),
            dump(this_branch.get(testplan_id)),
            fromfile="main/" + testplan_id,
            tofile="this_branch/" + testplan_id,
            lineterm="",
        )
    )
    print("\n".join(diff[:MAX_DIFF_LINES]))
    if len(diff) > MAX_DIFF_LINES:
        print("... {} more lines".format(len(diff) - MAX_DIFF_LINES))


def compare(this_branch_file: str, main_file: str, pr_body: str) -> int:
    this_branch = open_json(this_branch_file)
    main = open_json(main_file)
    modified = diff_testplans(this_branch, main)
    if not modified:
        print("No difference found in the high level test plans")
        return 0
    missing = []
    for testplan_id in modified:
        print("Difference of {}".format(testplan_id))
        show_diff(testplan_id, this_branch, main)
        if not has_warning(pr_body, testplan_id):
            missing.append(testplan_id)
    if not missing:
        print("Warnings are correctly posted in the PR description")
        return 0
    print("Missing warning for the modification of:")
    print("Include the following in your PR description:")
    for testplan_id in missing:
        print("  " + warning_for(testplan_id))
    return 1


def main(args):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("this_branch", help="Snapshot of the PR.")
    parser.add_argument("main", help="Snapshot of main.")
    args = parser.parse_args(args)
    return compare(args.this_branch, args.main, os.environ.get("PR_BODY", ""))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
