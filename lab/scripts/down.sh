#!/usr/bin/env bash
# Delete the kind cluster. Everything is rebuilt from code by up.sh.
set -euo pipefail
kind delete cluster --name nightshift
