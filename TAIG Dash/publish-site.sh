#!/usr/bin/env bash
# Unified site publish — the ONLY supported path to bucket traderaig-web.
# Source of truth: this directory (repo TAIG Dash). dashbuild is retired.
# Mandatory gates (2026-12-14 wrong-source incident): production env,
# bundle grep, snapshot exclusion, index no-cache, CloudFront invalidation.
# Phase-0 (2026-12-25): contextual loopback gate (the bundle legitimately
# contains a loopback-REFUSAL guard string; only a loopback URL used as
# an API/base address fails), per-class cache tiers so robots.txt /
# favicon / brand are never immutable-year cached.
set -euo pipefail
cd "$(dirname "$0")"
grep -q 'VITE_API_URL=https://d35x0cal9sjzhs.cloudfront.net' .env.production
if grep -Eq 'VITE_API(_BASE)?_URL=https?://(127\.0\.0\.1|localhost)' .env.production; then
  echo 'GATE FAIL: loopback API URL in .env.production' >&2; exit 1
fi
npm run build
# Gates: no loopback URL in bundle (bare guard strings allowed),
# cloud API + cognito + brand present, no public prices.
if grep -rEq 'https?://(127\.0\.0\.1|localhost)(:[0-9]+)?(/|"|'"'"'|`)' dist/assets; then
  echo 'GATE FAIL: loopback URL in bundle' >&2; exit 1
fi
grep -rq 'd35x0cal9sjzhs.cloudfront.net' dist/assets
ls dist/assets | grep -qi cognito
test -f dist/brand/traderaig-logo.png
test -f dist/brand/traderaig-hero.png
test -f dist/favicon.ico
test -f dist/robots.txt
ls dist/env/*.hdr >/dev/null
# HDRI self-hosted (2026-12-26): no third-party runtime fetch hosts.
if grep -rEq 'githack|githubusercontent' dist/assets; then
  echo 'GATE FAIL: third-party HDRI host string in bundle' >&2; exit 1
fi
if grep -rEq '\$(129|399)\b' dist/assets dist/index.html; then
  echo 'GATE FAIL: public price in bundle (launch pending)' >&2; exit 1
fi
echo 'gates ok — publishing'
command -v aws >/dev/null || { echo 'BLOCKED: aws CLI/credentials unavailable on this host; publish not attempted' >&2; exit 2; }
# Hashed assets: immutable. Everything else gets its own tier below.
aws s3 sync dist/assets/ s3://traderaig-web/assets/ --delete \
  --cache-control "public,max-age=31536000,immutable"
# Versioned HDRI env asset: immutable (hash in filename).
aws s3 sync dist/env/ s3://traderaig-web/env/ \
  --cache-control "public,max-age=31536000,immutable"
# Brand + favicon + robots: short cache, never immutable-year.
aws s3 sync dist/brand/ s3://traderaig-web/brand/ \
  --cache-control "public,max-age=86400"
aws s3 cp dist/favicon.ico s3://traderaig-web/favicon.ico \
  --cache-control "public,max-age=3600"
aws s3 cp dist/robots.txt s3://traderaig-web/robots.txt \
  --cache-control "public,max-age=3600" --content-type "text/plain"
# Any other top-level dist files except index + the live snapshot.
# register-snapshot.json is NEVER synced/deleted here: the cloud
# publisher owns it on its 5-minute cadence.
for f in dist/*; do
  base="$(basename "$f")"
  case "$base" in
    assets|brand|env|index.html|favicon.ico|robots.txt|register-snapshot.json) continue ;;
  esac
  if [ -f "$f" ]; then
    aws s3 cp "$f" "s3://traderaig-web/$base" --cache-control "public,max-age=3600"
  fi
done
aws s3 cp dist/index.html s3://traderaig-web/index.html --cache-control "no-cache"
aws cloudfront create-invalidation --distribution-id E7C3JUZ6AI9XD --paths "/*"
