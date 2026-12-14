#!/bin/sh
set -eu

(cd /app && .venv/bin/python -m jobbot.seed_catalog --if-empty) &

exec node node_modules/next/dist/bin/next start --hostname 0.0.0.0
