#!/bin/sh
# Start the dashboard. Extra arguments go to server.py (for example --lan).
#
# Automatic refresh from NetApp Insights needs INSIGHTS_API_KEY. Either export it
# before running this script, or run it in a terminal and type it when asked
# (input is hidden and the key is never written to disk).
cd "$(dirname "$0")" || exit 1

if [ -z "${INSIGHTS_API_KEY:-}" ] && [ -t 0 ]; then
  trap 'stty echo; printf "\n"; exit 130' INT
  printf "Insights API key for automatic refresh (hidden, press Enter to skip): "
  stty -echo
  read -r INSIGHTS_API_KEY
  stty echo
  printf "\n"
  trap - INT
  export INSIGHTS_API_KEY
fi

exec python3 server.py "$@"
