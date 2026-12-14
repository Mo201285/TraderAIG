/** Unified live-trading reading (Phase 1, bundle §3).
 *
 * The DEVICE is the single source of truth. The site reads the
 * device-pushed snapshot envelope and derives everything from it:
 *  - a missing or stale snapshot means "unavailable", NEVER
 *    "unauthorized" — the cloud's own authorization row is not read
 *    in its place;
 *  - the start control is shown only when the snapshot is fresh, the
 *    account is authorized, the device says it would start, a strategy
 *    is cleared, and the caller owns the account. Phase 1 has no start
 *    button at all (engine start stays on the device); this function
 *    decides whether the ready-state may be shown, and the tests pin
 *    the hidden cases.
 *
 * SNAPSHOT_MAX_AGE_SECONDS mirrors operations/live_state.py; change
 * both together.
 */
import type {
  LiveGrantRequest,
  LiveTradingSnapshotEnvelope,
} from "../types";

export const SNAPSHOT_MAX_AGE_SECONDS = 300;

export type SnapshotState = "fresh" | "stale" | "missing";

export function snapshotState(
  envelope: LiveTradingSnapshotEnvelope | null | undefined,
  nowMs: number = Date.now(),
): SnapshotState {
  if (!envelope || !envelope.snapshot || envelope.received_at == null) {
    return "missing";
  }
  const maxAgeSeconds =
    envelope.max_age_seconds ?? SNAPSHOT_MAX_AGE_SECONDS;
  const ageSeconds = nowMs / 1000 - envelope.received_at;
  if (ageSeconds < 0 || ageSeconds > maxAgeSeconds) return "stale";
  return "fresh";
}

export function liveStartControlVisible(input: {
  snapshot: LiveTradingSnapshotEnvelope | null | undefined;
  isOwner: boolean;
  nowMs?: number;
}): boolean {
  const { snapshot, isOwner } = input;
  if (!isOwner) return false;
  if (snapshotState(snapshot, input.nowMs) !== "fresh") return false;
  const payload = snapshot?.snapshot;
  if (!payload) return false;
  if (!payload.authorized) return false;
  if (!payload.would_start) return false;
  if (!payload.promotion_cleared || payload.promotion_cleared.length === 0) {
    return false;
  }
  return true;
}

export function latestGrantRequest(
  requests: LiveGrantRequest[],
): LiveGrantRequest | null {
  if (!requests || requests.length === 0) return null;
  return requests.reduce((newest, request) =>
    request.requested_at > newest.requested_at ? request : newest,
  );
}
