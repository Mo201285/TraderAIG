# Attribution

## Overview
Attribution links and conversion records are handled by the provider attribution service and the Skro webhook integration.

## Interface
- `governance/attribution/models.py::AttributionLink`
- `governance/attribution/models.py::ConversionResult`
- `governance/attribution/service.py::AttributionService`
- `governance/attribution/skro.py::SkroClient`
- `governance/attribution/skro.py::extract_skro_event`
- `governance/attribution/webhooks.py::handle_skro_webhook`

## Invariants
- Attribution data uses explicit link and conversion records (`governance/attribution/models.py::AttributionLink`, `governance/attribution/models.py::ConversionResult`).
- Skro event signatures are checked by the client before event extraction (`governance/attribution/skro.py::SkroClient::verify_signature`, `governance/attribution/skro.py::extract_skro_event`).

## Side Effects
- The service creates/handles provider attribution and operator-reviewed offer entitlements (`governance/attribution/service.py::AttributionService`).
- The webhook handler processes inbound Skro events (`governance/attribution/webhooks.py::handle_skro_webhook`).

## Verification
- Run from the repository root: `python -m pytest -q`.
