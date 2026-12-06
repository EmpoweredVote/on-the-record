// Pure helpers for the all-kinds review queue (/admin/review). Kept out of the
// client component so they have unit-test coverage.
import type { Meeting } from "./types";

// Case-insensitive match on title (falling back to the source title) or date.
// An empty query matches everything. Results are newest first.
export function filterPublishedMeetings(meetings: Meeting[], query: string): Meeting[] {
  const q = query.trim().toLowerCase();
  const matches = q
    ? meetings.filter((m) => {
        const title = (m.title ?? m.source_title ?? "").toLowerCase();
        return title.includes(q) || (m.meeting_date ?? "").toLowerCase().includes(q);
      })
    : meetings;
  return [...matches].sort((a, b) => (b.meeting_date ?? "").localeCompare(a.meeting_date ?? ""));
}

export interface ReviewRowView {
  id: string;
  date: string;
  title: string;
  kind: string;
  gateVerdict: string;
  speakers: string;
}

export function reviewRowView(
  m: Meeting,
  extra?: { named: number; linked: number; gateVerdict?: string | null },
): ReviewRowView {
  return {
    id: m.meeting_id,
    date: m.meeting_date ?? "—",
    title: m.title ?? m.source_title ?? "Untitled",
    kind: m.event_kind,
    gateVerdict: extra?.gateVerdict ?? "—",
    speakers: extra
      ? `${m.speaker_count ?? 0} speakers · ${extra.named} named · ${extra.linked} linked`
      : `${m.speaker_count ?? 0} speakers`,
  };
}
