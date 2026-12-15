#!/bin/bash
set -euo pipefail
APP=""
if [ -f /opt/frontend/server.js ]; then
  APP=/opt/frontend
else
  found="$(find /opt/frontend -name server.js -print -quit)"
  APP="$(dirname "$found")"
fi
if [ -z "$APP" ] || [ ! -f "$APP/server.js" ]; then
  echo "Next standalone server.js not found" >&2
  exit 1
fi
mkdir -p "$APP/.next" "$APP/public"
rm -rf "$APP/.next/static"
cp -a /opt/frontend-static "$APP/.next/static"
if [ -d /opt/frontend-public ]; then
  cp -a /opt/frontend-public/. "$APP/public/"
fi
cd "$APP"
export HOSTNAME="${HOSTNAME:-0.0.0.0}"
export PORT="${PORT:-3000}"
exec node server.js
