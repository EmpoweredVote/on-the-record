import { describe, it, expect } from "vitest";
import { filterPublishedMeetings, reviewRowView } from "./reviewQueue";
import type { Meeting } from "./types";

const mk = (o: Partial<Meeting>) =>
  ({ meeting_id: "x", title: null, source_title: null, meeting_date: "2026-01-01", event_kind: "council", speaker_count: 2, ...o }) as Meeting;

describe("filterPublishedMeetings", () => {
  const ms = [
    mk({ meeting_id: "a", title: "City Council", meeting_date: "2026-02-18" }),
    mk({ meeting_id: "b", title: "Mayoral Debate", meeting_date: "2026-09-02" }),
    mk({ meeting_id: "c", title: null, source_title: "Plan Commission", meeting_date: "2026-05-01" }),
  ];
  it("returns all newest first for an empty query", () => {
    expect(filterPublishedMeetings(ms, "  ").map((m) => m.meeting_id)).toEqual(["b", "c", "a"]);
  });
  it("matches title case-insensitively", () => {
    expect(filterPublishedMeetings(ms, "debate").map((m) => m.meeting_id)).toEqual(["b"]);
  });
  it("matches date and source title fallback", () => {
    expect(filterPublishedMeetings(ms, "2026-02").map((m) => m.meeting_id)).toEqual(["a"]);
    expect(filterPublishedMeetings(ms, "plan comm").map((m) => m.meeting_id)).toEqual(["c"]);
  });
});

describe("reviewRowView", () => {
  it("includes counts and verdict for drafts", () => {
    const v = reviewRowView(mk({ meeting_id: "d", title: "T", event_kind: "debate", speaker_count: 5 }), { named: 3, linked: 2, gateVerdict: "review" });
    expect(v).toMatchObject({ id: "d", kind: "debate", gateVerdict: "review", speakers: "5 speakers · 3 named · 2 linked" });
  });
  it("omits named/linked for published rows", () => {
    const v = reviewRowView(mk({ title: null }));
    expect(v.title).toBe("Untitled");
    expect(v.gateVerdict).toBe("—");
    expect(v.speakers).toBe("2 speakers");
  });
});
