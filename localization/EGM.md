# Localization

## Overview
The localization package declares the supported locale and region catalog and exposes a localization service.

## Interface
- `localization/registry.py::TRADE_AUTHORITY`
- `localization/registry.py::IS_AUTHORISATION`
- `localization/registry.py::LOCALES`
- `localization/registry.py::SOURCE_LOCALE`
- `localization/registry.py::LOCALE_LABELS`
- `localization/registry.py::LOCALE_DIRECTIONS`
- `localization/registry.py::KNOWN_VENUES`
- `localization/registry.py::REGIONS`
- `localization/registry.py::REGION_SPEC`
- `localization/registry.py::LocalizationService`

## Invariants
- Locale and region declarations are centralized in the registry module (`localization/registry.py::LocalizationService`).

## Side Effects
- None explicitly declared beyond locale lookup/rendering through the service (`localization/registry.py::LocalizationService`).

## Verification
- Run from the repository root: `python -m pytest -q`.
