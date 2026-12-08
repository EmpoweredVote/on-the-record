// Shapes returned by the ev-accounts meeting-review routes
// (/api/admin/meetings/:id/review*). Mirrors reviewStore.ts and approve.ts.
export type ReviewStatus = "unreviewed" | "proposed" | "approved";
export type SpeakerStatus = "unidentified" | "non_speaker" | null;

export interface SpeakerReview {
  meetingId: string;
  label: string;
  status: ReviewStatus;
  speakerStatus: SpeakerStatus;
  displayName: string | null;
  politicianId: string | null;
  politicianSlug: string | null;
  localSlug: string | null;
  learnVoice: boolean;
  acceptedSuggestion: boolean;
  /** Suggested name a reviewer rejected; the suggestion is hidden while it equals this. Older backends omit it. */
  rejectedSuggestion?: string | null;
  proposedBy: string | null;
  proposedAt: string | null;
  approvedBy: string | null;
  approvedAt: string | null;
  /** Sent by the speaker save routes (ev-accounts), not by GET: whether the row may learn a voice now. */
  canLearnVoice?: boolean;
}

export interface PendingMerge {
  id: string;
  meetingId: string;
  sourceLabel: string;
  targetLabel: string;
  similarity: number | null;
  verdict: string;
  proposedBy: string;
  appliedAt: string | null;
}

export interface ReviewSuggestion {
  name: string;
  source: string;
  politicianId?: string | null;
  localSlug?: string | null;
}

export interface ReviewSpeaker {
  label: string;
  current: {
    displayName: string | null;
    politicianId: string | null;
    politicianSlug: string | null;
    localSlug: string | null;
    idMethod: string | null;
    confidence: number | null;
  };
  review: SpeakerReview | null;
  clips: Array<{ start: number; end: number }>;
  segmentCount: number;
  suggestion: ReviewSuggestion | null;
  canLearnVoice: boolean;
}

export interface ReviewPayload {
  meetingId: string;
  status: string;
  eventKind: string | null;
  playbackKind: string | null;
  gate: { verdict: string | null; coverage: number | null };
  audioUrl: string | null;
  filesPresent: boolean;
  speakers: ReviewSpeaker[];
  pendingMerges: PendingMerge[];
  viewerIsAdmin: boolean;
}

export type ApproveResult =
  | {
      ok: true;
      approvedLabels: string[];
      mergesApplied: number;
      status: string;
      forcedGate: boolean;
      skippedMerges: string[];
      unappliedLabels: string[];
    }
  // unreviewedLabels: speakers with no approved review (filled for a 'review' verdict; older backends omit it).
  | { ok: false; code: "GATE_BLOCKED"; verdict: string | null; unreviewedLabels?: string[] }
  | { ok: false; code: "DUPLICATE_NAMES"; groups: Record<string, string[]> };

export interface PoliticianHit {
  politicianId: string;
  politicianSlug: string | null;
  name: string;
  office: string;
}

export interface LocalPersonHit {
  slug: string;
  name: string;
  role: string | null;
}
