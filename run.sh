#!/bin/sh
# Start the dashboard. Extra arguments go to server.py (for example --lan).
#
# Automatic refresh from NetApp Insights needs INSIGHTS_API_KEY. It is taken from, in order:
#   1. the INSIGHTS_API_KEY environment variable
#   2. the file .insights-key next to this script (keep it chmod 600; it is git-ignored)
#   3. a hidden prompt, when run in a terminal
cd "$(dirname "$0")" || exit 1

if [ -z "${INSIGHTS_API_KEY:-}" ] && [ -f .insights-key ]; then
  perm=$(stat -f '%Lp' .insights-key 2>/dev/null)
  [ "$perm" = "600" ] || echo "warning: .insights-key should be chmod 600 (currently $perm)" >&2
  INSIGHTS_API_KEY=$(head -n 1 .insights-key | tr -d '\r\n')
  export INSIGHTS_API_KEY
fi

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
