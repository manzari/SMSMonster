#!/usr/bin/env sh
# Renders the landing page screenshots into promo/images from the demo server (two simulated modems).
# Usage: scripts/promo-shots.sh   (env: PLAYWRIGHT_VERSION)
set -eu
cd "$(dirname "$0")/.."
PW=${PLAYWRIGHT_VERSION:-1.65.0}
PW_IMAGE=mcr.microsoft.com/playwright:v$PW-noble
DEMO=smsmonster-promo-demo
NODE_VOLUME=smsmonster-promo-node
SHOTS_VOLUME=smsmonster-promo-shots

cleanup() {
  docker rm -f "$DEMO" >/dev/null 2>&1 || true
  docker volume rm "$SHOTS_VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup

echo "==> building the demo image"
docker build -q -f Dockerfile.dev -t smsmonster:dev . >/dev/null
docker run --rm -v "$NODE_VOLUME":/pw "$PW_IMAGE" sh -c "cd /pw && npm i -s playwright@$PW"

echo "==> starting the demo server"
# No network: the demo's webhook targets are made up and must never be called.
docker run -d --name "$DEMO" --network none -v "$PWD":/app:ro \
  -e SMSMONSTER_DATA_DIR=/tmp/demo -e DEMO_INTERVAL=5 -e DEMO_ONCE=1 \
  smsmonster:dev python tests/demo_server.py >/dev/null

echo "==> taking screenshots"
docker run --rm --network "container:$DEMO" -e NODE_PATH=/pw/node_modules \
  -v "$NODE_VOLUME":/pw:ro -v "$PWD/scripts":/s:ro -v "$SHOTS_VOLUME":/out \
  "$PW_IMAGE" node /s/promo-screenshots.js

echo "==> converting to WebP"
mkdir -p promo/images
docker run --rm -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
  -v "$SHOTS_VOLUME":/in:ro -v "$PWD/promo/images":/out alpine:3.24 sh -ec '
    apk add -q --no-cache libwebp-tools >/dev/null
    for png in /in/*.png; do
      webp="/out/$(basename "${png%.png}").webp"
      cwebp -quiet -q 82 "$png" -o "$webp"
      chown "$HOST_UID:$HOST_GID" "$webp"
    done'
ls promo/images
