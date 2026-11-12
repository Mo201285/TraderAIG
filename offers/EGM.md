# Offers

## Overview
Offer eligibility evaluates an offer window and the service handles offer redemption workflows.

## Interface
- `offers/eligibility.py::TRADE_AUTHORITY`
- `offers/eligibility.py::IS_AUTHORISATION`
- `offers/eligibility.py::OFFER_ACTOR`
- `offers/eligibility.py::CONDITION_KEYS`
- `offers/eligibility.py::REASONS`
- `offers/eligibility.py::offer_window`
- `offers/eligibility.py::OfferService`
- `offers/eligibility.py::verification_reason`

## Invariants
- Window eligibility is resolved through the offer-window function (`offers/eligibility.py::offer_window`).
- Redemption operations are owned by `OfferService` (`offers/eligibility.py::OfferService`).

## Side Effects
- Offer redemption is handled by the service boundary (`offers/eligibility.py::OfferService`).

## Verification
- Run from the repository root: `python -m pytest -q`.
