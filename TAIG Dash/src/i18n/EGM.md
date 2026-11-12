# Dashboard Localization

## Overview

`translations.ts` provides the shared English and Arabic product copy used by
the application shell and login screen.

## Interface

- `translations.en` and `translations.ar` contain the localized strings and
  feature labels.
- `T` derives its type from `typeof translations.en`.

## Invariants

- The supported `Language` keys are `"en"` and `"ar"`; the application and
  components select copy using those keys.
- The `dir` field is `"ltr"` for English and `"rtl"` for Arabic.
- The dictionary contains copy, not fetched operational metrics; it must not
  be treated as a source of live system values.

## Side Effects

- None. The module exports static dictionaries and a compile-time type.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
