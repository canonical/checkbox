#!/bin/sh
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PROVIDERPATH=$(mktemp -d)
export PROVIDERPATH
trap 'rm -f -- "$PROVIDERPATH/checkbox-provider-base.provider"; rmdir -- "$PROVIDERPATH"' EXIT

/usr/bin/python3 "$root/providers/base/manage.py" develop
checkbox-cli launcher --dont-suppress-output "$@" "$root/sutton-bmc.launcher"
