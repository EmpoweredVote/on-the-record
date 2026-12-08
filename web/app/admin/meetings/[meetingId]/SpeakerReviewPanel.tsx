"use client";

import { useRef } from "react";
import SpeakerCard from "./SpeakerCard";
import type { ReviewPayload, SpeakerReview } from "@/lib/reviewTypes";
import { pendingMergeText } from "@/lib/speakerCard";

export default function SpeakerReviewPanel({
  review, onPlay, onSpeakerChanged, onMerged, notice,
}: {
  review: ReviewPayload;
  /** Seeks the meeting player; unused when the review has its own audio file. */
  onPlay: (start: number) => void;
  onSpeakerChanged: (r: SpeakerReview) => void;
  onMerged: (pending: boolean) => void;
  notice?: React.ReactNode;
}) {
  const audioRef = useRef<HTMLAudioElement>(null);

  function play(start: number) {
    const a = audioRef.current;
    if (review.audioUrl && a) {
      a.currentTime = start;
      void a.play();
    } else {
      onPlay(start);
    }
  }

  return (
    <div className="reviewPanel">
      {review.audioUrl && <audio ref={audioRef} src={review.audioUrl} controls preload="metadata" />}
      {notice}
      {review.pendingMerges.length > 0 && (
        <p className="reviewPending">
          Merges waiting for approval:{" "}
          {review.pendingMerges.map((m) => pendingMergeText(m, review.speakers)).join(", ")}
        </p>
      )}
      {review.speakers.map((s) => (
        <SpeakerCard
          key={s.label}
          meetingId={review.meetingId}
          speaker={s}
          others={review.speakers.filter((o) => o.label !== s.label)}
          onPlay={play}
          onChanged={onSpeakerChanged}
          onMerged={onMerged}
        />
      ))}
    </div>
  );
}
