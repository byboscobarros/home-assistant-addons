#!/bin/sh
set -eu

if ! /opt/hermes/.venv/bin/python /usr/local/lib/ha-hermes/prepare_native_ha.py; then
    echo "[ha-hermes] Continuing without a confirmed native Home Assistant plugin." >&2
fi
exec /opt/hermes/docker/main-wrapper.sh "$@"
