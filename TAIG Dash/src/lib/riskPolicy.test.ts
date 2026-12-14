// Tests for the risk-policy helpers (src/lib/riskPolicy).
// Run: node --test src/lib/riskPolicy.test.ts
// (Node strips types natively, so imports carry the .ts extension here;
// the app itself imports the module without one, as Vite resolves it.)
import test from "node:test";
import assert from "node:assert/strict";
import {
  diffRiskPolicyLimits,
  riskPolicyResetDropsOnePosition,
} from "./riskPolicy.ts";
import type { AccountRiskPolicyLimits } from "../types/index.ts";

const base: AccountRiskPolicyLimits = {
  max_risk_per_trade: 0.01,
  max_daily_loss: 0.03,
  max_drawdown: 0.1,
  max_open_positions: 5,
  max_leverage: 10,
  require_stop_loss: true,
  one_position_only: false,
};

test("one_position_only on is detected as a change", () => {
  const changed = diffRiskPolicyLimits(
    { ...base, one_position_only: true },
    base,
  );
  assert.deepEqual(changed, { one_position_only: true });
});

test("one_position_only off is detected as a change", () => {
  const changed = diffRiskPolicyLimits(base, {
    ...base,
    one_position_only: true,
  });
  assert.deepEqual(changed, { one_position_only: false });
});

test("no differences means no changes", () => {
  assert.deepEqual(diffRiskPolicyLimits({ ...base }, { ...base }), {});
});

test("numeric and stop-loss changes still detected alongside the flag", () => {
  const changed = diffRiskPolicyLimits(
    {
      ...base,
      max_risk_per_trade: 0.004,
      require_stop_loss: false,
      one_position_only: true,
    },
    base,
  );
  assert.deepEqual(changed, {
    max_risk_per_trade: 0.004,
    require_stop_loss: false,
    one_position_only: true,
  });
});

test("a reset drops the guard only when the override has the flag on", () => {
  assert.equal(
    riskPolicyResetDropsOnePosition({ one_position_only: true }),
    true,
  );
  assert.equal(
    riskPolicyResetDropsOnePosition({ one_position_only: false }),
    false,
  );
  assert.equal(riskPolicyResetDropsOnePosition({}), false);
  assert.equal(riskPolicyResetDropsOnePosition(undefined), false);
});
