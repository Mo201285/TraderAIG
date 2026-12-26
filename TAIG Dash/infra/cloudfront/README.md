# CloudFront phase-0: true asset 404 + security headers

Status 2026-12-25: **prepared, not applied** — no AWS identity
available to the agent holds `cloudfront:*` or `s3:ListBucket` on
`traderaig-web` (cloud instance role: snapshot `PutObject` only,
verified AccessDenied on GetDistribution/ListDistributions/
ListBucket/HeadObject). Apply in the AWS console (Mohamed session)
or grant a scoped publish identity, then re-verify live.

Distribution: `E7C3JUZ6AI9XD` (site `d3hjgigs1uzgvq.cloudfront.net`),
origin bucket `traderaig-web` (eu-north-1).

## 1. True 404 for assets, SPA fallback for app routes

Current behaviour: custom error responses map 403/404 -> `/index.html`
200, so a missing `/assets/*.js` returns the HTML shell.

Fix: remove the blanket error-response mapping and rewrite only
extensionless app routes to `/index.html` in a viewer-request
CloudFront Function (`spa-rewrite.js` in this directory):

- `/`, `/login`, `/dashboard`, ... (no file extension) -> `/index.html`
- `/assets/*`, `/brand/*`, `/favicon.ico`, `/robots.txt`,
  `/register-snapshot.json`, any path with an extension -> pass
  through; a missing object then returns the origin 403/404 as-is.

Keep a custom error response ONLY if desired for a branded 404 page
with response code 404 (never 200). After applying, verify:
missing asset = 404, `/login` = 200 shell, snapshot = 200 JSON.

## 2. Response headers policy

Create a CloudFront response-headers policy from
`response-headers-policy.json` in this directory and attach it to
the default cache behaviour. CSP allows exactly what the bundle
uses: self scripts/styles (inline styles required by React style
props), Google Fonts CSS/font files, the cloud API host, and
Cognito (eu-north-1 IdP + hosted-UI domain). No prices/launch
surface is affected. After attaching, test the sign-in surface
(login page renders, Cognito redirect reachable) before calling
it done; roll back by detaching the policy.

Headers: CSP, HSTS (1y, includeSubDomains), X-Content-Type-Options
nosniff, X-Frame-Options DENY (+ frame-ancestors 'none' in CSP),
Referrer-Policy strict-origin-when-cross-origin,
Permissions-Policy (camera/mic/geolocation/payment off).
