import type { ProvenanceStatus } from "@/lib/types";

// The names a reviewer's "Unidentified" and "Non-speaker" marks publish. The
// public speaker list carries no speaker_status, so the name is the only signal.
// Keep in step with MARKED_NAME in ev-accounts
// backend/src/lib/meetingReview/approve.ts and the defaults in src/review.py.
export const PLACEHOLDER_SPEAKER_NAMES: ReadonlySet<string> = new Set([
  "Unidentified Speaker",
  "Non-speaker",
]);

export function isPlaceholderSpeaker(displayName: string | null): boolean {
  return displayName !== null && PLACEHOLDER_SPEAKER_NAMES.has(displayName.trim());
}

// A speaker's provenance badge, or null for no badge. A placeholder has no
// identity to verify or predict, so it gets none: a reviewer marking a voice
// "Unidentified Speaker" sets id_method = human_review, which would otherwise
// read as "✓ Verified" (on-the-record #325).
export function speakerStatus(
  idMethod: string | null,
  displayName: string | null,
): ProvenanceStatus | null {
  if (isPlaceholderSpeaker(displayName)) return null;
  return idMethod === "human_review" ? "verified" : "predicted";
}
