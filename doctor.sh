#!/bin/sh
# TURMO connection doctor: checks ini, TCP, HTTP, hello
# delivery and hook registrations. Changes nothing.
cd "$(dirname "$0")" || exit 1
uv run python doctor.py "$@"
