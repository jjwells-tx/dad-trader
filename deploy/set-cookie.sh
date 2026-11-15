#!/bin/bash
# Save (or replace) Dad's InvestorPlace login cookie on the server, then refresh the newsletters and the site.
#
#   bash /opt/dad-trader/deploy/set-cookie.sh
#
# Get the cookie: sign in to investorplace.com in Chrome, open https://investorplace.com/growthinvestor/portfolio/,
# open DevTools (Cmd+Option+I) > Network, reload, click the "portfolio/" request, and under Request Headers copy
# the whole value of "cookie". The login lasts about two weeks; when the rung sheet says the newsletter data is
# stale, run this again with a fresh copy. The cookie is a login: it's stored readable by this user only.
set -euo pipefail
APP=/opt/dad-trader
FILE=/etc/dad-trader/investorplace.cookie

if ! grep -q "trader newsletters" "$APP/publish.sh" 2>/dev/null; then
  echo "This server's refresh script predates newsletters. Re-run deploy/install.sh once first, then this."
  exit 1
fi
echo "Paste the cookie value and press Enter (input hidden):"
read -rs COOKIE; echo
COOKIE="${COOKIE#[Cc]ookie: }"
[[ -z "$COOKIE" ]] && { echo "Nothing pasted; keeping the current cookie."; exit 1; }
( umask 077; printf '%s\n' "$COOKIE" > "$FILE.new" )
unset COOKIE
cd "$APP" && source .venv/bin/activate
if python -m trader newsletters --cookie-file "$FILE.new"; then
  mv "$FILE.new" "$FILE"
  echo "Saved. Republishing the site..."
  "$APP/publish.sh"
else
  rm -f "$FILE.new"
  echo "That cookie didn't work (InvestorPlace sent the login page). Copy it again right after signing in."
  exit 1
fi
