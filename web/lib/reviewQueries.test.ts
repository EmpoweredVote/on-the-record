import { describe, it, expect, vi, beforeEach } from "vitest";

const authedFetchMock = vi.fn();
vi.mock("./adminAuth", () => ({ authedFetch: (...a: unknown[]) => authedFetchMock(...a) }));

import {
  fetchReview, setName, approve, mergeSpeakers, markSpeaker, mergeCheck,
  searchPoliticians, acceptAllSuggestions, linkPolitician, rejectSuggestion, unrejectSuggestion,
} from "./reviewQueries";

const reply = (status: number, body: unknown) => ({
  ok: status >= 200 && status < 300, status, json: async () => body,
});

beforeEach(() => authedFetchMock.mockReset());

describe("reviewQueries", () => {
  it("fetchReview GETs the review payload", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, { meetingId: "m1", speakers: [] }));
    const r = await fetchReview("m1");
    expect(authedFetchMock).toHaveBeenCalledWith("/api/admin/meetings/m1/review");
    expect(r.meetingId).toBe("m1");
  });

  it("setName posts JSON body { name }", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, { label: "SPEAKER_01" }));
    await setName("m1", "SPEAKER_01", "Jane Doe");
    const [path, init] = authedFetchMock.mock.calls[0];
    expect(path).toBe("/api/admin/meetings/m1/review/speakers/SPEAKER_01/name");
    expect(init.method).toBe("POST");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ name: "Jane Doe" });
  });

  it("markSpeaker sends null status", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, {}));
    await markSpeaker("m1", "S1", null);
    expect(JSON.parse(authedFetchMock.mock.calls[0][1].body)).toEqual({ status: null });
  });

  it("approve returns the GATE_BLOCKED body on 409 instead of throwing", async () => {
    const body = { ok: false, code: "GATE_BLOCKED", verdict: "review" };
    authedFetchMock.mockResolvedValueOnce(reply(409, body));
    await expect(approve("m1", { publish: true })).resolves.toEqual(body);
    expect(JSON.parse(authedFetchMock.mock.calls[0][1].body)).toEqual({ publish: true, forceGate: false });
  });

  it("approve returns the ok body on 200", async () => {
    const body = { ok: true, approvedLabels: ["S1"], mergesApplied: 0, status: "draft",
      forcedGate: false, skippedMerges: [], unappliedLabels: [] };
    authedFetchMock.mockResolvedValueOnce(reply(200, body));
    await expect(approve("m1", { publish: false, forceGate: true })).resolves.toEqual(body);
  });

  it("mergeSpeakers maps 202 to pending true", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(202, { id: "pm1" }));
    await expect(mergeSpeakers("m1", "A", "B")).resolves.toEqual({ pending: true });
  });

  it("mergeSpeakers maps 200 to applied with movedSegments", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, { movedSegments: 7 }));
    await expect(mergeSpeakers("m1", "A", "B", true)).resolves.toEqual({ pending: false, movedSegments: 7 });
    expect(JSON.parse(authedFetchMock.mock.calls[0][1].body))
      .toEqual({ source: "A", target: "B", confirmMismatch: true });
  });

  it("surfaces the API error code", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(409, { code: "VOICE_MISMATCH", message: "x" }));
    await expect(mergeSpeakers("m1", "A", "B")).rejects.toThrow("VOICE_MISMATCH");
    authedFetchMock.mockResolvedValueOnce(reply(422, { code: "VALIDATION_ERROR" }));
    await expect(setName("m1", "S1", "")).rejects.toThrow("VALIDATION_ERROR");
  });

  it("mergeCheck encodes the labels in the query", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, { similarity: 0.9, verdict: "match", blocked: false }));
    await mergeCheck("m1", "A", "B C");
    expect(authedFetchMock).toHaveBeenCalledWith("/api/admin/meetings/m1/review/merge-check?source=A&target=B%20C");
  });

  it("rejectSuggestion / unrejectSuggestion post to the speaker's routes", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, { label: "S 1", rejectedSuggestion: "Jane" }));
    await expect(rejectSuggestion("m1", "S 1")).resolves.toMatchObject({ rejectedSuggestion: "Jane" });
    expect(authedFetchMock.mock.calls[0][0]).toBe("/api/admin/meetings/m1/review/speakers/S%201/reject-suggestion");
    expect(authedFetchMock.mock.calls[0][1].method).toBe("POST");
    authedFetchMock.mockResolvedValueOnce(reply(200, { label: "S 1", rejectedSuggestion: null }));
    await unrejectSuggestion("m1", "S 1");
    expect(authedFetchMock.mock.calls[1][0]).toBe("/api/admin/meetings/m1/review/speakers/S%201/unreject-suggestion");
  });

  it("acceptAllSuggestions returns the accepted labels", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, { accepted: ["S1"] }));
    await expect(acceptAllSuggestions("m1")).resolves.toEqual({ accepted: ["S1"] });
  });

  it("searchPoliticians maps flat rows, keeps null-slug rows, drops null-id rows", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, [
      { id: "p1", slug: "jane-doe", full_name: "Jane Doe", office_title: "Mayor" },
      { id: null, slug: null, full_name: "", office_title: "Vacant" },
      { id: "p2", slug: null, full_name: "No Slug", office_title: "Clerk" },
    ]));
    await expect(searchPoliticians("jane")).resolves.toEqual([
      { politicianId: "p1", politicianSlug: "jane-doe", name: "Jane Doe", office: "Mayor" },
      { politicianId: "p2", politicianSlug: null, name: "No Slug", office: "Clerk" },
    ]);
    expect(authedFetchMock).toHaveBeenCalledWith("/api/essentials/candidates/search-by-name?q=jane");
  });

  it("linkPolitician sends politicianSlug null when absent", async () => {
    authedFetchMock.mockResolvedValueOnce(reply(200, {}));
    await linkPolitician("m1", "S1", { politicianId: "p2", name: "No Slug" });
    expect(JSON.parse(authedFetchMock.mock.calls[0][1].body))
      .toEqual({ politicianId: "p2", politicianSlug: null, name: "No Slug" });
  });
});
