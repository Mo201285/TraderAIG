# Cex

## Overview
This package builds the CEX execution gateway and contains adapters for supported venues.

## Interface
- `execution/cex/gateway.py::CexGateway`
- `execution/cex/gateway.py::build_cex_executor`
- `execution/cex/venues.py::VenueLockedError`
- `execution/cex/venues.py::VenueAdapter`
- `execution/cex/venues.py::BinanceVenue`
- `execution/cex/venues.py::OKXVenue`
- `execution/cex/venues.py::BybitVenue`
- `execution/cex/venues.py::build_venue`

## Invariants
- Venue adapters reject locked venue operations (`execution/cex/venues.py::VenueLockedError`, `execution/cex/venues.py::VenueAdapter`).
- Gateway construction is centralized (`execution/cex/gateway.py::build_cex_executor`).

## Side Effects
- Gateway/venue calls cross into configured CEX venue interfaces (`execution/cex/gateway.py::CexGateway`, `execution/cex/venues.py::BinanceVenue`, `execution/cex/venues.py::OKXVenue`).

## Verification
- Run from the repository root: `python -m pytest -q`.
