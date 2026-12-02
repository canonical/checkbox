#!/usr/bin/env python3

"""
Expand the high level test plans of the current checkout into a json file.

The git checkout is left to the caller: providers are installed in develop
mode, so the checkout decides which version of the units is expanded. The
output is meant to be given to compare_high_level_testplans.py.
"""

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

NAMESPACE = "com.canonical.certification::"
WATCHED_EXACT = {NAMESPACE + "sru", NAMESPACE + "sru-server"}
WATCHED_PREFIX = NAMESPACE + "client-cert"
MAX_WORKERS = 8


def is_watched(testplan_id: str) -> bool:
    return testplan_id in WATCHED_EXACT or testplan_id.startswith(
        WATCHED_PREFIX
    )


def list_high_level_testplans() -> list[str]:
    """
    Return the ids of the watched test plans known to the installed providers.
    """
    out = subprocess.run(
        ["checkbox-cli", "list", "test plan", "-f", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(
        testplan["name"]
        for testplan in json.loads(out)
        if is_watched(testplan["name"])
    )


def normalize(data):
    """
    Make the expanded test plan independent of the order of its content.

    Keys of objects are sorted (at dump time) and so are all the arrays, as
    neither the order of jobs nor the order of the keys is deterministic.
    """
    if isinstance(data, dict):
        return {k: normalize(v) for k, v in data.items()}
    if isinstance(data, list):
        return sorted(
            (normalize(v) for v in data),
            key=lambda v: json.dumps(v, sort_keys=True),
        )
    return data


def expand_testplan(testplan_id: str):
    out = subprocess.run(
        ["checkbox-cli", "expand", "-f", "json", testplan_id],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return normalize(json.loads(out))


def main(args):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", help="Path of the json file to write.")
    args = parser.parse_args(args)
    testplan_ids = list_high_level_testplans()
    # each expansion is a separate checkbox-cli process taking ~1.5s, so
    # expanding the ~120 plans one by one would take minutes
    # so use a ThreadPoolExecutor
    # os.cpu_count() may report the host's cores, not the CI limits, so cap it
    workers = min(os.cpu_count() or 1, MAX_WORKERS)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        expanded = list(pool.map(expand_testplan, testplan_ids))
    with open(args.output, "w") as fp:
        json.dump(dict(zip(testplan_ids, expanded)), fp, sort_keys=True)
    print("Expanded {} test plans".format(len(testplan_ids)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
