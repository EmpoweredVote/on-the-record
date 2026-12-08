import { describe, expect, it } from "vitest";
import { isPlaceholderSpeaker, speakerStatus } from "./speakerProvenance";

describe("speakerStatus", () => {
  it("a human-reviewed named speaker is verified", () => {
    expect(speakerStatus("human_review", "Rep. Jane Doe")).toBe("verified");
  });

  it("any other id_method is predicted", () => {
    expect(speakerStatus("voice_match", "Rep. Jane Doe")).toBe("predicted");
    expect(speakerStatus(null, "Rep. Jane Doe")).toBe("predicted");
    expect(speakerStatus("human_review_x", "Rep. Jane Doe")).toBe("predicted");
  });

  it("a placeholder speaker gets no badge, reviewed or not", () => {
    expect(speakerStatus("human_review", "Unidentified Speaker")).toBeNull();
    expect(speakerStatus("human_review", "Non-speaker")).toBeNull();
    expect(speakerStatus(null, "Unidentified Speaker")).toBeNull();
  });

  it("a speaker with no name keeps the id_method badge", () => {
    expect(speakerStatus("human_review", null)).toBe("verified");
  });
});

describe("isPlaceholderSpeaker", () => {
  it("matches the two marked names exactly, ignoring outer spaces", () => {
    expect(isPlaceholderSpeaker("Unidentified Speaker")).toBe(true);
    expect(isPlaceholderSpeaker(" Non-speaker ")).toBe(true);
  });

  it("does not match a real name that contains a placeholder word", () => {
    expect(isPlaceholderSpeaker("Unidentified Speaker 2")).toBe(false);
    expect(isPlaceholderSpeaker("unidentified speaker")).toBe(false);
    expect(isPlaceholderSpeaker("Speaker Johnson")).toBe(false);
    expect(isPlaceholderSpeaker(null)).toBe(false);
  });
});
