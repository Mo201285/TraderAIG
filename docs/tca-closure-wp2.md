# WP-2 TCA closure (shadow only)

`operations/tca.py` — stdlib only, `live_effect: "none"` everywhere.

- Arrival-price implementation-shortfall decomposition:
  `total_price = delay + spread + execution` (bps of arrival mid,
  side-signed), plus fees/commission and funding/swap bps when
  measurable.
- Unknown components are named, never zero. MT5 commission absent
  from fills stays `commission_not_exposed_by_mt5_api`.
- Attempt model covers open / close / modify on MT5 and CEX venues
  as shadow measurement records; modify without a fill names its
  price components unmeasurable. No executor behaviour changes.
- Scorecards per account × venue × symbol × hour (UTC) × regime ×
  action; totals are never combined across accounts.
- Cost realisation vs simulation assumption with ±20% tolerance;
  incomplete paired rows yield `insufficient_data`, never a pass.
- `weekly_review_markdown` generates the weekly review artifact.

Explicit gaps: not wired to live executors/feeds yet (close/modify
and CEX attempts enter only as records handed to the model);
submit-time quote must be captured by wiring to split delay/spread/
execution; market-impact separation beyond execution-vs-touch needs
book depth not currently recorded; scheduling the weekly review and
any hard gate on cost realisation are separate governance decisions.
