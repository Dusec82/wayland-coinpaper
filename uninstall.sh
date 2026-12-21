#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
exec python3 -B "$here/install.py" --uninstall "$@"
