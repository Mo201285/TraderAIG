// Risk-policy helpers (review step 4, conflict C2).
//
// The one-position guard is a boolean inside the
// account risk-policy limits. Two rules live here so the detail panel
// and the tests share one implementation:
//  - diffRiskPolicyLimits: which draft fields differ from the live
//    policy, including one_position_only (the panel used to drop it).
//  - riskPolicyResetDropsOnePosition: whether a reset would touch the
//    guard at all, so the panel knows a second explicit confirmation
//    is required before the flag may be dropped.
import type { AccountRiskPolicyLimits } from "../types";

export function diffRiskPolicyLimits(
  draft: AccountRiskPolicyLimits,
  current: AccountRiskPolicyLimits,
): Partial<AccountRiskPolicyLimits> {
  const changed: Partial<AccountRiskPolicyLimits> = {};
  if (draft.max_risk_per_trade !== current.max_risk_per_trade)
    changed.max_risk_per_trade = draft.max_risk_per_trade;
  if (draft.max_daily_loss !== current.max_daily_loss)
    changed.max_daily_loss = draft.max_daily_loss;
  if (draft.max_drawdown !== current.max_drawdown)
    changed.max_drawdown = draft.max_drawdown;
  if (draft.max_open_positions !== current.max_open_positions)
    changed.max_open_positions = draft.max_open_positions;
  if (draft.max_leverage !== current.max_leverage)
    changed.max_leverage = draft.max_leverage;
  if (draft.require_stop_loss !== current.require_stop_loss)
    changed.require_stop_loss = draft.require_stop_loss;
  if (draft.one_position_only !== current.one_position_only)
    changed.one_position_only = draft.one_position_only;
  return changed;
}

export function riskPolicyResetDropsOnePosition(
  override: Partial<AccountRiskPolicyLimits> | undefined,
): boolean {
  return override?.one_position_only === true;
}
