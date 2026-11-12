# COMMERCIAL_OFFERS_AND_ENTITLEMENTS_AUDIT

## Current Evidence
Commercial pieces are clearly present in repository structure and tests:
- `offers/eligibility.py`
- `accounts/referral_attribution.py`
- `accounts/referral_rewards.py`
- `providers/fortraders.py`
- tests for offers and referrals

## Reading of Current State
The repository already understands:
- referral attribution
- referral rewards
- provider-linked offer logic
- entitlement-oriented thinking

## What Is Not Yet Proven in This Audit Pack
- full registration -> offer -> referral -> verification -> entitlement -> service-access chain
- production-grade billing/payment activation chain
- whether root owner user logic exists in code or only in target architecture
- whether challenge/tournament service activation is integrated into entitlement state or still parallel

## Current Judgment
Commercial architecture is meaningfully present, but not yet end-to-end certified.

## Required Next Checks
- direct read of offer routes and entitlement logic
- route-level proof for offer verification lifecycle
- provider-linked commercial activation mapping
