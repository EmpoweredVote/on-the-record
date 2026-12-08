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

/**
 * What the suggestion line shows: nothing, the open suggestion (Accept / Reject), or a rejected one
 * (Undo). Rejected while the review row holds that exact name, so a new suggestion shows again.
 * Same rule as the API's accept-all (ev-accounts adminMeetingReview.ts isRejected).
 */
export function suggestionView(s: ReviewSpeaker): { name: string; rejected: boolean } | null {
  if (!s.suggestion) return null;
  const rejected = (s.review?.rejectedSuggestion ?? null) === s.suggestion.name;
  return { name: s.suggestion.name, rejected };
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
  | { kind: "confirmGate"; verdict: string | null; unreviewedLabels: string[] }
  | { kind: "duplicates"; groups: Record<string, string[]> }
  | { kind: "failed"; code: string };

export function nextActionForApprove(r: ApproveResult): ApproveNext {
  if (r.ok) {
    const notices: string[] = [];
    if (r.unappliedLabels.length) notices.push(`Not applied: ${r.unappliedLabels.join(", ")}`);
    if (r.skippedMerges.length) notices.push(`Merges skipped: ${r.skippedMerges.join(", ")}`);
    return { kind: "done", notices };
  }
  if (r.code === "GATE_BLOCKED") {
    const unreviewedLabels = Array.isArray(r.unreviewedLabels) ? r.unreviewedLabels : [];
    return { kind: "confirmGate", verdict: r.verdict, unreviewedLabels };
  }
  if (r.code === "DUPLICATE_NAMES" && r.groups && typeof r.groups === "object") {
    return { kind: "duplicates", groups: r.groups };
  }
  return { kind: "failed", code: String((r as { code?: unknown }).code ?? "UNKNOWN") };
}

/** True when either of the two parallel name searches rejected. */
export const searchFailed = (results: PromiseSettledResult<unknown>[]): boolean =>
  results.some((r) => r.status === "rejected");

/** What the panel says when the quality check stops a publish, and what its override button says.
 *  `review` = the check wants a person to look before the meeting goes public; ev-accounts lets it
 *  publish once every speaker is reviewed. `failed` (or anything else) needs the override. */
export function gateBlockedMessage(
  verdict: string | null,
  coverage: number | null,
  unreviewedNames: string[],
): { text: string; button: string } {
  const pct = typeof coverage === "number" && Number.isFinite(coverage) ? Math.round(coverage * 100) : null;
  if (verdict === "review") {
    const found = pct === null
      ? "The automatic check could not name enough of the speech"
      : `The automatic check named only ${pct}% of the speech`;
    const n = unreviewedNames.length;
    const left = n === 0
      ? "Review every speaker, then press Approve & publish again."
      : `${n === 1 ? "1 speaker is" : `${n} speakers are`} not reviewed yet: ${unreviewedNames.join(", ")}. ` +
        "Review them, then press Approve & publish again.";
    return {
      text: `${found}, so it asked for a person to check this meeting before it goes public. ${left}`,
      button: "Publish now, without reviewing every speaker",
    };
  }
  const why = verdict === "failed"
    ? `The automatic check failed this meeting${pct === null ? "" : ` (it named only ${pct}% of the speech)`}.`
    : `The automatic check did not clear this meeting (result: ${verdict ?? "unknown"}).`;
  return {
    text: `${why} It should not go public as it is.`,
    button: "Publish anyway, despite the failed check",
  };
}

/** The speaker after a save: the new review row, and the learn switch re-decided from it when the
 *  API says (an older API without the field keeps the value from page load). */
export const applySpeakerChange = (s: ReviewSpeaker, r: SpeakerReview): ReviewSpeaker => ({
  ...s,
  review: r,
  canLearnVoice: typeof r.canLearnVoice === "boolean" ? r.canLearnVoice : s.canLearnVoice,
});

/**
 * What the shown name is tied to: a politician profile, a local person, or nothing (a typed name).
 * The review row is authoritative once it exists (same rule as the API's canLearnVoice). Null when
 * there is no name or the speaker is marked.
 */
export function linkText(s: ReviewSpeaker): string | null {
  const r = s.review;
  if (r?.speakerStatus) return null;
  if (!shownName(s)) return null;
  const politicianId = r ? r.politicianId : s.current.politicianId;
  const localSlug = r ? r.localSlug : s.current.localSlug;
  if (politicianId) return "Linked to a politician profile";
  if (localSlug) return "Linked to a local person";
  return "Name only, not linked to a profile";
}

/** The same, for a suggestion: what accepting it would link. */
export function suggestionLinkText(sug: { politicianId?: string | null; localSlug?: string | null }): string {
  if (sug.politicianId) return "politician profile";
  if (sug.localSlug) return "local person";
  return "name only";
}
