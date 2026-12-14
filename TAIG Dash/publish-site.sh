#!/usr/bin/env bash
# Unified site publish — the ONLY supported path to bucket traderaig-web.
# Source of truth: this directory (repo TAIG Dash). dashbuild is retired.
# Mandatory gates (2026-12-14 wrong-source incident): production env,
# bundle grep, snapshot exclusion, index no-cache, CloudFront invalidation.
set -euo pipefail
cd "$(dirname "$0")"
grep -q 'VITE_API_URL=https://d35x0cal9sjzhs.cloudfront.net' .env.production
npm run build
# Gates: loopback absent, cloud API + cognito + brand present.
if grep -rq '127\.0\.0\.1:8000' dist/assets; then echo 'GATE FAIL: loopback in bundle' >&2; exit 1; fi
grep -rq 'd35x0cal9sjzhs.cloudfront.net' dist/assets
ls dist/assets | grep -qi cognito
test -f dist/brand/traderaig-logo.png
test -f dist/brand/traderaig-hero.png
echo 'gates ok — publishing'
aws s3 sync dist/ s3://traderaig-web/ --delete \
  --exclude "register-snapshot.json" --exclude "index.html" \
  --cache-control "public,max-age=31536000,immutable"
aws s3 cp dist/index.html s3://traderaig-web/index.html --cache-control "no-cache"
aws cloudfront create-invalidation --distribution-id E7C3JUZ6AI9XD --paths "/*"
