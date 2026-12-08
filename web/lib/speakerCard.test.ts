import { describe, expect, it, vi } from "vitest";
import {
  applySpeakerChange, linkText, suggestionLinkText,
  acceptSuggestionFlow, clipStart, clipsToShow, mergeFlow, mergeNeedsConfirm,
  gateBlockedMessage, learnVoiceChecked, nextActionForApprove, pendingMergeText, searchFailed, shouldSearch,
  showLearnToggle, speakerChoiceName, speakerChoiceText, statusChip, suggestionView,
} from "./speakerCard";
import type { ReviewSpeaker, SpeakerReview } from "./reviewTypes";

const speaker = (over: Partial<ReviewSpeaker> = {}): ReviewSpeaker => ({
  label: "SPEAKER_01",
  current: { displayName: null, politicianId: null, politicianSlug: null, localSlug: null, idMethod: null, confidence: null },
  review: null,
  clips: [],
  segmentCount: 0,
  suggestion: null,
  canLearnVoice: true,
  ...over,
});

const review = (over: Partial<SpeakerReview> = {}): SpeakerReview => ({
  meetingId: "m1", label: "SPEAKER_01", status: "unreviewed", speakerStatus: null,
  displayName: null, politicianId: null, politicianSlug: null, localSlug: null,
  learnVoice: false, acceptedSuggestion: false, proposedBy: null, proposedAt: null,
  approvedBy: null, approvedAt: null, ...over,
});

describe("suggestion line (Reject, #325 follow-up 05)", () => {
  const sug = { name: "Jane Doe", source: "roster" };

  it("no suggestion shows nothing", () => {
    expect(suggestionView(speaker())).toBeNull();
  });

  it("an open suggestion shows with Accept / Reject", () => {
    expect(suggestionView(speaker({ suggestion: sug }))).toEqual({ name: "Jane Doe", rejected: false });
    // Older backend: the field is missing entirely.
    expect(suggestionView(speaker({ suggestion: sug, review: review() }))).toEqual({ name: "Jane Doe", rejected: false });
  });

  it("is rejected only while the review holds that exact name", () => {
    expect(suggestionView(speaker({ suggestion: sug, review: review({ rejectedSuggestion: "Jane Doe" }) })))
      .toEqual({ name: "Jane Doe", rejected: true });
    // A newer suggestion with a different name shows again.
    expect(suggestionView(speaker({ suggestion: sug, review: review({ rejectedSuggestion: "John Roe" }) })))
      .toEqual({ name: "Jane Doe", rejected: false });
    // Undo clears it.
    expect(suggestionView(speaker({ suggestion: sug, review: review({ rejectedSuggestion: null }) })))
      .toEqual({ name: "Jane Doe", rejected: false });
  });
});

describe("speaker card logic", () => {
  it("hides Learn checkbox when canLearnVoice false", () => {
    expect(showLearnToggle(speaker({ canLearnVoice: false }))).toBe(false);
    expect(showLearnToggle(speaker({ canLearnVoice: true }))).toBe(true);
  });

  it("clip button seeks to the clip start", () => {
    expect(clipStart({ start: 12.5, end: 20 })).toBe(12.5);
    const clips = [1, 2, 3, 4, 5].map((s) => ({ start: s, end: s + 1 }));
    expect(clipsToShow(speaker({ clips })).map(clipStart)).toEqual([1, 2, 3]);
  });

  it("accept suggestion calls acceptSuggestion and onChanged", async () => {
    const r = review({ status: "proposed" });
    const api = { acceptSuggestion: vi.fn().mockResolvedValue(r) };
    const onChanged = vi.fn();
    await acceptSuggestionFlow(api, "m1", "SPEAKER_01", onChanged);
    expect(api.acceptSuggestion).toHaveBeenCalledWith("m1", "SPEAKER_01");
    expect(onChanged).toHaveBeenCalledWith(r);
  });

  it("merge with mismatch asks for confirm before calling mergeSpeakers(..., true)", async () => {
    const order: string[] = [];
    const api = {
      mergeCheck: vi.fn().mockResolvedValue({ similarity: 0.2, verdict: "mismatch", blocked: true }),
      mergeSpeakers: vi.fn().mockImplementation(async () => { order.push("merge"); return { pending: false }; }),
    };
    const confirm = vi.fn().mockImplementation(() => { order.push("confirm"); return true; });
    await mergeFlow(api, "m1", "A", "B", confirm);
    expect(order).toEqual(["confirm", "merge"]);
    expect(api.mergeSpeakers).toHaveBeenCalledWith("m1", "A", "B", true);

    const declined = await mergeFlow(api, "m1", "A", "B", () => false);
    expect(declined).toBeNull();
    expect(api.mergeSpeakers).toHaveBeenCalledTimes(1);
  });

  it("merge without mismatch needs no confirm", async () => {
    const api = {
      mergeCheck: vi.fn().mockResolvedValue({ similarity: 0.9, verdict: "match", blocked: false }),
      mergeSpeakers: vi.fn().mockResolvedValue({ pending: true }),
    };
    const confirm = vi.fn();
    await mergeFlow(api, "m1", "A", "B", confirm);
    expect(confirm).not.toHaveBeenCalled();
    expect(api.mergeSpeakers).toHaveBeenCalledWith("m1", "A", "B", false);
    expect(mergeNeedsConfirm({ similarity: null, verdict: "x", blocked: false })).toBe(false);
  });

  it("status chip reflects review state", () => {
    expect(statusChip(speaker())).toBe("unreviewed");
    // proposedBy is an account id, never shown.
    expect(statusChip(speaker({ review: review({ status: "proposed", proposedBy: "3f1c0e7a-uuid" }) }))).toBe("proposed");
    expect(statusChip(speaker({ review: review({ status: "proposed" }) }))).toBe("proposed");
    expect(statusChip(speaker({ review: review({ status: "approved" }) }))).toBe("approved");
  });

  it("approve results map to next UI actions", () => {
    expect(nextActionForApprove({
      ok: true, approvedLabels: ["A"], mergesApplied: 0, status: "draft",
      forcedGate: false, skippedMerges: [], unappliedLabels: [],
    })).toEqual({ kind: "done", notices: [] });
    const n = nextActionForApprove({
      ok: true, approvedLabels: [], mergesApplied: 0, status: "draft",
      forcedGate: false, skippedMerges: ["A->B"], unappliedLabels: ["C"],
    });
    expect(n.kind).toBe("done");
    expect(n.kind === "done" && n.notices.length).toBe(2);
    expect(nextActionForApprove({ ok: false, code: "GATE_BLOCKED", verdict: "failed" }))
      .toEqual({ kind: "confirmGate", verdict: "failed", unreviewedLabels: [] });
    expect(nextActionForApprove({ ok: false, code: "GATE_BLOCKED", verdict: "review", unreviewedLabels: ["B", "C"] }))
      .toEqual({ kind: "confirmGate", verdict: "review", unreviewedLabels: ["B", "C"] });
    expect(nextActionForApprove({ ok: false, code: "DUPLICATE_NAMES", groups: { Sam: ["A", "B"] } }))
      .toEqual({ kind: "duplicates", groups: { Sam: ["A", "B"] } });
  });

  it("unknown refusal codes become a failed action, never a crash", () => {
    expect(nextActionForApprove({ ok: false, code: "SOMETHING_NEW" } as never))
      .toEqual({ kind: "failed", code: "SOMETHING_NEW" });
    expect(nextActionForApprove({ ok: false, code: "DUPLICATE_NAMES" } as never))
      .toEqual({ kind: "failed", code: "DUPLICATE_NAMES" });
  });

  it("detects a failed search", () => {
    expect(searchFailed([{ status: "fulfilled", value: 1 }, { status: "rejected", reason: 1 }])).toBe(true);
    expect(searchFailed([{ status: "fulfilled", value: 1 }])).toBe(false);
  });

  it("search needs two characters", () => {
    expect(shouldSearch(" a ")).toBe(false);
    expect(shouldSearch("ab")).toBe(true);
  });
});

describe("learnVoiceChecked", () => {
  it("is unchecked when no review row exists yet (learn voice is opt-in, on-the-record#325)", () => {
    expect(learnVoiceChecked(speaker())).toBe(false);
  });
  it("follows the review row once one exists", () => {
    expect(learnVoiceChecked(speaker({ review: review({ learnVoice: false }) }))).toBe(false);
    expect(learnVoiceChecked(speaker({ review: review({ learnVoice: true }) }))).toBe(true);
  });
});

describe("speaker choice text (merge picker, mismatch confirm, pending list; on-the-record#325)", () => {
  const cur = (displayName: string | null) => ({ ...speaker().current, displayName });

  it("names a speaker by the review's name first, then the published name", () => {
    expect(speakerChoiceName(speaker({ current: cur("Al Green"), review: review({ displayName: "Rep. Al Green" }) })))
      .toBe("Rep. Al Green");
    expect(speakerChoiceName(speaker({ current: cur("Al Green") }))).toBe("Al Green");
  });

  it("names a marked speaker with the placeholder it publishes as, and an unnamed one 'No name yet'", () => {
    expect(speakerChoiceName(speaker({ review: review({ speakerStatus: "unidentified" }) })))
      .toBe("Unidentified Speaker");
    expect(speakerChoiceName(speaker({ review: review({ speakerStatus: "non_speaker" }) }))).toBe("Non-speaker");
    expect(speakerChoiceName(speaker())).toBe("No name yet");
  });

  it("keeps the label in front of the name", () => {
    expect(speakerChoiceText(speaker({ label: "SPEAKER_00", current: cur("Al Green") })))
      .toBe("SPEAKER_00 — Al Green");
    expect(speakerChoiceText(speaker({ label: "SPEAKER_07", current: cur("Al Green"), segmentCount: 12 }), { segments: true }))
      .toBe("SPEAKER_07 — Al Green (12 segments)");
    expect(speakerChoiceText(speaker({ segmentCount: 1 }), { segments: true }))
      .toBe("SPEAKER_01 — No name yet (1 segment)");
  });

  it("writes a pending merge with both names, falling back to the bare label for an unknown one", () => {
    const speakers = [
      speaker({ label: "SPEAKER_00", current: cur("Al Green") }),
      speaker({ label: "SPEAKER_01" }),
    ];
    expect(pendingMergeText({ sourceLabel: "SPEAKER_01", targetLabel: "SPEAKER_00" }, speakers))
      .toBe("SPEAKER_01 — No name yet into SPEAKER_00 — Al Green");
    expect(pendingMergeText({ sourceLabel: "SPEAKER_09", targetLabel: "SPEAKER_00" }, speakers))
      .toBe("SPEAKER_09 into SPEAKER_00 — Al Green");
  });
});

describe("gateBlockedMessage", () => {
  it("review: says what the check found and who is left", () => {
    const m = gateBlockedMessage("review", 0.5465, ["Jane Doe", "SPEAKER_07"]);
    expect(m.text).toBe(
      "The automatic check named only 55% of the speech, so it asked for a person to check this meeting " +
      "before it goes public. 2 speakers are not reviewed yet: Jane Doe, SPEAKER_07. " +
      "Review them, then press Approve & publish again.",
    );
    expect(m.button).toBe("Publish now, without reviewing every speaker");
    expect(gateBlockedMessage("review", 0.5, ["A"]).text).toContain("1 speaker is not reviewed yet: A.");
  });

  it("review with no coverage or no names still reads as a sentence", () => {
    const m = gateBlockedMessage("review", null, []);
    expect(m.text).toBe(
      "The automatic check could not name enough of the speech, so it asked for a person to check this " +
      "meeting before it goes public. Review every speaker, then press Approve & publish again.",
    );
  });

  it("failed and unknown verdicts need the override", () => {
    expect(gateBlockedMessage("failed", 0.2, [])).toEqual({
      text: "The automatic check failed this meeting (it named only 20% of the speech). It should not go public as it is.",
      button: "Publish anyway, despite the failed check",
    });
    expect(gateBlockedMessage("failed", null, []).text).toBe(
      "The automatic check failed this meeting. It should not go public as it is.",
    );
    expect(gateBlockedMessage(null, null, []).text).toContain("(result: unknown)");
  });
});

describe("link status and the learn switch after a save (Chris 2026-12-08)", () => {
  const POL = "22222222-2222-2222-2222-222222222222";

  it("says what the shown name is tied to; the review row wins over the transcript", () => {
    expect(linkText(speaker({ current: { ...speaker().current, displayName: "Jane", politicianId: POL } })))
      .toBe("Linked to a politician profile");
    expect(linkText(speaker({ review: review({ displayName: "Clerk", localSlug: "clerk" }) })))
      .toBe("Linked to a local person");
    expect(linkText(speaker({ review: review({ displayName: "Rabbi Ari Berman" }) })))
      .toBe("Name only, not linked to a profile");
    // A review that cleared the transcript's politician: the row is authoritative.
    expect(linkText(speaker({
      current: { ...speaker().current, displayName: "Issa", politicianId: POL },
      review: review({ displayName: "Someone Else" }),
    }))).toBe("Name only, not linked to a profile");
    expect(linkText(speaker())).toBeNull();
    expect(linkText(speaker({ review: review({ speakerStatus: "unidentified" }) }))).toBeNull();
  });

  it("labels a suggestion by what accepting it links", () => {
    expect(suggestionLinkText({ politicianId: POL })).toBe("politician profile");
    expect(suggestionLinkText({ localSlug: "clerk" })).toBe("local person");
    expect(suggestionLinkText({})).toBe("name only");
  });

  it("a save re-decides the learn switch from the API, and keeps the old value when the API omits it", () => {
    const before = speaker({ canLearnVoice: false });
    expect(applySpeakerChange(before, review({ politicianId: POL, canLearnVoice: true })).canLearnVoice).toBe(true);
    expect(applySpeakerChange(speaker({ canLearnVoice: true }), review({ canLearnVoice: false })).canLearnVoice).toBe(false);
    expect(applySpeakerChange(before, review({ politicianId: POL })).canLearnVoice).toBe(false);
    expect(applySpeakerChange(before, review({ displayName: "X" })).review?.displayName).toBe("X");
  });
});
