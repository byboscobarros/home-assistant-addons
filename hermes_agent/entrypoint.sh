#!/bin/sh
set -eu
umask 077
/opt/hermes/.venv/bin/python /usr/local/lib/ha-hermes/configure.py
exec /opt/hermes/docker/entrypoint-dispatch.sh /usr/local/bin/ha-hermes-main "$@"
