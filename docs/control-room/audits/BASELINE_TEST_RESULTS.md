# BASELINE_TEST_RESULTS

## Verified by direct inspection in this audit pass
### Challenge / Tournament test files found
- `tests/test_challenge_programs.py`
- `tests/test_challenge_tournament_window.py`
- `tests/test_challenge_live_resolution.py`
- `tests/test_challenge_policy.py`
- `tests/test_challenge_server_offset.py`

### Provider registry test files found
- `tests/test_external_provider_registry.py`

### Verification gate script found
- `scripts/verify_all.ps1`

## Important caution
Historical documents claim large passing counts and advanced closure status.
This audit pass has **not yet re-run the full test suite from the real repository**.
Therefore:
- test existence is verified
- test intent is partially verified
- current passing status is **not yet re-certified in this report**

## Next verification action
Run targeted and then full-suite test passes from the real repository and record:
- total collected
- total passed
- total failed
- known infra-sensitive failures
- duration
- exact command used
