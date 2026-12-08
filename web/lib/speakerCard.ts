// Pure decision logic for the review SpeakerCard, kept out of the component so it can be tested.
import type { ApproveResult, ReviewSpeaker, SpeakerReview } from "./reviewTypes";

type Clip = { start: number; end: number };
type MergeCheck = { similarity: number | null; verdict: string; blocked: boolean };

export const MAX_CLIPS = 3;
export const MIN_SEARCH_CHARS = 2;

export const showLearnToggle = (s: ReviewSpeaker): boolean => s.canLearnVoice;

export const clipStart = (c: Clip): number => c.start;

export const clipsToShow = (s: ReviewSpeaker): Clip[] => s.clips.slice(0, MAX_CLIPS);

export function statusChip(s: ReviewSpeaker): string {
  const r = s.review;
  if (!r || r.status === "unreviewed") return "unreviewed";
  if (r.status === "approved") return "approved";
  // proposedBy is an account id, not a readable name, so it is not shown.
  return "proposed";
}

/** "Learn this voice" state: off until someone ticks it, so a speaker with no review row is unchecked (#325). */
export const learnVoiceChecked = (s: ReviewSpeaker): boolean => s.review?.learnVoice ?? false;

/** Name to show: the reviewer's pick if there is one, else what the transcript already has. */
export const shownName = (s: ReviewSpeaker): string | null =>
  s.review?.displayName ?? s.current.displayName;

/** Placeholder names a marked speaker publishes as (kept in step with the publish step, #1942). */
const MARKED_NAME: Record<"unidentified" | "non_speaker", string> = {
  unidentified: "Unidentified Speaker",
  non_speaker: "Non-speaker",
};

/**
 * The name a reviewer sees for a speaker when choosing between speakers: the shown name, else the
 * placeholder a marked speaker publishes as, else "No name yet".
 */
export function speakerChoiceName(s: ReviewSpeaker): string {
  const name = shownName(s);
  if (name) return name;
  const mark = s.review?.speakerStatus;
  return mark ? MARKED_NAME[mark] : "No name yet";
}

/**
 * "SPEAKER_00 — Al Green": one wording for the merge picker, the voice-mismatch confirm and the
 * pending-merges list, so they never disagree. The label stays: it is what the clip buttons play.
 */
export function speakerChoiceText(s: ReviewSpeaker, opts: { segments?: boolean } = {}): string {
  const base = `${s.label} — ${speakerChoiceName(s)}`;
  if (!opts.segments) return base;
  const n = s.segmentCount;
  return `${base} (${n} ${n === 1 ? "segment" : "segments"})`;
}

/** Text for one label: the choice text when the speaker is known, else the bare label. */
export function labelChoiceText(label: string, speakers: ReviewSpeaker[]): string {
  const s = speakers.find((x) => x.label === label);
  return s ? speakerChoiceText(s) : label;
}

export const pendingMergeText = (
  m: { sourceLabel: string; targetLabel: string },
  speakers: ReviewSpeaker[],
): string => `${labelChoiceText(m.sourceLabel, speakers)} into ${labelChoiceText(m.targetLabel, speakers)}`;

export const shouldSearch = (q: string): boolean => q.trim().length >= MIN_SEARCH_CHARS;

export const mergeNeedsConfirm = (c: MergeCheck): boolean => c.blocked;

export async function acceptSuggestionFlow(
  api: { acceptSuggestion: (id: string, label: string) => Promise<SpeakerReview> },
  meetingId: string,
  label: string,
  onChanged: (r: SpeakerReview) => void,
): Promise<void> {
  onChanged(await api.acceptSuggestion(meetingId, label));
}

/** Runs the voice check first; a mismatch needs the reviewer's confirm. Returns null if declined. */
export async function mergeFlow(
  api: {
    mergeCheck: (id: string, source: string, target: string) => Promise<MergeCheck>;
    mergeSpeakers: (
      id: string, source: string, target: string, confirmMismatch?: boolean,
    ) => Promise<{ pending: boolean; movedSegments?: number }>;
  },
  meetingId: string,
  source: string,
  target: string,
  confirm: (check: MergeCheck) => boolean,
): Promise<{ pending: boolean; movedSegments?: number } | null> {
  const check = await api.mergeCheck(meetingId, source, target);
  const needs = mergeNeedsConfirm(check);
  if (needs && !confirm(check)) return null;
  return api.mergeSpeakers(meetingId, source, target, needs);
}

export type ApproveNext =
  | { kind: "done"; notices: string[] }
  | { kind: "confirmGate"; verdict: string | null }
  | { kind: "duplicates"; groups: Record<string, string[]> }
  | { kind: "failed"; code: string };

export function nextActionForApprove(r: ApproveResult): ApproveNext {
  if (r.ok) {
    const notices: string[] = [];
    if (r.unappliedLabels.length) notices.push(`Not applied: ${r.unappliedLabels.join(", ")}`);
    if (r.skippedMerges.length) notices.push(`Merges skipped: ${r.skippedMerges.join(", ")}`);
    return { kind: "done", notices };
  }
  if (r.code === "GATE_BLOCKED") return { kind: "confirmGate", verdict: r.verdict };
  if (r.code === "DUPLICATE_NAMES" && r.groups && typeof r.groups === "object") {
    return { kind: "duplicates", groups: r.groups };
  }
  return { kind: "failed", code: String((r as { code?: unknown }).code ?? "UNKNOWN") };
}

/** True when either of the two parallel name searches rejected. */
export const searchFailed = (results: PromiseSettledResult<unknown>[]): boolean =>
  results.some((r) => r.status === "rejected");
