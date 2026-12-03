#!/bin/sh
# Start the CVO case dashboard. Passes any flags through to server.py.
cd "$(dirname "$0")" || exit 1
exec python3 server.py "$@"
