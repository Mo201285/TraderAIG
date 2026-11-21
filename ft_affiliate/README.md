# ForTraders affiliate collector

This package reads only the visible authenticated
`https://app.fortraders.com/trading/affiliate` page from a local Chrome DevTools
endpoint. It never reads cookies, storage, hidden framework state, network
responses, or full page HTML. Collection stores normalized wallet/referral
statistics and commission rows in `.data/ft_affiliate.sqlite3`; it never creates
an entitlement.

## Run

The package uses the safe, disabled example config by default:

```powershell
python -m ft_affiliate collect
python -m ft_affiliate claim --customer-id 1042 --ref trader-user-id
python -m ft_affiliate provision
```

`collect` requires Chrome to be running with remote debugging enabled and the
authenticated affiliate page open. For a custom local setup, copy
`config.example.toml` to another TOML file and pass it with `--config`. Set
`TRADERAIG_API_URL` to override the URL in the TOML file. The webhook secret is
read only from `FT_AFFILIATE_WEBHOOK_SECRET`; it is never persisted.

The default rule grants only positive `first` commissions, mapped to catalog
product `challenge_basic`. Other commission types do not match unless an
operator explicitly adds a rule. The package does not set price or duration;
the receiving app catalog owns those values.

Outbound delivery requires all three gates: TOML `enabled = true`, TOML
`dry_run = false`, and an explicit `provision --apply`. The default command is
a preview; `provision --dry-run` also forces preview mode. `--apply` may create
pending queue records even while delivery is disabled, but it never sends until
all delivery gates pass. Attempts use deterministic entitlement IDs,
`Idempotency-Key`, signed raw JSON, exponential retry delays, a configurable
maximum attempt count, and dead-letter state. Provisioning recovers
`provisioning` records older than ten minutes. Retryable failures are attempted
again on a later `provision --apply` invocation after their stored backoff.

## Identity and selector limits

When a visible commission transaction ID exists it is the stable identity
source. Otherwise the fallback ID uses customer ID, type, product, and occurrence date,
deliberately excluding mutable commission amount and purchase price. Identical
same-customer transactions with those same fields can collide; if a source
changes a field in the fallback identity, it can appear as a new commission.
The source page does not provide an immutable source ID in every table, so this
residual duplicate-grant risk cannot be eliminated locally.
Once queued, a commission has one unique entitlement row and a stable event ID.

The browser extractor assumes a visible HTML table with recognizable headers
for Customer ID, commission type, amount, purchase price, product, and date.
Dates accept ISO formats and day-first `DD/MM/YYYY`; ambiguous slash dates are
interpreted day-first.
It reads visible `dt`/`dd` or `data-stat-label`/`data-stat-value` pairs for
wallet/referral statistics and follows a visible `Next` link only when it points
to the same page with recognized pagination query parameters. These selectors
have not been verified against a live authenticated ForTraders account. Any
unrecognized table, unsupported Next button, or unsupported query parameter
fails closed rather than guessing.
