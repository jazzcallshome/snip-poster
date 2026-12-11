#!/bin/bash
# Builds and installs the Mac app (see mac/build.sh).
exec "$(cd "$(dirname "$0")" && pwd)/mac/build.sh" "$@"
