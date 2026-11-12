# Providers

## Overview
Provider modules adapt registered external providers and research sources into local contracts and expose partner webhook verification/handling.

## Interface
- `providers/base.py::ExternalProviderAdapter`
- `providers/fortraders.py::PROVIDER_ID`
- `providers/fortraders.py::PROVIDER_NAME`
- `providers/fortraders.py::PROVIDER_TYPE`
- `providers/fortraders.py::REFERRAL_PROGRAM`
- `providers/fortraders.py::TRACKING_METHOD`
- `providers/fortraders.py::VERIFICATION_METHOD`
- `providers/fortraders.py::SUPPORTED_VENUES`
- `providers/fortraders.py::SUPPORTED_ACCOUNTS`
- `providers/fortraders.py::ForTradersProviderAdapter`
- `providers/network.py::TRADE_AUTHORITY`
- `providers/network.py::IS_AUTHORISATION`
- `providers/network.py::ATTESTATION_STATUSES`
- `providers/network.py::VENUE_STATES`
- `providers/network.py::PartnerNetworkService`
- `providers/seed.py::seed_default_providers`
- `providers/sources.py::ExternalSourceAdapter`
- `providers/sources.py::canonical_hash`
- `providers/sources.py::KNOWN_MARKET_SYMBOLS`
- `providers/sources.py::normalize_arxiv_rss`
- `providers/sources.py::normalize_github_event`
- `providers/sources.py::normalize_macro_event`
- `providers/sources.py::normalize_sentiment_snapshot`
- `providers/sources.py::normalize_ssrn_paper`

## Invariants
- The ForTraders adapter is explicitly read-only (`providers/fortraders.py::ForTradersProviderAdapter`).
- Inbound webhook signatures are checked by the shared signature verifier (`providers/webhooks.py::verify_signature`).

## Side Effects
- Provider adapters/source adapters communicate with external provider interfaces (`providers/base.py::ExternalProviderAdapter`, `providers/sources.py::ExternalSourceAdapter`).
- Partner webhook handling is exposed by the webhook service (`providers/webhooks.py::WebhookService`).

## Verification
- Run from the repository root: `python -m pytest -q`.
